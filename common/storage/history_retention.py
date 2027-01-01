"""仅依靠会话计数和整数主键定位最旧前缀，清理时不取回消息正文。"""

from __future__ import annotations

import sqlite3

from ..models.config import MessageHistoryConfig
from .history_delivery import HistoryDeliveryConflict


# 用户指定大批量时限制每条 DELETE 暂存的行号数量，分段总量仍为本次配置的条数。
_DELETE_WINDOW = 1024


def _verify_prefix_blocks(db: sqlite3.Connection, first: int, count: int) -> None:
    """新投递查重不触及旧键。删除前只检查本批原块，避免下一条消息清掉损坏现场。"""

    # 按消息主键限制范围，按块主键核对归属。跨多段清理也必须在第一条 DELETE 前完成。
    conflict = db.execute("""
        SELECT 1 FROM messages AS m
        LEFT JOIN blocks AS b ON b.start_seq = m.block_start
        WHERE m.seq BETWEEN ? AND ?
          AND (b.start_seq IS NULL OR m.seq < b.start_seq OR m.seq - b.start_seq >= b.capacity)
        LIMIT 1
    """, (first, first + count - 1)).fetchone()
    if conflict is not None:
        raise HistoryDeliveryConflict("待清理消息缺少原块或序号超出原块容量")


def _remove_prefix(db: sqlite3.Connection, first: int, count: int) -> None:
    """按主键范围分段清理，所有分段仍属于同一个事务。"""

    end = first + count
    for start in range(first, end, _DELETE_WINDOW):
        stop = min(start + _DELETE_WINDOW, end)
        cursor = db.execute("DELETE FROM messages WHERE seq <= ?", (stop - 1,))
        if cursor.rowcount != stop - start:
            raise ValueError("历史计数与实际删除数不一致，取消本次写入")

        # 只删已完全腾空的块头。部分裁剪的块（即使只剩一条）也必须保留。
        db.execute("""
            DELETE FROM blocks WHERE start_seq < COALESCE(
                (SELECT block_start FROM messages ORDER BY seq LIMIT 1), ?
            )
        """, (stop,))


def make_room(db: sqlite3.Connection, history: MessageHistoryConfig) -> tuple[int, int]:
    """给即将写入的一条消息留位，返回新序号和删除数。必须在已核验的写事务中调用。"""

    last, count = db.execute("SELECT last_seq, retained FROM history WHERE id=1").fetchone()
    # 零表示只追加。即使已有历史远超当前上限，也不触发任何淘汰。
    if history.trim_count == 0 or count < history.max_messages:
        return last + 1, 0

    # 上限只决定何时触发。本次新增只清一批，即使刚调低上限或从只追加恢复，
    # 也不额外追删积压。每次删 1 条再写 1 条会维持现有总数，删多条才会逐步下降。
    first = last - count + 1
    _verify_prefix_blocks(db, first, history.trim_count)
    _remove_prefix(db, first, history.trim_count)
    return last + 1, history.trim_count
