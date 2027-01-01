"""独立于内存正文的块目录证据。只表达该版本的已收范围和仍需保留的位置。"""

from dataclasses import dataclass

from .memory_block import MemoryBlockKey


@dataclass(frozen=True, slots=True, repr=False)
class MemorySlot:
    """位置与写入当时的校验值。校验值仅用于识别意外替换，不授予读取权限。"""

    position: int
    fingerprint: bytes

    def __post_init__(self) -> None:
        if type(self.position) is not int or not 1 <= self.position <= 200:
            raise ValueError("目录位置无效")
        if type(self.fingerprint) is not bytes or len(self.fingerprint) != 16:
            raise ValueError("目录校验值无效")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryBlockIndex:
    """一个原块的一份独立目录，不能由待检查的正文反推。

    received_through 为本块已确认的末位，不能填入当前配置容量。
    first_retained 为已核实的保留首位，末位加一表示整块已清理，None 表示未知。
    slots 保存从可信来源获得的独立位置凭据，缺凭据时校验返回证据不足。
    """

    key: MemoryBlockKey
    received_through: int
    first_retained: int | None
    slots: tuple[MemorySlot, ...]

    def __post_init__(self) -> None:
        if type(self.key) is not MemoryBlockKey:
            raise ValueError("目录缺少原始块身份")
        end = self.received_through
        if type(end) is not int or not 1 <= end <= self.key.capacity:
            raise ValueError("目录已收末位无效")
        if self.key.start_sequence + end - 1 >= 2**63:
            raise ValueError("目录末序超出仓储范围")
        first = self.first_retained
        if first is not None and (type(first) is not int or not 1 <= first <= end + 1):
            raise ValueError("目录保留首位无效")
        if type(self.slots) is not tuple or any(type(s) is not MemorySlot for s in self.slots):
            raise ValueError("目录位置凭据必须是只读序列")
        previous = (first or 1) - 1
        for slot in self.slots:
            if not previous < slot.position <= end:
                raise ValueError("目录位置重复、乱序或超出保留范围")
            previous = slot.position

    @property
    def expected_positions(self) -> range | None:
        """保留范围不明不能解释为空块。未收到的尾部永远不进入预期位置。"""

        if self.first_retained is None:
            return None
        return range(self.first_retained, self.received_through + 1)
