"""单会话 SQLite 事务回归，覆盖容量操作的读写边界、归属校验和故障回滚。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import MessageHistoryConfig
from ..common.storage.cache_message_ledger import history_transaction
from ..common.storage.history_integrity import verify_history_size
from ..common.storage.history_writer import append_message


_UMO = "qq:GroupMessage:42"
_POLICY = MessageHistoryConfig(max_messages=3, trim_count=2)


def _write(db: sqlite3.Connection, text: str) -> HistoryReceipt:
    """每块两条，第四次写入将在同一事务内触发消息删除和空块清理。"""

    return append_message(
        db, history=_POLICY, capacity=2, text=text,
        sender_id="用户", platform_message_id="关联", received_at=100.0,
    )


class CacheMessageLedgerTests(unittest.TestCase):
    """模拟独立连接访问同一文件，不依赖真实插件数据目录。"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "历史 # 1 %2F" / "group" / "test.sqlite3"

    def _seed(self) -> None:
        """填至上限，留下一个完整小块和一个尚未填满的小块。"""

        with history_transaction(self.path, "group", _UMO, write=True) as db:
            for text in ("甲", "乙", "丙"):
                _write(db, text)

    def test_read_missing_path_does_not_create_directories(self) -> None:
        with self.assertRaises(sqlite3.OperationalError):
            with history_transaction(self.path, "group", _UMO, write=False):
                self.fail("不存在的只读文件不应成功打开")
        self.assertFalse(self.path.parent.exists())

    def test_initial_schema_identity_counts_and_read_only_connection(self) -> None:
        self._seed()
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            row = db.execute("SELECT scope,umo,last_seq,retained FROM history").fetchone()
            self.assertEqual(tuple(row), ("group", _UMO, 3, 3))
            self.assertEqual(db.execute("SELECT text FROM messages WHERE seq=1").fetchone()[0], "甲")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM messages")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_rejects_misplaced_database_on_read_and_write(self) -> None:
        self._seed()
        for scope, umo in (("group", "other:GroupMessage:42"), ("private", _UMO)):
            for write in (True, False):
                with self.subTest(scope=scope, write=write), self.assertRaises(ValueError):
                    with history_transaction(self.path, scope, umo, write=write):
                        self.fail("归属校验必须先于可执行清理的事务正文")
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            self.assertEqual(db.execute("SELECT retained FROM history").fetchone()[0], 3)

    def test_never_initializes_over_unknown_or_foreign_schema(self) -> None:
        self.path.parent.mkdir(parents=True)
        # 外来数据库，即使没有指定 user_version 也不能当空库接管。
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("CREATE TABLE unrelated (value TEXT)")
            db.execute("INSERT INTO unrelated VALUES ('保留')")
        for version in (0, 999):
            with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                db.execute(f"PRAGMA user_version = {version}")
            with self.subTest(version=version), self.assertRaises(ValueError):
                with history_transaction(self.path, "group", _UMO, write=True):
                    self.fail("未知数据库不可接管")
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT value FROM unrelated").fetchone()[0], "保留")
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], version)

    def test_corrupt_file_is_neither_reset_nor_renamed(self) -> None:
        self.path.parent.mkdir(parents=True)
        original = b"broken sqlite file"
        self.path.write_bytes(original)
        for write in (False, True):
            with self.subTest(write=write), self.assertRaises(sqlite3.DatabaseError):
                with history_transaction(self.path, "group", _UMO, write=write):
                    self.fail("不能覆盖损坏文件")
            self.assertEqual(self.path.read_bytes(), original)

    def test_blocked_parent_and_directory_target_are_untouched(self) -> None:
        self.path.parent.parent.mkdir(parents=True)
        self.path.parent.write_text("保留", encoding="utf-8")
        with self.assertRaises(OSError):
            with history_transaction(self.path, "group", _UMO, write=True):
                self.fail("不能覆盖已有文件")
        self.assertEqual(self.path.parent.read_text(encoding="utf-8"), "保留")
        target = self.path.parent.parent
        with self.assertRaises(sqlite3.DatabaseError):
            with history_transaction(target, "group", _UMO, write=True):
                self.fail("不能覆盖目录")
        self.assertTrue(target.is_dir())

    def test_symlink_target_or_scope_directory_is_rejected(self) -> None:
        # Windows 并非总有创建符号链接的权限，替换路径判断，不操作真实链接。
        for redirected in (self.path, self.path.parent):
            with self.subTest(redirected=redirected):
                with patch.object(Path, "is_symlink", lambda path: path == redirected):
                    with self.assertRaises(ValueError):
                        with history_transaction(self.path, "group", _UMO, write=True):
                            self.fail("不能在重定向路径写入")
        self.assertFalse(self.path.exists())

    def test_failed_insert_rolls_back_deleted_messages_and_block_header(self) -> None:
        self._seed()
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            db.execute("""
                CREATE TRIGGER reject_message BEFORE INSERT ON messages
                BEGIN SELECT RAISE(ABORT, '模拟新消息写入失败'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            with history_transaction(self.path, "group", _UMO, write=True) as db:
                _write(db, "丁")
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            state = db.execute("SELECT last_seq, retained FROM history").fetchone()
            self.assertEqual(tuple(state), (3, 3))
            self.assertEqual(db.execute("SELECT actual FROM history_size").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM blocks").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT text FROM messages WHERE seq=1").fetchone()[0], "甲")

    def test_explicit_large_batch_is_bounded_across_multiple_delete_windows(self):
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            policy = MessageHistoryConfig(4000, 1)
            for i in range(2050):
                append_message(
                    db, history=policy, capacity=10, text=str(i), received_at=1.0,
                    sender_id="", platform_message_id="",
                )
            # SQLite 每执行一次触发器都会重新上报外层 SQL。直接观察真实连接的调用和绑定
            # 参数，确认三段实际分别删除 1024、1024、1 条，不能按 trace 文本出现次数推断。
            traced = Mock(wraps=db)
            receipt = append_message(
                traced, history=MessageHistoryConfig(2050, 2049), capacity=10, text="最后一条",
                sender_id="", platform_message_id="", received_at=1.0,
            )
            self.assertEqual(receipt.removed_count, 2049)
            delete_args = [
                call.args[1] for call in traced.execute.call_args_list
                if call.args[0].startswith("DELETE FROM messages")
            ]
            self.assertEqual(delete_args, [(1024,), (2048,), (2049,)])
            self.assertEqual(db.execute("SELECT actual FROM history_size").fetchone()[0], 2)
            self.assertEqual(
                [row[0] for row in db.execute("SELECT seq FROM messages ORDER BY seq")],
                [2050, 2051],
            )
            self.assertEqual(db.execute("SELECT count(*) FROM blocks").fetchone()[0], 2)

    def test_mismatched_delete_count_rolls_back_partial_trim(self) -> None:
        self._seed()
        # 模拟文件被外部改动，首条已丢但 retained 未变，不能继续误删第二条。
        with history_transaction(self.path, "group", _UMO, write=True) as db:
            db.execute("DELETE FROM messages WHERE seq=1")
        with self.assertRaises(ValueError):
            with history_transaction(self.path, "group", _UMO, write=True) as db:
                _write(db, "丁")
        with history_transaction(self.path, "group", _UMO, write=False) as db:
            self.assertEqual(db.execute("SELECT text FROM messages WHERE seq=2").fetchone()[0], "乙")
            self.assertEqual(db.execute("SELECT max(seq) FROM messages").fetchone()[0], 3)

    def test_retention_uses_only_counts_and_integer_keys_without_reading_text(self) -> None:
        self._seed()
        reads = []
        queries = []

        def authorize(action, table, column, database_name, trigger_name):
            # 在 SQLite 执行层阻止任何读取消息正文的尝试，包括 SELECT *。
            if action == sqlite3.SQLITE_READ and table == "messages":
                reads.append(column)
                if column not in ("seq", "block_start"):
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        with history_transaction(self.path, "group", _UMO, write=True) as db:
            db.set_authorizer(authorize)
            db.set_trace_callback(lambda sql: queries.append(" ".join(sql.upper().split())))
            verify_history_size(db)
            receipt = _write(db, "丁")
        self.assertEqual(receipt.removed_count, 2)
        self.assertIn("seq", reads)
        self.assertTrue(any("LAST_SEQ, RETAINED FROM HISTORY" in q for q in queries))
        self.assertTrue(any("DELETE FROM MESSAGES WHERE SEQ <= 2" in q for q in queries))
        self.assertFalse(any("COUNT(" in q for q in queries))


if __name__ == "__main__":
    unittest.main()
