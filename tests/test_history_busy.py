"""只允许在获取历史写锁阶段重试，模拟抢锁、长期占用及提交阶段冲突。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, call, patch

from ..common.storage import history_busy
from ..common.storage.cache_message_ledger import history_transaction


_UMO = "test:GroupMessage:123"


class HistoryBusyTests(unittest.TestCase):
    """使用两个临时库连接构造真实锁争用。缩短等待只影响测试。"""

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "test.sqlite3"
        with history_transaction(self.path, "group", _UMO, write=True):
            pass
        self.blocker = self.enterContext(closing(
            sqlite3.connect(self.path, isolation_level=None)
        ))
        self.enterContext(patch.object(history_busy, "_LOCK_WAIT_MS", 0))
        self.sleep = self.enterContext(patch.object(history_busy.time, "sleep"))

    def test_retry_when_another_writer_releases_lock(self) -> None:
        self.blocker.execute("BEGIN IMMEDIATE")
        self.sleep.side_effect = lambda _: self.blocker.rollback()
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 10_000)
        self.sleep.assert_called_once_with(0.01)

    def test_long_exclusive_lock_exhausts_bounded_attempts(self) -> None:
        self.blocker.execute("BEGIN EXCLUSIVE")
        with self.assertRaises(sqlite3.OperationalError) as caught:
            with history_transaction(self.path, "group", _UMO, write=True):
                self.fail("写锁尚未取得")
        self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
        self.assertEqual(self.sleep.call_args_list, [
            call(0.01), call(0.02), call(0.04), call(0.08), call(0.16), call(0.16), call(0.16)
        ])

    def test_retry_extended_locked_but_not_other_operational_errors(self) -> None:
        db = Mock(in_transaction=False)
        locked = sqlite3.OperationalError("locked")
        locked.sqlite_errorcode = sqlite3.SQLITE_LOCKED_SHAREDCACHE
        full = sqlite3.OperationalError("full")
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        db.execute.side_effect = (locked, full)
        with self.assertRaises(sqlite3.OperationalError) as caught:
            history_busy._acquire_write_lock(db)
        self.assertIs(caught.exception, full)
        self.assertEqual(db.execute.call_args_list, [call("BEGIN EXCLUSIVE")] * 2)
        self.sleep.assert_called_once()

    def test_read_lock_wait_precedes_policy_check_and_business_sql(self) -> None:
        self.blocker.execute("BEGIN")
        self.blocker.execute("SELECT id FROM history").fetchone()
        self.sleep.side_effect = lambda _: self.blocker.rollback()
        with history_transaction(self.path, "group", _UMO, write=True):
            self.sleep.assert_called_once_with(0.01)
            self.assertFalse(self.blocker.in_transaction)

    def test_commit_conflict_rolls_back_without_replaying_transaction(self) -> None:
        # 在提交点模拟故障，已执行的业务 SQL 不应重试。
        with self.assertRaises(sqlite3.DatabaseError):
            with history_transaction(self.path, "group", _UMO, write=True) as db:
                db.execute("UPDATE history SET last_seq=99")
                db.set_authorizer(lambda op, action, *_: (
                    sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_TRANSACTION and action == "COMMIT"
                    else sqlite3.SQLITE_OK
                ))
        self.sleep.assert_not_called()
        self.assertEqual(self.blocker.execute("SELECT last_seq FROM history").fetchone()[0], 0)
