"""单条记录及其原块、保留区间在同一事务中的只读事实。"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, repr=False)
class HistoryEvidence:
    """只描述一个时间点，不证明正文、访问权或是否已经回复。

    source_id 是文件当前绑定的来源，不能替旧数据补身份。bot_id 只对应
    message_id 指定的这一条记录；没有可靠投递索引时留空，不能推广到整块。
    """

    scope: str
    conversation_id: str
    source_id: str
    bot_id: str
    block_id: str
    message_id: str
    start_sequence: int
    capacity: int
    received_through: int
    first_retained: int
    first_sequence: int
    last_sequence: int
    retained: int

    def __post_init__(self) -> None:
        # 会话校验依赖 cache_message 的作用域常量，延迟导入避免初始化环。
        from ..utils.history_session import validate_history_session

        validate_history_session(self.scope, self.conversation_id)
        if any(type(value) is not str or (value and not value.strip())
               for value in (self.source_id, self.bot_id)):
            raise ValueError("历史来源凭据无效")
        if type(self.block_id) is not str or not self.block_id.strip():
            raise ValueError("历史块标识无效")
        numbers = (
            self.start_sequence, self.capacity, self.received_through, self.first_retained,
            self.first_sequence, self.last_sequence, self.retained,
        )
        if (any(type(value) is not int or not 1 <= value < 2**63 for value in numbers)
                or self.last_sequence - self.first_sequence + 1 != self.retained):
            raise ValueError("历史保留范围无效")
        if (not 1 <= self.first_retained <= self.received_through <= self.capacity <= 200
                or self.start_sequence + self.received_through - 1 > self.last_sequence
                or self.first_retained != max(1, self.first_sequence - self.start_sequence + 1)):
            raise ValueError("原块范围与历史保留范围不一致")
        if (type(self.message_id) is not str or not 1 <= len(self.message_id) <= 3
                or self.message_id[0] == "0" or not self.message_id.isascii()
                or not self.message_id.isdecimal()
                or not self.first_retained <= int(self.message_id) <= self.received_through):
            raise ValueError("历史凭据未指向仍保留的原位置")

    @property
    def sequence(self) -> int:
        """原块的起始序号在部分裁剪后保持不变。"""

        return self.start_sequence + int(self.message_id) - 1

    @property
    def version(self) -> tuple[int, int]:
        """同库正常追加和前缀裁剪的进度，不能识别换库、回档或原位改写。"""

        return self.last_sequence, self.retained
