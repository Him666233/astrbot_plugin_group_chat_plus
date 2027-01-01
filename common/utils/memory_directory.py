"""检查同一会话的一批目标块，按原目录逐块返回结果，不允许跨块补位。"""

from ..models.memory_block import MemoryMessageBlock
from ..models.memory_block_index import MemoryBlockIndex
from ..models.memory_message import MemorySource
from .memory_block_validation import BlockCheck, check_memory_block


def check_memory_directory(
    source: MemorySource,
    indexes: tuple[MemoryBlockIndex, ...] | None,
    blocks: tuple[MemoryMessageBlock, ...],
) -> tuple[BlockCheck, ...]:
    """仅检查调用方已明确选取的原块。目录丢失与明确选取零块含义不同。

    有缺块时，后续块仍按原 ID 匹配。整批边界不可靠时仅返回一个错误，
    不能从其他块抽取位置来“修复”目录。选取范围允许不连续，不推断间隔归属。
    """

    if indexes is None:
        return (BlockCheck("unknown"),)
    if any(item.key.source != source for item in (*indexes, *blocks)):
        return (BlockCheck("wrong_source"),)
    if not _ordered_indexes(indexes):
        return (BlockCheck("invalid_directory"),)
    by_id = {block.key.block_id: block for block in blocks}
    # 保留输入顺序进行比较，先排序或只转字典会漏掉重复、意外块与整块互换。
    expected_order = [item.key.block_id for item in indexes if item.key.block_id in by_id]
    if len(by_id) != len(blocks) or list(by_id) != expected_order:
        return (BlockCheck("wrong_block"),)
    return tuple(
        check_memory_block(source, item, by_id.get(item.key.block_id)) for item in indexes
    )


def _ordered_indexes(indexes: tuple[MemoryBlockIndex, ...]) -> bool:
    """检查目录自身。使用已收末位而非容量，允许更改容量后提前结束的历史块。"""

    ids: set[str] = set()
    last = 0
    retained = False
    for index in indexes:
        key = index.key
        if key.block_id in ids or key.start_sequence <= last:
            return False
        # 同一快照的裁剪只能删除全库前缀。旧块仍有记录时，新块不可能已删头。
        first = index.first_retained
        if first is not None:
            if retained and first > 1:
                return False
            if first <= index.received_through:
                retained = True
        last = key.start_sequence + index.received_through - 1
        ids.add(key.block_id)
    return True
