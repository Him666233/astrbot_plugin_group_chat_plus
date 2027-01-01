"""会话事实计数保护。隔离测试 v1 库升级与外部改库，不触碰插件数据目录。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ..common.models.config import MessageHistoryConfig
from ..common.storage.cache_message_ledger import _initialize, history_transaction
from ..common.storage.history_writer import append_message


_UMO = "test:GroupMessage:123"


def _append(db: sqlite3.Connection, n: int) -> None:
    """写满 5 条时会清理 2 条，测试可以在删除范围之外注入缺口。"""

    append_message(
        db, history=MessageHistoryConfig(5, 2), capacity=3, text=str(n),
        sender_id="甲", platform_message_id=str(n), received_at=1.0,
    )


class HistoryIntegrityTests(unittest.TestCase):
    """历史文件被其他连接编辑后，如果计数异常，必须先于下一次删除拒绝写入。"""

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "test.sqlite3"

    def _seed(self, *, legacy: bool = False) -> None:
        """构造旧版或带保护的历史文件。"""

        if legacy:
            with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                _initialize(db, "group", _UMO)
                for n in range(1, 6):
                    _append(db, n)
            return
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            for n in range(1, 6):
                _append(db, n)

    def _expect_rejection(self, expected: list[int]) -> None:
        """模拟下一条到达，检查在业务写入之前拒绝且没有额外清理。"""

        with self.assertRaises(ValueError):
            with history_transaction(self.path, "group", _UMO, write=True):
                self.fail("计数或序号异常时不能进入写入逻辑")
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            actual = [row[0] for row in db.execute("SELECT seq FROM messages ORDER BY seq")]
        self.assertEqual(actual, expected)

    def test_legacy_first_write_only_creates_guard_after_verification(self) -> None:
        self._seed(legacy=True)
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            self.assertIsNone(db.execute(
                "SELECT name FROM sqlite_master WHERE name='history_size'"
            ).fetchone())
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            self.assertEqual(db.execute("SELECT actual FROM history_size").fetchone()[0], 5)
            _append(db, 6)
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT actual FROM history_size").fetchone()[0], 4)

    def test_legacy_count_drift_rejected_before_upgrade(self) -> None:
        self._seed(legacy=True)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("DELETE FROM messages WHERE seq=3")
        self._expect_rejection([1, 2, 4, 5])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute(
                "SELECT name FROM sqlite_master WHERE name='history_size'"
            ).fetchone())

    def test_missing_middle_message_outside_trim_window_is_detected(self) -> None:
        self._seed()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("DELETE FROM messages WHERE seq=3")
        self._expect_rejection([1, 2, 4, 5])

    def test_metadata_smaller_than_actual_count_is_rejected(self) -> None:
        self._seed()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("UPDATE history SET retained=4")
        self._expect_rejection([1, 2, 3, 4, 5])

    def test_hole_rejected_even_with_correct_total(self) -> None:
        self._seed()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("DELETE FROM messages WHERE seq=3")
            db.execute("UPDATE history SET retained=4")
        self._expect_rejection([1, 2, 4, 5])

    def test_edited_sequence_rejected_even_if_count_unchanged(self) -> None:
        self._seed()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("UPDATE messages SET seq=6 WHERE seq=3")
        self._expect_rejection([1, 2, 4, 5, 6])

    def test_missing_and_replaced_trigger_cannot_silently_disable_guard(self) -> None:
        self._seed()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("DROP TRIGGER history_size_delete")
        self._expect_rejection([1, 2, 3, 4, 5])
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("""
                CREATE TRIGGER history_size_delete AFTER DELETE ON messages
                BEGIN SELECT 1; END
            """)
        self._expect_rejection([1, 2, 3, 4, 5])
