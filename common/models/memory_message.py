"""群聊和私聊共用的单条内存消息。只接收已核实、已解析的值，不接触平台事件。"""

from dataclasses import dataclass
from sys import float_info
from typing import get_args

from ..utils.history_address_validation import verify_receipt_origin
from ..utils.history_session import validate_history_session
from .cache_message import CACHE_SCOPE_GROUP, HistoryReceipt, HistoryStatus


@dataclass(frozen=True, slots=True, repr=False)
class MemorySource:
    """完整 UMO 已含平台实例。群号另作核对，私聊禁止借群号补齐来源。"""

    scope: str
    unified_msg_origin: str
    bot_id: str
    group_id: str = ""

    def __post_init__(self) -> None:
        if any(type(value) is not str for value in (
            self.scope, self.unified_msg_origin, self.bot_id, self.group_id,
        )):
            raise ValueError("内存来源字段必须是字符串")
        validate_history_session(self.scope, self.unified_msg_origin)
        if not self.bot_id.strip():
            raise ValueError("跨事件保留消息需要机器人账号")
        if self.scope == CACHE_SCOPE_GROUP:
            if not self.group_id.strip():
                raise ValueError("群聊消息缺少群号")
        elif self.group_id:
            raise ValueError("私聊消息不能带群号")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryMessage:
    """本地到达序、接收时间与库序号各自独立。无地址消息只可留在本轮序列。"""

    source: MemorySource
    arrival_sequence: int
    received_at: float
    text: str
    sender_id: str = ""
    platform_message_id: str = ""
    history_status: HistoryStatus = "not_collected"
    history_receipt: HistoryReceipt | None = None

    def __post_init__(self) -> None:
        if type(self.source) is not MemorySource:
            raise ValueError("缺少已核实的内存来源")
        if type(self.arrival_sequence) is not int or self.arrival_sequence < 1:
            raise ValueError("内存到达序必须是正整数")
        if (type(self.received_at) not in (float, int)
                or not 0 <= self.received_at <= float_info.max):
            raise ValueError("接收时间必须是有限的非负秒数")
        if type(self.text) is not str or not self.text.strip():
            raise ValueError("消息缺少有效正文")
        if type(self.sender_id) is not str or type(self.platform_message_id) is not str:
            raise ValueError("消息身份字段类型无效")
        self._check_history()

    def _check_history(self) -> None:
        """写入状态和回执成对出现。缺少确认时保持原状态，绝不推断成功。"""

        status = self.history_status
        if type(status) is not str or status not in get_args(HistoryStatus):
            raise ValueError("未知的历史写入状态")
        receipt = self.history_receipt
        if receipt is None:
            if status in ("written", "duplicate"):
                raise ValueError("已确认的历史记录缺少地址")
            return
        verify_receipt_origin(
            receipt, scope=self.source.scope, conversation_id=self.source.unified_msg_origin,
            source_id=self.source.group_id, bot_id=self.source.bot_id,
        )
        if status != ("duplicate" if receipt.duplicate else "written"):
            raise ValueError("写入结论与回执不一致")
