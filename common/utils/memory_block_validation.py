"""用独立目录核对原始历史块。只报告差异，不能重排、回填、查询或触发回复。"""

from dataclasses import dataclass
from typing import Literal

from ..models.memory_block import MemoryMessageBlock
from ..models.memory_block_index import MemoryBlockIndex
from ..models.memory_message import MemorySource
from .memory_slot import memory_slot


@dataclass(frozen=True, slots=True)
class BlockCheck:
    """只返回固定原因与块内位置。恢复前仍要重新核实当前权限、账号和版本。"""

    status: Literal[
        "ok", "unknown", "trimmed", "missing_block", "empty_block", "missing_slots",
        "wrong_source", "wrong_block", "invalid_address", "unexpected_slot",
        "out_of_order", "content_mismatch", "invalid_directory",
    ]
    missing: tuple[int, ...] = ()


def check_memory_block(
    source: MemorySource, index: MemoryBlockIndex | None, block: MemoryMessageBlock | None,
) -> BlockCheck:
    """同一规则用于当前块和旧块。source 来自本次经核实的调用方，不能从待查块取。"""

    if index is None:
        return BlockCheck("unknown")
    if index.key.source != source or (block is not None and block.key.source != source):
        return BlockCheck("wrong_source")
    if block is not None and block.key != index.key:
        return BlockCheck("wrong_block")
    positions = index.expected_positions
    if positions is None or len(index.slots) != len(positions):
        return BlockCheck("unknown")
    if not positions:
        # 有旧副本也不得再用，不能因为内存中找不到它而重新取回。
        return BlockCheck("trimmed")
    if block is None:
        return BlockCheck("missing_block", tuple(positions))
    if not block.messages:
        return BlockCheck("empty_block", tuple(positions))
    return _compare_slots(index, block)


def _compare_slots(index: MemoryBlockIndex, block: MemoryMessageBlock) -> BlockCheck:
    """位置与凭据逐项比对。出现错属、过期位置或内容冲突时优先隔离，不能当缺行补齐。"""

    expected = {slot.position: slot for slot in index.slots}
    seen: set[int] = set()
    previous = 0
    for message in block.messages:
        if message.source != index.key.source:
            return BlockCheck("wrong_source")
        try:
            actual = memory_slot(index.key, message)
        except ValueError:
            return BlockCheck("invalid_address")
        position = actual.position
        if position not in expected:
            return BlockCheck("unexpected_slot")
        if position <= previous:
            return BlockCheck("out_of_order")
        if actual != expected[position]:
            return BlockCheck("content_mismatch")
        previous = position
        seen.add(position)
    missing = tuple(position for position in expected if position not in seen)
    return BlockCheck("missing_slots", missing) if missing else BlockCheck("ok")
