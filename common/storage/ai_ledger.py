"""AI 回合库的独立事务。每个作用域和完整 UMO 一个文件，文件内再隔离机器人账号。"""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from ..models.memory_message import MemorySource
from .history_busy import begin_history_write


def _initialize(db, source: MemorySource):
    """不在已有表或未知版本的文件中建表。所有 DDL 都在同一写事务中。"""

    db.execute("CREATE TABLE owner (id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT, umo TEXT, origin TEXT)")
    db.execute(
        "INSERT INTO owner VALUES(1,?,?,?)", (source.scope, source.unified_msg_origin, source.group_id)
    )
    db.execute("""CREATE TABLE actions (
        serial INTEGER PRIMARY KEY AUTOINCREMENT, round_id TEXT UNIQUE NOT NULL,
        bot TEXT NOT NULL, state TEXT NOT NULL, center INTEGER, created REAL NOT NULL,
        sync TEXT NOT NULL DEFAULT 'none')""")
    db.execute("""CREATE TABLE inputs (
        token TEXT PRIMARY KEY, round_id TEXT NOT NULL REFERENCES actions(round_id) ON DELETE CASCADE
    ) WITHOUT ROWID""")
    db.execute("CREATE INDEX by_round ON inputs(round_id)")
    db.execute("""CREATE TABLE replies (
        serial INTEGER PRIMARY KEY AUTOINCREMENT, round_id TEXT NOT NULL UNIQUE REFERENCES actions(round_id),
        bot TEXT NOT NULL, body TEXT NOT NULL, checksum TEXT NOT NULL)""")
    db.execute("CREATE INDEX by_account ON replies(bot,serial)")
    db.execute("CREATE TABLE totals (bot TEXT PRIMARY KEY, retained INTEGER NOT NULL CHECK(retained>=0))")
    db.execute("PRAGMA user_version=1")


def _guard(db, source, write):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if write and version == 0 and db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
        _initialize(db, source)
        return
    if version != 1:
        raise ValueError("AI 回合文件版本不受支持")
    row = db.execute("SELECT scope,umo,origin FROM owner WHERE id=1").fetchone()
    if not row or tuple(row) != (source.scope, source.unified_msg_origin, source.group_id):
        raise ValueError("AI 回合文件归属不匹配")
    # 不改变已有表结构。丢了输入索引或已确认记录时不再猜测是否可以重试。
    if db.execute(
        """SELECT 1 FROM actions a LEFT JOIN replies r ON a.round_id=r.round_id
            WHERE a.bot=? AND ((a.state='sent') != (r.round_id IS NOT NULL)
            OR r.bot != a.bot OR NOT EXISTS (SELECT 1 FROM inputs i WHERE i.round_id=a.round_id))
            LIMIT 1""",
        (source.bot_id,),
    ).fetchone():
        raise ValueError("AI 回合动作与记录不一致")
    count = db.execute("SELECT count(*) FROM replies WHERE bot=?", (source.bot_id,)).fetchone()[0]
    total = db.execute("SELECT retained FROM totals WHERE bot=?", (source.bot_id,)).fetchone()
    if count != (total[0] if total else 0):
        raise ValueError("AI 回合记录计数冲突")


@contextmanager
def ai_transaction(path: Path, source: MemorySource, *, write: bool):
    """只在业务线程内用同步数据库。授权、模型调用和平台等待始终在事务之外。"""

    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("AI 历史路径不可为符号链接")
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    target = path if write else path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(target, uri=not write, timeout=10, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            begin_history_write(db)
        else:
            db.execute("BEGIN")
        try:
            _guard(db, source, write)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
