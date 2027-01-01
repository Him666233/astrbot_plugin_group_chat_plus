"""历史证据回归。所有数据库和故障注入都局限在测试临时目录。"""

import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import MessageHistoryConfig
from ..common.storage import cache_message_repository, history_evidence
from ..common.storage.cache_message_ledger import _initialize, history_transaction
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.storage.history_delivery import HistoryDeliveryConflict
from ..common.storage.history_writer import append_message


_GROUP = ("group", "qq:GroupMessage:42")
_PRIVATE = ("private", "qq:FriendMessage:42")
_POLICY = MessageHistoryConfig(6, 4)


class HistoryEvidenceTests(unittest.TestCase):
    """分别核对写入、重复投递、只读复核和证据不足时的退出边界。"""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = CacheMessageRepository(root=root)
        self.path = self.repo.path_for(*_GROUP)

    def put(self, native, *, size=10, policy=_POLICY, bot="甲", session=_GROUP):
        return self.repo.append(
            *session, history=policy, messages_per_group=size, text="原始正文", received_at=1.0,
            sender_id="人", platform_message_id=str(native), bot_id=bot,
            source_id="42" if session == _GROUP else "",
        )

    def read(self, receipt, session=_GROUP):
        return self.repo.find_evidence(*session, receipt.block_id, receipt.message_id)

    def edit(self, *statements):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            for sql in statements:
                db.execute(sql)

    def test_legacy_receipt_contract_and_immutable_evidence(self):
        receipt = self.put(1)
        old = HistoryReceipt(receipt.block_id, "1", 1, 0, False, False)
        self.assertIsNone(old.evidence)
        self.assertEqual((old, hash(old), repr(old)), (receipt, hash(receipt), repr(receipt)))
        self.assertEqual(receipt.evidence, self.read(receipt))
        self.assertNotIn(_GROUP[1], repr(receipt.evidence))
        with self.assertRaises(FrozenInstanceError):
            receipt.evidence.capacity = 2
        for change in (
            {"retained": True}, {"last_sequence": 3}, {"first_retained": 0},
            {"message_id": "01"}, {"message_id": "2"}, {"capacity": 201},
            {"scope": "private"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(receipt.evidence, **change)

    def test_resize_duplicate_and_partial_trim_preserve_original_positions(self):
        for session in (_GROUP, _PRIVATE):
            with self.subTest(session=session):
                rows = [self.put(n, session=session) for n in range(1, 7)]
                duplicate = self.put(4, size=4, session=session)
                evidence = duplicate.evidence
                self.assertTrue(duplicate.duplicate)
                self.assertFalse(duplicate.block_complete)
                self.assertEqual((evidence.scope, evidence.conversation_id), session)
                self.assertEqual(evidence.source_id, "42" if session == _GROUP else "")
                self.assertEqual((evidence.sequence, evidence.capacity, evidence.version), (4, 10, (6, 6)))
                self.assertEqual((evidence.received_through, evidence.first_retained), (6, 1))
                self.assertEqual(self.read(rows[3], session), evidence)
                new = self.put(7, size=4, session=session)
                self.assertEqual((new.sequence, new.removed_count, new.message_id), (7, 4, "1"))
                self.assertEqual((new.evidence.capacity, new.evidence.start_sequence), (4, 7))
                self.assertEqual((new.evidence.first_sequence, new.evidence.version), (5, (7, 3)))
                self.assertIsNone(self.read(rows[3], session))
                old = self.read(rows[4], session)
                self.assertEqual((old.first_retained, old.received_through, old.capacity), (5, 6, 10))
                self.assertEqual(old.version, new.evidence.version)
                self.assertEqual(self.put(5, size=4, session=session).evidence, old)
                self.assertEqual(rows[4].evidence.version, (5, 5))

    def test_backlog_range_is_measured_instead_of_inferred_from_limit(self):
        rows = [self.put(n, policy=MessageHistoryConfig(1, 0)) for n in range(1, 9)]
        item = self.put(9, policy=MessageHistoryConfig(3, 1))
        self.assertEqual((item.evidence.first_sequence, item.evidence.version), (2, (9, 8)))
        self.assertIsNone(self.read(rows[0]))
        self.assertEqual(self.read(rows[1]).first_retained, 2)

    def test_mixed_accounts_never_borrow_a_neighbor_or_current_callers_identity(self):
        a = self.put(1)
        b = self.put(1, bot="乙")
        unknown = self.put("unknown", bot="丙")
        self.assertEqual(a.block_id, b.block_id)
        self.assertEqual(self.put(1, bot="甲").evidence.bot_id, "甲")
        self.assertEqual(self.read(b).bot_id, "乙")
        self.assertEqual((unknown.evidence.bot_id, self.read(unknown).bot_id), ("", ""))
        self.assertEqual(self.read(self.put(4, bot="")).bot_id, "")
        self.assertIsNone(self.read(a, _PRIVATE))

    def test_missing_invalid_or_trimmed_address_is_not_repaired(self):
        self.assertIsNone(self.repo.find_evidence(*_GROUP, "missing", "1"))
        self.assertFalse(self.path.parent.exists())
        receipt = self.put(1)
        for value in (None, True, 1, "", "0", "+1", "01", "１", "2", "201"):
            with self.subTest(value=value):
                self.assertIsNone(self.repo.find_evidence(*_GROUP, receipt.block_id, value))
        self.put(2, policy=MessageHistoryConfig(1, 1))
        self.assertIsNone(self.read(receipt))

    def test_old_database_without_counter_stays_unmodified_and_unknown(self):
        self.path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            _initialize(db, *_GROUP)
            item = append_message(
                db, history=_POLICY, capacity=10, text="旧记录",
                sender_id="人", platform_message_id="1", received_at=1.0,
            )
        before = self.path.read_bytes()
        self.assertIsNone(self.read(item))
        self.assertEqual(self.path.read_bytes(), before)
        # 仅现有写事务负责建立计数保护。只读复核不能自行创建来源或投递表。
        with history_transaction(self.path, *_GROUP, write=True):
            pass
        before = self.path.read_bytes()
        snapshot = self.read(item)
        self.assertEqual((snapshot.bot_id, snapshot.source_id), ("", ""))
        self.assertEqual(self.path.read_bytes(), before)
        self.put(2)
        self.assertEqual(self.read(item).bot_id, "")

    def test_middle_swap_is_detected_despite_valid_count_and_endpoints(self):
        rows = [self.put(n) for n in range(1, 5)]
        self.edit(
            "UPDATE messages SET position=5 WHERE seq=2",
            "UPDATE messages SET position=2 WHERE seq=3",
            "UPDATE messages SET position=3 WHERE seq=2",
        )
        with self.assertRaises(ValueError):
            self.read(rows[0])
        with self.assertRaises(ValueError):
            self.put(1)
        with self.assertRaises(ValueError):
            self.put(5)
        self.assertEqual(self.repo.count(*_GROUP), 4)

    def test_bad_neighbor_is_detected_from_both_sides(self):
        a, _, b = [self.put(n, size=2) for n in range(1, 4)]
        self.edit("UPDATE messages SET block_start=1, position=3 WHERE seq=3")
        for receipt in (a, b):
            with self.assertRaises(ValueError):
                self.read(receipt)

    def test_bad_counter_and_delivery_cannot_issue_evidence(self):
        a = self.put(1)
        self.edit("UPDATE history_deliveries SET sender='其他人'")
        with self.assertRaises(ValueError):
            self.read(a)
        self.edit("UPDATE history_deliveries SET sender='人'", "UPDATE history SET retained=0")
        with self.assertRaises(ValueError):
            self.read(a)
        self.edit("UPDATE history SET retained=1", "DROP TRIGGER history_size_delete")
        with self.assertRaises(ValueError):
            self.read(a)

    def test_redelivery_cannot_use_another_valid_row_for_the_same_bot(self):
        """错误行及对应索引都可能自洽，仍须核对本次请求的发送者及原生 ID。"""

        first = self.put("L")
        different_native = self.put("R")
        different_sender = self.repo.append(
            *_GROUP, history=_POLICY, messages_per_group=10, text="原始正文", received_at=1.0,
            sender_id="另一个人", platform_message_id="L", bot_id="甲", source_id="42",
        )
        for row in (different_native, different_sender):
            wrong = replace(row, duplicate=True, evidence=None)
            with self.subTest(seq=row.sequence), patch.object(
                cache_message_repository, "find_delivery", return_value=wrong,
            ), self.assertRaises(HistoryDeliveryConflict):
                self.put("L")
        self.assertEqual(self.repo.count(*_GROUP), 3)
        self.assertEqual(self.put("L").sequence, first.sequence)

    def test_wrong_target_even_with_matching_index_rolls_back_cleanup(self):
        original = self.put("before")
        # 故障发生在写入索引之后，目标行和索引同步发生变化。两者相符但不再对应本次请求。
        self.edit("""CREATE TRIGGER switch_native AFTER INSERT ON history_deliveries BEGIN
                     UPDATE messages SET platform_message_id='other' WHERE seq=NEW.seq;
                     UPDATE history_deliveries SET native='other' WHERE seq=NEW.seq;
                     END""")
        with self.assertRaises(HistoryDeliveryConflict):
            self.put("new", policy=MessageHistoryConfig(1, 1))
        self.assertEqual(self.read(original), original.evidence)
        self.assertTrue(self.put("before").duplicate)

    def test_new_native_must_match_exactly_but_redelivery_uses_normalized_id(self):
        original = self.put("  abc ")
        again = self.put("abc")
        self.assertTrue(again.duplicate)
        self.assertEqual(again.evidence, original.evidence)
        self.edit("""CREATE TRIGGER modify_native AFTER INSERT ON messages BEGIN
                     UPDATE messages SET platform_message_id=trim(NEW.platform_message_id)
                     WHERE seq=NEW.seq;
                     END""")
        with self.assertRaises(HistoryDeliveryConflict):
            self.put("  xyz ")
        self.assertEqual(self.read(original), original.evidence)

    def test_unindexed_insert_checks_both_raw_fields_before_commit(self):
        """没有投递表的库仍核验新行。空 ID 与占位 ID 不参与去重，原值必须分别保留。"""

        original = self.put("")
        for change in ("sender_id='其他人'", "platform_message_id='unknown'"):
            with self.subTest(change=change):
                self.edit(f"""CREATE TRIGGER modify_raw AFTER INSERT ON messages BEGIN
                              UPDATE messages SET {change} WHERE seq=NEW.seq;
                              END""")
                with self.assertRaises(HistoryDeliveryConflict):
                    self.put("", policy=MessageHistoryConfig(1, 1))
                self.assertEqual(self.read(original), original.evidence)
                self.edit("DROP TRIGGER modify_raw")
        self.assertFalse(self.put("").duplicate)

    def test_blank_bot_does_not_hide_missing_new_delivery_index(self):
        original = self.put("before", bot="")
        with patch.object(cache_message_repository, "remember_delivery"), self.assertRaises(
            HistoryDeliveryConflict,
        ):
            self.put("new", bot="", policy=MessageHistoryConfig(1, 1))
        self.assertEqual(self.read(original), original.evidence)

    def test_read_and_write_never_select_body_or_count_entire_table(self):
        # 先建新库。原始 v1 首次写入会按旧规则统计一次，本次复核不能新增扫描。
        self.put(1)
        queries = []

        def authorize(action, table, column, database, trigger):
            if action == sqlite3.SQLITE_READ and table == "messages" and column == "text":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        @contextmanager
        def audited(*args, **kwargs):
            with history_transaction(*args, **kwargs) as db:
                db.set_authorizer(authorize)
                db.set_trace_callback(queries.append)
                yield db

        with patch.object(cache_message_repository, "history_transaction", audited):
            item = self.put(2)
            self.assertEqual(self.read(item), item.evidence)
            self.assertEqual(self.put(2).evidence, item.evidence)
        statements = " ".join(queries).upper()
        self.assertNotIn("COUNT(", statements)
        self.assertIn("LIMIT 201", statements)

    def test_changed_capacity_while_writing_rolls_back_even_before_block_is_full(self):
        first = self.put(1)
        self.edit("""CREATE TRIGGER change_capacity AFTER INSERT ON messages
                     BEGIN UPDATE blocks SET capacity=12 WHERE start_seq=NEW.block_start; END""")
        with self.assertRaises(ValueError):
            self.put(2)
        self.assertEqual(self.read(first), first.evidence)

    def test_commit_failure_returns_no_receipt_and_restores_trimmed_prefix(self):
        first = self.put(1)
        # 延迟外键检查只在 commit 时失败，覆盖已经构造出证据但仍不能交付的情况。
        self.edit(
            "CREATE TABLE rejected(ref INTEGER REFERENCES messages(seq) DEFERRABLE INITIALLY DEFERRED)",
            """CREATE TRIGGER reject_late AFTER INSERT ON messages
               BEGIN INSERT INTO rejected VALUES (-1); END""",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.put(2, policy=MessageHistoryConfig(1, 1))
        self.assertEqual(self.read(first), first.evidence)

    def test_one_read_transaction_keeps_a_single_snapshot_when_writer_advances(self):
        first = self.put(1)
        self.edit("PRAGMA journal_mode=WAL")
        original = history_evidence.checked_history_range
        advanced = []

        def advance_after_read(db):
            result = original(db)
            if not advanced:
                advanced.append(True)
                self.put(2, policy=MessageHistoryConfig(1, 1))
            return result

        with patch.object(history_evidence, "checked_history_range", advance_after_read):
            self.assertEqual(self.read(first), first.evidence)
        self.assertTrue(advanced)
        self.assertIsNone(self.read(first))
