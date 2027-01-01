"""会话历史的只读模型。块 ID 与块内序号在淘汰旧记录后仍保持原值。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .history_evidence import HistoryEvidence


CACHE_SCOPE_GROUP = "group"
CACHE_SCOPE_PRIVATE = "private"

# 同一次采集的写入结论。只有新写入与确认重复能携带仓储原地址。
HistoryStatus = Literal["not_collected", "written", "duplicate", "failed", "unknown"]


@dataclass(frozen=True, slots=True)
class CachedMessage:
    """一条消息。sequence 在该会话内递增，message_id 仅在所属小块内唯一。"""

    message_id: str
    text: str
    sender_id: str = ""
    platform_message_id: str = ""
    received_at: float = 0.0
    sequence: int = 0


@dataclass(frozen=True, slots=True)
class CachedMessageBlock:
    """一次读取的小块，可能未满，也可能仅剩部分记录；conversation_id 为完整 UMO。"""

    block_id: str
    scope: str
    conversation_id: str
    created_at: float
    messages: tuple[CachedMessage, ...]
    start_sequence: int
    capacity: int

    @property
    def message_count(self) -> int:
        """返回当前仍保留的消息数量。"""

        return len(self.messages)


@dataclass(frozen=True, slots=True)
class HistoryBlockHeader:
    """小块目录项，只含索引信息，时间为建块时间。被清理的块内位置不再列出。"""

    block_id: str
    start_sequence: int
    created_at: float
    capacity: int
    first_message_id: str
    last_message_id: str


@dataclass(frozen=True, slots=True)
class HistoryReceipt:
    """单条写入成功后的定位信息；不携带历史正文，不作为回复条件。"""

    block_id: str
    message_id: str
    sequence: int
    removed_count: int
    block_complete: bool
    # 同一原生投递再次到达时返回原记录地址，不再清理或插入。
    duplicate: bool = False
    # 仅由仓储在提交成功后交付。旧构造、位置模式匹配、相等性、哈希及日志均不受影响。
    evidence: HistoryEvidence | None = field(default=None, compare=False, repr=False, kw_only=True)
