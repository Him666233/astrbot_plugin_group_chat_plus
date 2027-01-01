"""内存中的原始历史块。保留仓储分块，允许表达空壳和缺行供校验。"""

from dataclasses import dataclass

from .memory_message import MemoryMessage, MemorySource


@dataclass(frozen=True, slots=True)
class MemoryBlockKey:
    """建块时确定的身份。改配置或裁剪前缀都不能改变它。"""

    source: MemorySource
    block_id: str
    start_sequence: int
    capacity: int

    def __post_init__(self) -> None:
        if type(self.source) is not MemorySource:
            raise ValueError("历史块来源无效")
        if type(self.block_id) is not str or not self.block_id.strip():
            raise ValueError("历史块标识无效")
        if type(self.start_sequence) is not int or not 1 <= self.start_sequence < 2**63:
            raise ValueError("历史块起始序号无效")
        if type(self.capacity) is not int or not 1 <= self.capacity <= 200:
            raise ValueError("历史块原始容量无效")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryMessageBlock:
    """只读实际内容。不得在构造时排序、过滤或补位，否则会掩盖损坏。"""

    key: MemoryBlockKey
    messages: tuple[MemoryMessage, ...]

    def __post_init__(self) -> None:
        if type(self.key) is not MemoryBlockKey or type(self.messages) is not tuple:
            raise ValueError("需要块身份及不可变消息序列")
        if any(type(item) is not MemoryMessage for item in self.messages):
            raise ValueError("块内仅允许只读内存消息")
