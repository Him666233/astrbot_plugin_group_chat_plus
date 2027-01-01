"""按单会话的原生投递标识去重。只在写事务内读写定位信息，不保存正文副本。"""

from __future__ import annotations

import sqlite3

from ..models.cache_message import HistoryReceipt


class HistoryDeliveryConflict(ValueError):
    """投递、目标记录或待清理原块存在明确冲突，当前事务必须回滚。"""


def delivery_identity(
    bot_id: str, sender_id: str, platform_message_id: str,
) -> tuple[str, str, str] | None:
    """只用可识别的原生 ID。缺失、0 或占位时宁可保留两条，不根据正文猜测。"""

    if not isinstance(platform_message_id, str):
        return None
    native = platform_message_id.strip()
    if native.lower() in {"", "0", "none", "null", "unknown"}:
        return None
    return bot_id, sender_id, native


def find_delivery(
    db: sqlite3.Connection, identity: tuple[str, str, str],
) -> HistoryReceipt | None:
    """旧库首次使用时增加索引表。已有记录缺少可靠的机器人归属，不推断去重键。"""

    # UMO 和类型已通过当前库的归属校验。外键级联只清理已淘汰的消息对应的索引项。
    db.execute("""
        CREATE TABLE IF NOT EXISTS history_deliveries (
            bot TEXT NOT NULL, sender TEXT NOT NULL, native TEXT NOT NULL,
            seq INTEGER NOT NULL UNIQUE REFERENCES messages(seq) ON DELETE CASCADE,
            PRIMARY KEY(bot, sender, native)
        ) WITHOUT ROWID
    """)
    row = db.execute("""
        SELECT b.block_id, m.position, m.seq, b.capacity
        FROM history_deliveries AS d
        LEFT JOIN messages AS m ON m.seq = d.seq
        LEFT JOIN blocks AS b ON b.start_seq = m.block_start
        WHERE d.bot = ? AND d.sender = ? AND d.native = ?
    """, identity).fetchone()
    if row is None:
        return None
    # 左连接保留已命中的投递键。原消息或块头缺失时必须在清理前停止，
    # 否则淘汰原消息会级联删除索引，让同一投递以新地址再次写入。
    block_id, position, sequence, capacity = row
    if sequence is None or block_id is None:
        raise HistoryDeliveryConflict("历史投递索引缺少原消息或原块，已拒绝清理和追加")
    return HistoryReceipt(
        block_id=block_id, message_id=str(position), sequence=sequence,
        removed_count=0, block_complete=position == capacity, duplicate=True,
    )


def remember_delivery(
    db: sqlite3.Connection, identity: tuple[str, str, str], sequence: int,
) -> None:
    """与消息一并提交，插入冲突会使本条写入及清理一起回滚。"""

    db.execute(
        "INSERT INTO history_deliveries(bot,sender,native,seq) VALUES(?,?,?,?)",
        (*identity, sequence),
    )
