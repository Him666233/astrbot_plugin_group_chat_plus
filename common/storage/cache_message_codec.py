"""按需解码已定位的消息或单个小块。容量判断和清理不会调用本模块。"""

from __future__ import annotations

import sqlite3

from ..models.cache_message import CachedMessage, CachedMessageBlock
from ..utils.cache_message_ids import format_block_message_id


def decode_message(row: sqlite3.Row) -> CachedMessage:
    """保持原始文本、接收时间和块内序号。"""

    return CachedMessage(
        message_id=format_block_message_id(row["position"]),
        text=row["text"], sender_id=row["sender_id"],
        platform_message_id=row["platform_message_id"],
        received_at=row["received_at"], sequence=row["seq"],
    )


def read_block(
    db: sqlite3.Connection, header: sqlite3.Row, scope: str, conversation_id: str,
) -> CachedMessageBlock:
    """按块索引读取至多 200 条记录，部分裁剪后不补齐空位。"""

    rows = db.execute(
        "SELECT * FROM messages WHERE block_start=? ORDER BY position LIMIT 200",
        (header["start_seq"],),
    )
    return CachedMessageBlock(
        block_id=header["block_id"], scope=scope, conversation_id=conversation_id,
        created_at=header["created_at"], start_sequence=header["start_seq"],
        capacity=header["capacity"], messages=tuple(map(decode_message, rows)),
    )
