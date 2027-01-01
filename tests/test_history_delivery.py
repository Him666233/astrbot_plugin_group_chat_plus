"""在同一事务中验证去重、会话来源绑定和零清理策略。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ..common.models.config import MessageHistoryConfig
from ..common.storage import cache_message_repository
from ..common.storage.cache_message_ledger import history_transaction
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.storage.history_delivery import HistoryDeliveryConflict
from ..common.storage.history_writer import append_message
from ..common.utils.config_reader import load_plugin_config

_GROUP = ("group", "qq:GroupMessage:101")


class HistoryDeliveryTests(unittest.TestCase):
    """只使用临时数据库。每次写入都重新打开连接。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = CacheMessageRepository(root=self.root)

    def put(self, label, *, policy=MessageHistoryConfig(2, 1), address=_GROUP,
            bot="bot", sender="u", source="101", native=None):
        return self.repo.append(
            *address, history=policy, messages_per_group=2, received_at=1.0,
            text=label, sender_id=sender, bot_id=bot, source_id=source,
            platform_message_id=label if native is None else native,
        )

    def labels(self, address=_GROUP):
        return [m.text for b in self.repo.list_blocks(*address) for m in b.messages]

    def seed_backlog(self, count):
        """在一笔临时事务里只追加历史，返回首条回执用于检查原地址。"""

        policy = MessageHistoryConfig(count, 0)
        path = self.repo.path_for(*_GROUP)
        first = None
        with history_transaction(path, *_GROUP, write=True) as db:
            for i in range(count):
                receipt = append_message(
                    db, history=policy, capacity=10, text=str(i), received_at=1.0,
                    sender_id="u", platform_message_id=str(i),
                )
                if i == 0:
                    first = receipt
        self.assertIsNotNone(first)
        return first

    def test_no_trim_ignores_limit_including_corrected_zero(self):
        for maximum in (0, -1, 2):
            config = load_plugin_config({"group_chat": {"history": {
                "max_messages": maximum, "trim_count": 0,
            }}})
            self.assertEqual(config.group_chat.history.max_messages, maximum if maximum > 0 else 500)
            self.assertEqual(config.group_chat.history.trim_count, 0)
        # 已超过上限时继续追加，重启后也不追删。
        policy = MessageHistoryConfig(1, 0)
        for i in range(7):
            self.assertEqual(self.put(str(i), policy=policy).removed_count, 0)
        self.repo = CacheMessageRepository(root=self.root)
        self.assertEqual(self.labels(), list("0123456"))
        self.assertEqual(self.put("7", policy=policy).sequence, 8)
        # 重投不触发清理。恢复后每次只删一条，新增抵消删除，总量仍为 8 条。
        policy = MessageHistoryConfig(3, 1)
        duplicate = self.put("1", policy=policy)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.removed_count, 0)
        self.assertEqual(self.put("8", policy=policy).removed_count, 1)
        self.assertEqual(self.put("9", policy=policy).removed_count, 1)
        self.assertEqual(self.labels(), list("23456789"))

    def test_over_limit_cleanup_respects_batch_after_restart(self):
        """已有两千条时把阈值调到五百，每次新增只删一批，幸存消息保留原地址。"""

        first = self.seed_backlog(2000)
        self.repo = CacheMessageRepository(root=self.root)
        self.assertEqual(self.put("2000", policy=MessageHistoryConfig(500, 1)).removed_count, 1)
        self.assertEqual(self.repo.count(*_GROUP), 2000)
        self.assertIsNone(self.repo.find_message(*_GROUP, first.block_id, "1"))
        self.assertEqual(self.repo.find_message(*_GROUP, first.block_id, "2").text, "1")
        self.assertEqual(self.put("2001", policy=MessageHistoryConfig(500, 20)).removed_count, 20)
        self.assertEqual(self.repo.count(*_GROUP), 1981)

    def test_invalid_policy_never_evicts_backlog(self):
        """超过默认阈值后再输入错误配置，避免只在尚无积压时验证不删除。"""

        first = self.seed_backlog(501)
        for i, (maximum, trim) in enumerate(((0, 501), (-1, 1), (500, -1)), start=501):
            policy = load_plugin_config({"group_chat": {"history": {
                "max_messages": maximum, "trim_count": trim,
            }}}).group_chat.history
            self.assertEqual(policy, MessageHistoryConfig(500, 0))
            self.assertEqual(self.put(str(i), policy=policy).removed_count, 0)
        self.assertEqual(self.repo.count(*_GROUP), 504)
        self.assertEqual(self.repo.find_message(*_GROUP, first.block_id, first.message_id).text, "0")

    def test_positive_limit_has_no_old_catalogue_ceiling(self):
        self.assertEqual(self.put("one", policy=MessageHistoryConfig(20_000_000, 1)).sequence, 1)

    def test_failed_delivery_index_rolls_back_cleanup_of_backlog(self):
        """未提交写入不消耗清理量，重试成功只清一批，原有投递索引随事务复原。"""

        for label in "abcdef":
            self.put(label, policy=MessageHistoryConfig(3, 0))
        policy = MessageHistoryConfig(3, 2)
        with patch.object(cache_message_repository, "remember_delivery",
                          side_effect=sqlite3.IntegrityError("模拟索引故障")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.put("g", policy=policy)
        self.assertEqual(self.labels(), list("abcdef"))
        self.assertTrue(self.put("b", policy=policy).duplicate)
        committed = self.put("g", policy=policy)
        self.assertEqual((committed.sequence, committed.removed_count), (7, 2))
        self.assertEqual(self.labels(), list("cdefg"))

    def test_duplicate_check_precedes_trim_even_after_reopening(self):
        self.put("a")
        original = self.put("b")
        self.repo = CacheMessageRepository(root=self.root)
        duplicate = self.put("different rendering", policy=MessageHistoryConfig(1, 1), native="b")
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.removed_count, 0)
        self.assertEqual((duplicate.sequence, duplicate.block_id, duplicate.message_id),
                         (original.sequence, original.block_id, original.message_id))
        self.assertEqual(self.labels(), ["a", "b"])
        self.assertEqual(self.put("c").sequence, 3)
        # 只对仍保留的投递去重，旧消息被清理后不留无限增长的影子记录。
        self.assertFalse(self.put("a").duplicate)
        self.assertEqual(self.labels(), ["c", "a"])

    def test_redelivery_without_block_header_does_not_evict_original(self):
        """仅保留一条时，误判为新消息会先删原记录并级联删索引，随后错误地写入新正文。"""

        policy = MessageHistoryConfig(1, 1)
        self.put("原文", native="a", policy=policy)
        with closing(sqlite3.connect(self.repo.path_for(*_GROUP), isolation_level=None)) as db:
            # 仅破坏临时库的块头。现有独立计数和序号仍正常，必须由投递查询发现缺失。
            db.execute("PRAGMA foreign_keys = OFF")
            db.execute("DELETE FROM blocks WHERE start_seq=1")
            with patch.object(cache_message_repository, "append_message", wraps=append_message) as append:
                with self.assertRaises(HistoryDeliveryConflict):
                    self.put("重投正文", native="a", policy=policy)
                append.assert_not_called()
            # 紧接着的新投递不会命中旧索引，也不能借清理覆盖这条损坏的记录。
            with self.assertRaises(HistoryDeliveryConflict):
                self.put("新消息", native="b", policy=policy)
            self.assertEqual(db.execute("SELECT seq, text FROM messages").fetchall(), [(1, "原文")])
            self.assertEqual(db.execute("SELECT native, seq FROM history_deliveries").fetchall(), [("a", 1)])
            self.assertEqual(db.execute("SELECT last_seq, retained FROM history").fetchall(), [(1, 1)])
            self.assertEqual(db.execute("SELECT start_seq FROM blocks").fetchall(), [])

    def test_later_orphan_in_large_trim_is_rejected_before_first_delete(self):
        """缺块头的行在第二段清理范围内，第一段也不能先删。"""

        self.seed_backlog(1040)
        with closing(sqlite3.connect(self.repo.path_for(*_GROUP), isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys = OFF")
            db.execute("DELETE FROM blocks WHERE start_seq=1031")
            db.execute("""CREATE TRIGGER forbid_delete BEFORE DELETE ON messages
                          BEGIN SELECT RAISE(ABORT, '删除前未完成核验'); END""")
            with self.assertRaises(HistoryDeliveryConflict):
                self.put("后续投递", policy=MessageHistoryConfig(1040, 1040))
            self.assertEqual(db.execute("SELECT last_seq, retained FROM history").fetchone(), (1040, 1040))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone(), (1040,))

    def test_redelivery_with_orphan_index_stops_before_append(self):
        """索引已存在但指定行丢失时，在清理之前停止，不能依靠写入后的唯一键冲突回滚。"""

        self.put("原文", native="a")
        with closing(sqlite3.connect(self.repo.path_for(*_GROUP), isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys = OFF")
            db.execute("UPDATE history_deliveries SET seq=99 WHERE native='a'")
            with patch.object(cache_message_repository, "append_message", wraps=append_message) as append:
                with self.assertRaises(HistoryDeliveryConflict):
                    self.put("重投正文", native="a", policy=MessageHistoryConfig(1, 1))
                append.assert_not_called()
            self.assertEqual(db.execute("SELECT native, seq FROM history_deliveries").fetchall(), [("a", 99)])
        self.assertEqual(self.labels(), ["原文"])

    def test_duplicate_has_separate_bot_sender_and_session_scope(self):
        self.put("a")
        self.assertFalse(self.put("b", native="a", bot="bot2").duplicate)
        self.assertFalse(self.put("c", native="a", sender="u2").duplicate)
        other = ("group", "qq2:GroupMessage:101")
        self.assertFalse(self.put("d", native="a", address=other).duplicate)
        self.assertEqual(self.labels(other), ["d"])
        self.assertEqual(self.labels(), ["b", "c"])

    def test_no_reliable_id_does_not_merge_repeated_text(self):
        for native in ("", "0", "  ", "unknown"):
            for _ in range(2):
                self.assertFalse(self.put("same text", native=native).duplicate)
        self.assertEqual(self.labels(), ["same text", "same text"])

    def test_parallel_redelivery_has_only_one_insert_and_trim(self):
        self.put("a")
        self.put("b")
        with ThreadPoolExecutor(max_workers=6) as pool:
            receipts = list(pool.map(self.put, ["c"] * 18))
        self.assertEqual(sum(item.removed_count for item in receipts), 1)
        self.assertEqual(sum(not item.duplicate for item in receipts), 1)
        self.assertEqual({item.sequence for item in receipts}, {3})
        self.assertEqual(self.labels(), ["b", "c"])

    def test_bound_source_required_before_duplicate_lookup_or_deletion(self):
        self.put("one")
        for group in ("", "102"):
            for native in ("one", "two"):
                with self.assertRaises(ValueError):
                    self.put(native, source=group, policy=MessageHistoryConfig(1, 1))
        self.assertEqual(self.labels(), ["one"])
