"""在同一写事务中完成清理、选块、写入与计数更新。"""

from __future__ import annotations

import sqlite3

from ..models.cache_message import HistoryReceipt
from ..models.config import MessageHistoryConfig
from ..utils.cache_message_collector import next_block_slot
from ..utils.cache_message_ids import format_block_message_id
from .history_retention import make_room


def append_message(
    db: sqlite3.Connection, *, history: MessageHistoryConfig, capacity: int,
    text: str, sender_id: str, platform_message_id: str, received_at: float,
) -> HistoryReceipt:
    """只读末块头，首条即建块。写失败时外层事务会把已清理的记录一并恢复。"""

    sequence, removed = make_room(db, history)
    last = db.execute(
        "SELECT block_id, start_seq, capacity FROM blocks ORDER BY start_seq DESC LIMIT 1"
    ).fetchone()
    slot = next_block_slot(sequence, capacity, received_at, tuple(last) if last else None)
    if slot.position == 1:
        db.execute(
            "INSERT INTO blocks(start_seq,block_id,created_at,capacity) VALUES(?,?,?,?)",
            (slot.start, slot.block_id, received_at, capacity),
        )
    db.execute("""
        INSERT INTO messages(seq,block_start,position,text,sender_id,platform_message_id,received_at)
        VALUES(?,?,?,?,?,?,?)
    """, (sequence, slot.start, slot.position, text, sender_id, platform_message_id, received_at))
    db.execute(
        "UPDATE history SET last_seq=?, retained=retained+1-? WHERE id=1",
        (sequence, removed),
    )
    return HistoryReceipt(
        block_id=slot.block_id, message_id=format_block_message_id(slot.position),
        sequence=sequence, removed_count=removed, block_complete=slot.position == capacity,
    )
