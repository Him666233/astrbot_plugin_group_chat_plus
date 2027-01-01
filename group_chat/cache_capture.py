"""群聊历史适配。收集只依赖接收范围、黑名单和解析结果，不依赖回复输入或回复决定。"""

from __future__ import annotations

from typing import Any

from ..common.models.cache_message import CACHE_SCOPE_GROUP, HistoryReceipt
from ..common.models.config import GroupChatConfig
from ..common.models.current_message import CurrentMessageParsingResult
from ..common.parsers.member_join_parser import TrustedMemberJoinEvent
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.storage.history_revision import HistoryPolicyChanged
from ..common.storage.history_write_attempt import HistoryWriteAttempt
from ..common.utils.cache_message_capture import CacheMessageCapture
from ..common.utils.history_writes import HistoryWrites
from ..common.utils.logging import log_detail, log_safely
from .history_handoff import HistoryIdentity
from .pipeline.message_guard import check_group_message_allowed
from .pipeline.message_parsing_pipeline import parse_group_event


class GroupChatMessageCache:
    """独立收集群聊消息，同一事件的低优先级回复入口可复用此次解析。"""

    def __init__(
        self, config: GroupChatConfig, logger: Any = None,
        repository: CacheMessageRepository | None = None,
        writes: HistoryWrites | None = None,
    ) -> None:
        """传入已标准化的群聊策略，通用存储层不读取 AstrBot 配置。"""

        self._config = config
        self._logger = logger
        self._capture = CacheMessageCapture(
            scope=CACHE_SCOPE_GROUP, messages_per_group=config.messages_per_group,
            history=config.history, repository=repository, logger=logger, writes=writes,
        )

    def accepts(self, sender_id: str) -> bool:
        """解析前检查发送者，配置刷新后再次按新名单检查。"""

        return check_group_message_allowed(
            config=self._config, sender_id=sender_id, logger=self._logger,
        )

    async def parse(
        self, event: Any, self_id: str, fact: TrustedMemberJoinEvent | None,
    ) -> CurrentMessageParsingResult | None:
        """只解析一次，失败状态也会传给回复管线，避免再消耗一次 API 预算。"""

        try:
            return await parse_group_event(
                event, config=self._config, self_id=self_id,
                trusted_member_join_event=fact, logger=self._logger,
            )
        except Exception as exc:
            log_safely(self._logger, "exception", "[ChatPlus] 群聊历史解析失败: %s", exc)
            return None

    async def save(
        self, identity: HistoryIdentity, received_at: float, text: str,
        *, attempt: HistoryWriteAttempt,
    ) -> HistoryReceipt | None:
        """使用刚复核的身份写入。由调用方在首次绑定后统一发布观测字段。"""

        try:
            return await self._capture.capture_locked(
                identity.source.umo, source_id=identity.source.group_id, text=text,
                sender_id=identity.sender_id, bot_id=identity.bot_id,
                platform_message_id=identity.platform_message_id, received_at=received_at, attempt=attempt,
            )
        except HistoryPolicyChanged:
            raise
        except Exception as exc:
            log_safely(self._logger, "exception", "[ChatPlus] 群聊历史写入结果未知，不重试: %s", exc)
            return None


def observe_receipt(event: Any, receipt: HistoryReceipt, logger: Any) -> None:
    """逐条提供可查询的两级地址，旧标记仍只在填入小块最后一个位置时出现。"""

    try:
        event.set_extra("_chat_plus_history_block_id", receipt.block_id)
        event.set_extra("_chat_plus_history_message_id", receipt.message_id)
        if receipt.duplicate:
            event.set_extra("_chat_plus_history_duplicate", True)
        elif receipt.block_complete:
            event.set_extra("_chat_plus_message_cache_block", receipt.block_id)
    except Exception as exc:
        # 观测接口不可用，不改变已提交的数据，也不能触发重写。
        log_detail(logger, "[ChatPlus] 历史观测字段写入失败，保留原回执: %s", exc)
