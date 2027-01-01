"""小块分配规则。进度取自数据库的末条序号，重启、并发写入和部分淘汰都不重编号。"""

from __future__ import annotations

from dataclasses import dataclass

from .cache_message_ids import generate_block_id


@dataclass(frozen=True, slots=True)
class BlockSlot:
    """一条新记录要写入的位置。"""

    block_id: str
    start: int
    position: int


def next_block_slot(
    sequence: int, capacity: int, now: float, previous: tuple[str, int, int] | None
) -> BlockSlot:
    """块大小变化时从新块开始。旧块即使没满也仍可按原地址查询。"""

    if previous is not None:
        block_id, start, old_capacity = previous
        position = sequence - start + 1
        if capacity == old_capacity and 1 < position <= capacity:
            return BlockSlot(block_id, start, position)
    return BlockSlot(generate_block_id(now), sequence, 1)
