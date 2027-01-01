"""单会话 SQLite 文件的建表、归属核验和事务边界。每次操作只打开一个文件。"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from .history_busy import begin_history_write
from .history_integrity import verify_history_size


_SCHEMA_VERSION = 1


def _initialize(db: sqlite3.Connection, scope: str, umo: str) -> None:
    """只初始化空库。逐条执行 DDL，避免 executescript 隐式提交外层事务。"""

    db.execute("""
        CREATE TABLE history (
            id INTEGER PRIMARY KEY CHECK (id=1),
            scope TEXT NOT NULL, umo TEXT NOT NULL,
            last_seq INTEGER NOT NULL DEFAULT 0,
            retained INTEGER NOT NULL DEFAULT 0 CHECK (retained BETWEEN 0 AND last_seq)
        )
    """)
    db.execute("INSERT INTO history(id,scope,umo) VALUES(1,?,?)", (scope, umo))
    # start_seq 永远指向建块时的首序号。部分裁剪之后继续用原值作为翻页游标。
    db.execute("""
        CREATE TABLE blocks (
            start_seq INTEGER PRIMARY KEY, block_id TEXT NOT NULL UNIQUE,
            created_at REAL NOT NULL, capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 200)
        )
    """)
    db.execute("""
        CREATE TABLE messages (
            seq INTEGER PRIMARY KEY, block_start INTEGER NOT NULL REFERENCES blocks(start_seq),
            position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 200),
            text TEXT NOT NULL, sender_id TEXT NOT NULL, platform_message_id TEXT NOT NULL,
            received_at REAL NOT NULL,
            UNIQUE(block_start, position)
        )
    """)
    db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


def _check_owner(db: sqlite3.Connection, scope: str, umo: str, write: bool) -> None:
    """在同一事务中核对版本、来源和类型。遇到错放的库，禁止改写或删除。"""

    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and write and db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
        _initialize(db, scope, umo)
        return
    if version != _SCHEMA_VERSION:
        raise ValueError("未知的历史数据库版本，已保留原文件")
    row = db.execute("SELECT scope, umo FROM history WHERE id=1").fetchone()
    if row is None or (row["scope"], row["umo"]) != (scope, umo):
        raise ValueError("历史文件归属与当前会话不一致，已拒绝操作")


@contextmanager
def history_transaction(
    path: Path, scope: str, umo: str, *, write: bool
) -> Iterator[sqlite3.Connection]:
    """写入先取得数据库写锁，再判断容量；异常或提交失败回滚，查询不会创建新库。"""

    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("历史会话路径不能是符号链接")
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    # 只读连接的 URI 由 pathlib 编码，兼容中文、空格、井号和 Windows 盘符。
    target = path if write else path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(target, uri=not write, timeout=10, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA temp_store = FILE")
        if write:
            begin_history_write(db)
        else:
            db.execute("BEGIN")
        try:
            # cache_size 可能读取文件头，等锁成功后再设置，避免绕过上面的有限重试。
            db.execute("PRAGMA cache_size = -1024")
            _check_owner(db, scope, umo, write)
            if write:
                verify_history_size(db)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
