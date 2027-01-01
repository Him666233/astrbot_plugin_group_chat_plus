"""私聊历史写入接口。调用方提供完整会话标识和已组装好的消息。"""

from __future__ import annotations

from typing import Any

from ..common.models.cache_message import CACHE_SCOPE_PRIVATE, HistoryReceipt
from ..common.models.config import PrivateChatConfig
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.cache_message_capture import CacheMessageCapture


class PrivateChatMessageCache:
    """只使用私聊模块的分块大小和保留策略，按官方会话标识逐条存储。"""

    def __init__(
        self,
        config: PrivateChatConfig,
        logger: Any = None,
        repository: CacheMessageRepository | None = None,
    ) -> None:
        """使用统一读取器生成的私聊配置，文件路径、分块和淘汰由公共层管理。"""

        self._capture = CacheMessageCapture(
            scope=CACHE_SCOPE_PRIVATE,
            messages_per_group=config.messages_per_group,
            history=config.history,
            repository=repository,
            logger=logger,
        )

    @property
    def messages_per_group(self) -> int:
        """当前小块大小，与是否写盘无关。"""

        return self._capture.messages_per_group

    async def capture_message(
        self,
        conversation_id: str,
        *,
        text: str,
        sender_id: str = "",
        platform_message_id: str = "",
        bot_id: str = "",
        received_at: float | None = None,
    ) -> HistoryReceipt | None:
        """按完整私聊 UMO 写入并返回块和条目编号。

        text 按调用方给定的内容保存。此处不接收平台事件，不决定消息拼接、标签或挂载方式。
        """

        return await self._capture.capture(
            conversation_id,
            text=text,
            sender_id=sender_id,
            platform_message_id=platform_message_id,
            bot_id=bot_id,
            received_at=received_at,
        )
