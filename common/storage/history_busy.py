"""在工作线程内有限重试获取会话写锁。事务一旦开启就不重放。"""

from __future__ import annotations

import sqlite3
import time


# SQLite 每轮先自行等待，仍繁忙时再退避。八轮等待和七次退避合计约十秒。
_LOCK_WAIT_MS = 1200
_ATTEMPTS = 8


def _is_busy(error: sqlite3.OperationalError) -> bool:
    """扩展错误码的低八位是 SQLite 主错误码。磁盘、权限等错误应直接上报。"""

    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(code, int) and (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _acquire_write_lock(db: sqlite3.Connection) -> None:
    """只有尚未进入事务的锁冲突才可以重试，锁由同一次调用持有至提交或回滚。"""

    for attempt in range(_ATTEMPTS):
        try:
            # 默认回滚日志模式下，IMMEDIATE 允许读事务拖住最后的 COMMIT。
            # 将读锁等待前移至校验策略之前，避免按已失效的旧策略清理历史。
            db.execute("BEGIN EXCLUSIVE")
            return
        except sqlite3.OperationalError as exc:
            if db.in_transaction or not _is_busy(exc) or attempt + 1 == _ATTEMPTS:
                raise
            time.sleep(min(0.01 * 2**attempt, 0.16))


def begin_history_write(db: sqlite3.Connection) -> None:
    """仅在获取写锁期间缩短每轮等待，锁定后恢复连接原有的提交等待时限。"""

    original = db.execute("PRAGMA busy_timeout").fetchone()[0]
    db.execute(f"PRAGMA busy_timeout={_LOCK_WAIT_MS}")
    try:
        _acquire_write_lock(db)
    finally:
        db.execute(f"PRAGMA busy_timeout={original}")
