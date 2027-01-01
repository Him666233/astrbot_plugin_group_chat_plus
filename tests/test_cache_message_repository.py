"""完整聊天记录仓储回归：单会话写入、精确淘汰、重启接续和按地址查询。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import MAX_HISTORY_MESSAGES, MessageHistoryConfig
from ..common.storage.cache_message_repository import CacheMessageRepository


_GROUP = ("group", "qq:GroupMessage:42")
_DEFAULT = MessageHistoryConfig(max_messages=50, trim_count=5)


class CacheMessageRepositoryTests(unittest.TestCase):
    """各测试只用临时根目录，每次写入都经过同步仓储和真实 SQLite 事务。"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "full_history"
        self.repository = CacheMessageRepository(root=self.root)

    def _append(
        self, text: str, *, session: tuple[str, str] = _GROUP, size: int = 3,
        history: MessageHistoryConfig = _DEFAULT, received_at: float = 25.0,
        platform_message_id: str = "",
    ) -> HistoryReceipt:
        """提供重复的时钟值，验证排序、分组与删除不依赖时间戳或文件名。"""

        return self.repository.append(
            *session, history=history, messages_per_group=size, text=text,
            sender_id="用户1", platform_message_id=platform_message_id,
            received_at=received_at,
        )

    def test_missing_session_reads_never_create_a_file(self) -> None:
        self.assertEqual(self.repository.count(*_GROUP), 0)
        self.assertEqual(self.repository.list_blocks(*_GROUP), ())
        self.assertIsNone(self.repository.find_block(*_GROUP, "missing"))
        self.assertIsNone(self.repository.find_message(*_GROUP, "missing", "1"))
        self.assertFalse(self.root.exists())

    def test_first_record_is_immediately_addressable_and_preserved_verbatim(self) -> None:
        text = "  [发送者: Alice(ID:1)]: 正文\n第二行 💬\n"
        receipt = self._append(text, received_at=1761876000.5, platform_message_id="消息1")
        self.assertFalse(receipt.block_complete)
        self.assertEqual((receipt.message_id, receipt.sequence, receipt.removed_count), ("1", 1, 0))
        self.assertEqual(self.repository.count(*_GROUP), 1)
        block = self.repository.find_block(*_GROUP, receipt.block_id)
        self.assertEqual((block.scope, block.conversation_id), _GROUP)
        self.assertEqual((block.start_sequence, block.capacity, block.message_count), (1, 3, 1))
        message = self.repository.find_message(*_GROUP, receipt.block_id, "1")
        self.assertEqual(block.messages, (message,))
        self.assertEqual(message.text, text)
        self.assertEqual((message.sender_id, message.platform_message_id), ("用户1", "消息1"))
        self.assertEqual((message.received_at, block.created_at), (1761876000.5, 1761876000.5))

    def test_restart_continues_unfinished_block_and_reuses_position_only_in_new_block(self) -> None:
        first = self._append("甲", size=2)
        self.repository = CacheMessageRepository(root=self.root)
        second = self._append("乙", size=2)
        third = self._append("丙", size=2)
        self.assertTrue(second.block_complete)
        self.assertEqual((second.block_id, second.message_id), (first.block_id, "2"))
        self.assertNotEqual(third.block_id, first.block_id)
        self.assertEqual(third.message_id, "1")
        self.assertEqual(self.repository.find_message(*_GROUP, first.block_id, "1").text, "甲")
        self.assertEqual(self.repository.find_message(*_GROUP, third.block_id, "1").text, "丙")

    def test_block_resize_keeps_old_partial_block_and_addresses(self) -> None:
        old = self._append("甲", size=4)
        new = self._append("乙", size=2)
        self.assertNotEqual(old.block_id, new.block_id)
        self.assertEqual(new.message_id, "1")
        self.assertEqual(self.repository.find_message(*_GROUP, old.block_id, "1").text, "甲")
        self.assertEqual([b.capacity for b in self.repository.list_blocks(*_GROUP)], [4, 2])

    def test_similar_umos_use_distinct_files_and_independent_retention(self) -> None:
        sessions = (
            _GROUP,
            ("group", "qq2:GroupMessage:42"),
            ("group", "qq:GroupMessage:101_42"),
            ("group", "qq:GroupMessage:102_42"),
            ("private", "qq:FriendMessage:42"),
        )
        receipts = [self._append(umo, session=(scope, umo)) for scope, umo in sessions]
        paths = {self.repository.path_for(*session) for session in sessions}
        self.assertEqual(len(paths), len(sessions))
        self.assertEqual(paths, set(self.root.rglob("*.sqlite3")))
        self._append("新内容", history=MessageHistoryConfig(1, 1))
        for session, receipt in zip(sessions[1:], receipts[1:]):
            with self.subTest(session=session):
                self.assertEqual(self.repository.count(*session), 1)
                message = self.repository.find_message(*session, receipt.block_id, "1")
                self.assertEqual((message.text, message.sequence), (session[1], 1))
                self.assertIsNone(self.repository.find_block(*_GROUP, receipt.block_id))

    def test_legacy_shared_json_is_not_assigned_to_an_arbitrary_umo_or_changed(self) -> None:
        old_path = self.root.parent / "message_cache.json"
        content = '{"blocks":[{"scope":"group","conversation_id":"42","messages":[{"text":"旧"}]}]}'
        old_path.write_text(content, encoding="utf-8")
        self.assertEqual(self.repository.count(*_GROUP), 0)
        self._append("新")
        self.assertEqual(self.repository.count(*_GROUP), 1)
        self.assertEqual(old_path.read_text(encoding="utf-8"), content)

    def test_unknown_non_string_or_noncanonical_ids_do_not_match(self) -> None:
        receipt = self._append("甲")
        for block in ("", "unknown", 0, receipt.block_id.encode()):
            with self.subTest(block=block):
                self.assertIsNone(self.repository.find_block(*_GROUP, block))
                self.assertIsNone(self.repository.find_message(*_GROUP, block, "1"))
        for position in (1, None, b"1", "", "0", "01", "１", "-1", " 1", "2", "9" * 5000):
            with self.subTest(position=position):
                self.assertIsNone(self.repository.find_message(*_GROUP, receipt.block_id, position))

    def test_partial_and_cross_block_trim_preserves_surviving_addresses(self) -> None:
        policy = MessageHistoryConfig(7, 4)
        # 时间逆序模拟系统时钟回拨，应该淘汰先写入的 1..4，第 5 条保留块内位置 2。
        old = [self._append(str(i), history=policy, received_at=10.0 - i) for i in range(1, 8)]
        self.assertEqual([r.removed_count for r in old], [0] * 7)
        newest = self._append("8", history=policy, received_at=1.0)
        self.assertEqual((newest.removed_count, newest.sequence), (4, 8))
        self.assertEqual(self.repository.count(*_GROUP), 4)
        self.assertIsNone(self.repository.find_block(*_GROUP, old[0].block_id))
        self.assertIsNone(self.repository.find_message(*_GROUP, old[3].block_id, "1"))
        kept = self.repository.find_block(*_GROUP, old[4].block_id)
        self.assertEqual((kept.start_sequence, kept.message_count), (4, 2))
        self.assertEqual([(m.message_id, m.text) for m in kept.messages], [("2", "5"), ("3", "6")])
        self.assertEqual((newest.block_id, newest.message_id), (old[-1].block_id, "2"))

    def test_trim_inside_open_block_does_not_renumber_when_limit_below_capacity(self) -> None:
        policy = MessageHistoryConfig(2, 1)
        first, second, third = [self._append(text, size=5, history=policy) for text in "甲乙丙"]
        self.assertEqual((first.block_id, second.block_id), (third.block_id, third.block_id))
        self.assertIsNone(self.repository.find_message(*_GROUP, first.block_id, "1"))
        self.assertEqual(self.repository.find_message(*_GROUP, first.block_id, "2").text, "乙")
        self.assertEqual(third.message_id, "3")

    def test_lower_limit_trims_one_batch_per_insert_until_below_threshold(self) -> None:
        for index in range(1, 10):
            self._append(str(index))
        # 从 9 条降到 5 条，每轮只删 2 条再写 1 条。低于触发点后下一次只写不删。
        policy = MessageHistoryConfig(5, 2)
        for index, expected in enumerate((8, 7, 6, 5, 4, 5), start=10):
            receipt = self._append(str(index), history=policy)
            self.assertEqual(receipt.sequence, index)
            self.assertEqual(receipt.removed_count, 2 if index < 15 else 0)
            self.assertEqual(self.repository.count(*_GROUP), expected)
        blocks = self.repository.list_blocks(*_GROUP)
        self.assertEqual([m.sequence for b in blocks for m in b.messages], [11, 12, 13, 14, 15])
        self.assertEqual((blocks[0].start_sequence, blocks[0].messages[0].message_id), (10, "2"))

    def test_trim_entire_file_keeps_new_message_and_does_not_reset_sequence(self) -> None:
        old = self._append("旧")
        new = self._append("新", history=MessageHistoryConfig(1, 1))
        self.assertEqual((new.sequence, new.removed_count, new.message_id), (2, 1, "1"))
        self.assertNotEqual(old.block_id, new.block_id)
        self.assertIsNone(self.repository.find_block(*_GROUP, old.block_id))
        self.assertEqual(self.repository.find_message(*_GROUP, new.block_id, "1").text, "新")

    def test_invalid_parameters_cannot_trigger_a_trim(self) -> None:
        first = self._append("原始内容", history=MessageHistoryConfig(MAX_HISTORY_MESSAGES, 1))
        for kwargs in (
            {"history": MessageHistoryConfig(0, 0)},
            {"history": MessageHistoryConfig(MAX_HISTORY_MESSAGES + 1, 1)},
            {"history": MessageHistoryConfig(1, 2)},
            {"history": MessageHistoryConfig(1, -1)},
            {"history": MessageHistoryConfig(True, True)},
            {"size": 0}, {"size": 201}, {"size": False},
            {"received_at": float("nan")}, {"received_at": float("inf")},
            {"session": ("group", "")}, {"session": ("group", "qq:FriendMessage:42")},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self._append("新", **kwargs)
        with self.assertRaises(ValueError):
            self._append(" ", history=MessageHistoryConfig(1, 1))
        self.assertEqual(self.repository.count(*_GROUP), 1)
        self.assertEqual(self.repository.find_message(*_GROUP, first.block_id, "1").text, "原始内容")

    def test_bounded_paging_uses_exclusive_original_start_even_after_partial_trim(self) -> None:
        policy = MessageHistoryConfig(8, 1)
        for i in range(1, 10):
            self._append(str(i), size=2, history=policy)
        newest = self.repository.list_blocks(*_GROUP, limit=2)
        previous = self.repository.list_blocks(*_GROUP, limit=2, before=newest[0].start_sequence)
        first = self.repository.list_blocks(*_GROUP, limit=2, before=previous[0].start_sequence)
        self.assertEqual([b.start_sequence for b in newest], [7, 9])
        self.assertEqual([b.start_sequence for b in previous], [3, 5])
        self.assertEqual([b.start_sequence for b in first], [1])
        self.assertEqual(first[0].messages[0].sequence, 2)
        self.assertEqual(self.repository.list_blocks(*_GROUP, before=first[0].start_sequence), ())

    def test_header_only_page_preserves_bounds_without_decoding_messages(self):
        from unittest.mock import patch
        from ..common.storage import cache_message_repository as module

        policy = MessageHistoryConfig(7, 4)
        receipts = [self._append(str(i), history=policy, size=3) for i in range(1, 9)]
        with patch.object(module, "read_block", side_effect=AssertionError("不应读取整块正文")):
            latest = self.repository.list_block_headers(*_GROUP, limit=1)
            older = self.repository.list_block_headers(*_GROUP, before=latest[0].start_sequence)
        self.assertEqual((latest[0].first_message_id, latest[0].last_message_id), ("1", "2"))
        self.assertEqual((older[0].first_message_id, older[0].last_message_id), ("2", "3"))
        self.assertEqual(older[0].block_id, receipts[4].block_id)
        self.assertEqual(self.repository.find_message(
            *_GROUP, older[0].block_id, older[0].first_message_id,
        ).text, "5")

    def test_page_limit_and_cursor_are_checked_before_query(self) -> None:
        for limit in (-1, 0, True, 1.5, 101):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.repository.list_blocks(*_GROUP, limit=limit)
        # 游标还须落在 SQLite 的有符号整数范围内，超界时要在查询前统一拒绝。
        for cursor in (-1, 0, True, 1.5, "1", 2**63, 10**100):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                self.repository.list_blocks(*_GROUP, before=cursor)

    def test_count_reads_only_metadata(self) -> None:
        self._append("甲")
        connect = sqlite3.connect

        def protected_connect(*args, **kwargs):
            db = connect(*args, **kwargs)

            def authorize(action, table, column, database_name, trigger_name):
                if action == sqlite3.SQLITE_READ and table in ("messages", "blocks"):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            db.set_authorizer(authorize)
            return db

        with patch.object(sqlite3, "connect", protected_connect):
            self.assertEqual(self.repository.count(*_GROUP), 1)

    def test_independent_writers_to_same_database_commit_without_losing_updates(self) -> None:
        # 不假设工作线程获得写锁的顺序，按真实回执核对唯一序号、保留内容及删除总数。
        def write_one(index):
            repository = CacheMessageRepository(root=self.root)
            receipt = repository.append(
                *_GROUP, history=MessageHistoryConfig(7, 3), messages_per_group=4,
                text=str(index), received_at=42.0,
            )
            return receipt.sequence, str(index), receipt.removed_count

        with ThreadPoolExecutor(max_workers=4) as pool:
            committed = sorted(pool.map(write_one, range(20)))
        self.assertEqual([seq for seq, _, _ in committed], list(range(1, 21)))
        self.assertEqual(sum(removed for _, _, removed in committed), 15)
        self.assertEqual(self.repository.count(*_GROUP), 5)
        blocks = self.repository.list_blocks(*_GROUP)
        self.assertEqual(
            [(m.sequence, m.text) for b in blocks for m in b.messages],
            [(seq, text) for seq, text, _ in committed[-5:]],
        )


if __name__ == "__main__":
    unittest.main()
