"""写入前与仓储复核时检查会话计数及主键区间，避免误删或交付失真的保留范围。"""

from __future__ import annotations

import sqlite3


# history.retained 由业务写入器按策略更新。这里另设一行，由数据库按实际增删维护，
# 也覆盖其他连接对 messages 的手工改动。旧版 v1 不含这三个对象，第一次写时一起建立。
_GUARD_SCHEMA = {
    "history_size": """CREATE TABLE history_size (
        id INTEGER PRIMARY KEY CHECK (id=1),
        actual INTEGER NOT NULL CHECK (actual>=0)
    )""",
    "history_size_insert": """CREATE TRIGGER history_size_insert AFTER INSERT ON messages
        BEGIN UPDATE history_size SET actual=actual+1 WHERE id=1; END""",
    "history_size_delete": """CREATE TRIGGER history_size_delete AFTER DELETE ON messages
        BEGIN UPDATE history_size SET actual=actual-1 WHERE id=1; END""",
}


def _guard_installed(db: sqlite3.Connection) -> bool:
    """只接受完整保护结构或原始 v1。触发器丢失或被改写时不能信任计数。"""

    rows = db.execute(
        "SELECT name,sql FROM sqlite_master WHERE name IN (?,?,?)", tuple(_GUARD_SCHEMA)
    )
    existing = {name: definition for name, definition in rows}
    if not existing:
        return False
    if existing != _GUARD_SCHEMA:
        raise ValueError("历史计数表或触发器不完整，已拒绝操作")
    return True


def _actual_size(db: sqlite3.Connection, installed: bool) -> int:
    """旧库只在升级时由 SQLite 统计一次数量，常规写入仅读取一行独立计数。"""

    if not installed:
        return db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    row = db.execute("SELECT actual FROM history_size WHERE id=1").fetchone()
    if row is None or type(row[0]) is not int:
        raise ValueError("缺少有效的历史消息计数，已拒绝操作")
    return row[0]


def _verify_range(db: sqlite3.Connection, actual: int) -> tuple[int, int]:
    """主键唯一，首尾与数量同时吻合才能证明整个保留区间没有缺口。"""

    last, retained = db.execute("SELECT last_seq,retained FROM history WHERE id=1").fetchone()
    if (type(last) is not int or type(retained) is not int
            or not 0 <= retained <= last or retained != actual):
        raise ValueError("历史保留数与实际记录不符，已拒绝操作")
    # 两次主键端点查找，同时核对首尾记录的块序号。首块允许被部分清理，起点可以
    # 小于首条保留序号。避免用组合聚合遍历主键，也不读取消息正文或平台元数据。
    first = db.execute("SELECT seq,block_start FROM messages ORDER BY seq LIMIT 1").fetchone()
    if first is None and last == 0:
        return last, retained
    newest = db.execute("SELECT seq,block_start FROM messages ORDER BY seq DESC LIMIT 1").fetchone()
    if (not retained or first is None or newest is None
            or (first[0], newest[0]) != (last - retained + 1, last)):
        raise ValueError("历史消息序号不连续或与计数不符，已拒绝操作")
    if not (1 <= first[1] <= first[0] and first[1] <= newest[1] <= last):
        raise ValueError("历史首尾消息的块序号异常，已拒绝操作")
    return last, retained


def checked_history_range(db: sqlite3.Connection) -> tuple[int, int] | None:
    """在当前快照核验库尾与保留数。只读旧库缺独立计数时不升级、不扫描。"""

    if not _guard_installed(db):
        return None
    return _verify_range(db, _actual_size(db, installed=True))


def verify_history_size(db: sqlite3.Connection) -> None:
    """在核验归属的写事务中检查数据，旧库通过验证后才建立保护结构。"""

    installed = _guard_installed(db)
    actual = _actual_size(db, installed)
    _verify_range(db, actual)
    if not installed:
        for sql in _GUARD_SCHEMA.values():
            db.execute(sql)
        db.execute("INSERT INTO history_size(id,actual) VALUES(1,?)", (actual,))
