"""仅在一次历史提交期间关联调用方和工作线程，不进入数据库、平台或回复输入。"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models.cache_message import HistoryReceipt


@dataclass(slots=True, eq=False, repr=False)
class HistoryWriteAttempt:
    """每次提交独占一个对象。工作线程完成后，调用方只能比对回执，不能从这里补取结果。"""

    scope: str
    conversation_id: str
    source_id: str
    bot_id: str
    sender_id: str
    platform_message_id: str
    _confirmed: HistoryReceipt | None = field(default=None, init=False)
    rejected: bool = field(default=False, init=False)

    @property
    def committed(self) -> bool:
        """只用于排除错误重试。登记过回执也不能从异常推断本次返回的地址。"""

        return self._confirmed is not None

    def check_request(
        self, scope: str, conversation_id: str, source_id: str, bot_id: str,
        sender_id: str, platform_message_id: str,
    ) -> None:
        """在打开数据库前核实收集端原始身份，阻止传参错位触发清理。"""

        if (self.committed or self.rejected or self.scope != scope or self.conversation_id != conversation_id
                or self.source_id != source_id or self.bot_id != bot_id
                or self.sender_id != sender_id or self.platform_message_id != platform_message_id):
            raise ValueError("历史写入请求与本次采集身份不匹配")

    def confirm(self, receipt: HistoryReceipt) -> None:
        """仓储仅在事务成功退出后登记原对象。失败、取消时不据此重放。"""

        if self.committed or self.rejected:
            raise ValueError("同次写入不能登记第二份回执")
        self._confirmed = receipt

    def matches(self, receipt: HistoryReceipt) -> bool:
        """重投可能地址完全相同，仍须收到本次事务实际交付的对象。"""

        return self._confirmed is not None and self._confirmed is receipt
