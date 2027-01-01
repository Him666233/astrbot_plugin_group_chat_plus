"""群聊与私聊共用的单条收集入口。历史独立于模型对话，写入不触发回复。"""

from __future__ import annotations

from functools import partial
import math
import time
from typing import Any

from ..models.cache_message import HistoryReceipt
from ..models.config import MessageHistoryConfig
from ..storage.cache_message_repository import CacheMessageRepository
from ..storage.history_delivery import HistoryDeliveryConflict
from ..storage.history_revision import HistoryPolicyChanged
from ..storage.history_write_attempt import HistoryWriteAttempt
from .history_address_validation import verify_receipt_origin
from .history_session import history_lock, validate_history_session
from .history_writes import HistoryWrites
from .log_alerts import log_degradation, log_recovery
from .logging import log_detail


class CacheMessageCapture:
    """持有已加载的模块策略，每条消息立即交给对应的会话文件。"""

    def __init__(
        self, *, scope: str, messages_per_group: int, history: MessageHistoryConfig,
        repository: CacheMessageRepository | None = None, logger: Any = None,
        writes: HistoryWrites | None = None,
    ) -> None:
        """仅接收标准化配置，不解析平台原始配置。"""

        self._scope = scope
        self.messages_per_group = messages_per_group
        self._history = history
        self.repository = repository if repository is not None else CacheMessageRepository()
        self._logger = logger
        self._writes = writes if writes is not None else HistoryWrites()
        self._revision = self._writes.revision

    async def capture(
        self, conversation_id: str, *, text: str, sender_id: str = "",
        platform_message_id: str = "", received_at: float | None = None, bot_id: str = "",
    ) -> HistoryReceipt | None:
        """直接提交已组装消息时，在公共入口按会话排队，包括私聊的显式调用。"""

        if not isinstance(text, str) or not text.strip():
            return None
        try:
            validate_history_session(self._scope, conversation_id)
        except ValueError:
            return None
        timestamp = _safe_timestamp(received_at)
        async with history_lock(self._scope, conversation_id):
            return await self.capture_locked(
                conversation_id, text=text, sender_id=sender_id, platform_message_id=platform_message_id,
                received_at=timestamp, bot_id=bot_id,
            )

    async def capture_locked(
        self, conversation_id: str, *, text: str, sender_id: str, platform_message_id: str,
        received_at: float, bot_id: str, source_id: str = "",
        attempt: HistoryWriteAttempt | None = None,
    ) -> HistoryReceipt | None:
        """调用方已持有当前会话锁。群聊在解析前就持锁，不能在此重复申请。"""

        # 群聊调用方还会在绑定前复核。私聊显式提交也使用独立对象，不复用原生消息 ID。
        if attempt is None:
            attempt = HistoryWriteAttempt(
                self._scope, conversation_id, source_id, bot_id, sender_id, platform_message_id,
            )
        operation = partial(
            self.repository.append, self._scope, conversation_id,
            history=self._history, messages_per_group=self.messages_per_group,
            text=text, sender_id=sender_id, platform_message_id=platform_message_id,
            received_at=_safe_timestamp(received_at), bot_id=bot_id, source_id=source_id,
            attempt=attempt,
        )
        try:
            receipt = await self._writes.submit(operation, self._revision)
        except Exception as exc:
            # 只有明确在提交前拒绝的事务才按失败处理。适配层在提交后报错不能触发重放。
            if not attempt.committed:
                if isinstance(exc, HistoryPolicyChanged):
                    raise
                if isinstance(exc, HistoryDeliveryConflict):
                    attempt.rejected = True
                    log_degradation(self._logger, "历史投递关联核验", conversation_id,
                                    "投递索引关联记录缺失、原块异常或身份冲突，已回滚，不清理、不重写")
                    return None
            log_degradation(self._logger, "会话历史写入确认", conversation_id,
                            "本条结果未知，不自动重试: %s", exc)
            return None
        if not isinstance(receipt, HistoryReceipt):
            log_degradation(self._logger, "会话历史写入确认", conversation_id,
                            "缺少有效回执，本条结果未知，不自动重试")
            return None
        if not attempt.matches(receipt):
            log_degradation(self._logger, "会话历史写入确认", conversation_id,
                            "回执与本次写入不匹配，结果未知，不重写")
            return None
        try:
            verify_receipt_origin(
                receipt, scope=self._scope, conversation_id=conversation_id,
                source_id=source_id, bot_id=bot_id,
            )
        except ValueError as exc:
            log_degradation(self._logger, "会话历史写入确认", conversation_id,
                            "回执与地址证据异常，结果未知，不重写: %s", exc)
            return None
        log_recovery(self._logger, "会话历史写入确认", conversation_id)
        # 兼容已核实本次提交的单条回执。不能从没有范围证据的地址推算原容量。
        evidence = receipt.evidence
        if evidence is None:
            log_degradation(self._logger, "历史范围核验", conversation_id,
                            "只有单条回执，保留地址，范围未知")
        else:
            log_recovery(self._logger, "历史范围核验", conversation_id)
            log_recovery(self._logger, "历史投递关联核验", conversation_id)
            log_detail(
                self._logger,
                "[ChatPlus] 仓储核验完成，回执与本次提交一致，重复=%s，原位置=%s，块内保留=%d～%d，原容量=%d，库内保留=%d～%d",
                receipt.duplicate, receipt.message_id, evidence.first_retained, evidence.received_through,
                evidence.capacity, evidence.first_sequence, evidence.last_sequence,
            )
        # 只在提交得到确认后记实际数量，避免事务撤销后留下误导性的清理日志。
        if type(receipt.removed_count) is int and receipt.removed_count > 0 and not receipt.duplicate:
            log_detail(
                self._logger, "[ChatPlus] 历史清理已提交，阈值=%d，每次=%d，实际删除=%d",
                self._history.max_messages, self._history.trim_count, receipt.removed_count,
            )
        return receipt


def _safe_timestamp(value: float | None) -> float:
    """接收时间只用于展示，时钟不可用时记 0，排序依赖数据库序号。"""

    try:
        seconds = time.time() if value is None else float(value)
        return seconds if math.isfinite(seconds) else 0.0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0.0
