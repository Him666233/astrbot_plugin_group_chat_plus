"""对照独立保留的目录，破坏正文、位置和块顺序。所有检查均不需要历史连接。"""

from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import MessageHistoryConfig
from ..common.models.memory_block import MemoryBlockKey, MemoryMessageBlock
from ..common.models.memory_block_index import MemoryBlockIndex
from ..common.models.memory_message import MemoryMessage, MemorySource
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.memory_block_validation import BlockCheck, check_memory_block
from ..common.utils.memory_directory import check_memory_directory
from ..common.utils.memory_slot import memory_slot


def _sample(key, count):
    """先按写入顺序创建独立目录，后续只变更待核验的一侧。"""

    slots, messages = [], []
    for pos in range(1, count + 1):
        seq = key.start_sequence + pos - 1
        receipt = HistoryReceipt(key.block_id, str(pos), seq, 0, pos == key.capacity)
        msg = MemoryMessage(key.source, seq, 12.5, f"消息{seq}", "a", str(seq), "written", receipt)
        slots.append(memory_slot(key, msg))
        messages.append(msg)
    return MemoryBlockIndex(key, count, 1, tuple(slots)), MemoryMessageBlock(key, tuple(messages))


class MemoryBlockTests(unittest.TestCase):
    def setUp(self):
        self.source = MemorySource("group", "qq:GroupMessage:42", "bot", "42")
        self.key = MemoryBlockKey(self.source, "A", 101, 10)
        self.index, self.block = _sample(self.key, 6)
        self.rows = self.block.messages

    def _check(self, rows):
        return check_memory_block(self.source, self.index, MemoryMessageBlock(self.key, rows))

    def test_every_subset_reports_only_absent_received_positions(self):
        """已收六条的所有 64 种子集都不把 7–10 当作缺失。"""

        for mask in range(64):
            rows = tuple(row for i, row in enumerate(self.rows) if mask & (1 << i))
            missing = tuple(i + 1 for i in range(6) if not mask & (1 << i))
            status = "empty_block" if not rows else ("missing_slots" if missing else "ok")
            self.assertEqual(self._check(rows), BlockCheck(status, missing))

    def test_partial_and_full_trim_do_not_renumber(self):
        index = replace(self.index, first_retained=5, slots=self.index.slots[4:])
        fresh = replace(self.block, messages=self.rows[4:])
        self.assertEqual(check_memory_block(self.source, index, fresh), BlockCheck("ok"))
        self.assertEqual(check_memory_block(self.source, index, self.block).status, "unexpected_slot")
        self.assertEqual(check_memory_block(self.source, index, None).missing, (5, 6))
        trimmed = replace(index, first_retained=7, slots=())
        for block in (self.block, None):
            self.assertEqual(check_memory_block(self.source, trimmed, block), BlockCheck("trimmed"))

    def test_directory_absent_unknown_or_incomplete_is_not_success(self):
        for index in (None, replace(self.index, first_retained=None),
                      replace(self.index, slots=self.index.slots[1:])):
            self.assertEqual(check_memory_block(self.source, index, self.block), BlockCheck("unknown"))
        self.assertEqual(check_memory_directory(self.source, None, ()), (BlockCheck("unknown"),))
        self.assertEqual(check_memory_directory(self.source, (), ()), ())

    def test_empty_shell_and_missing_block_have_distinct_reasons(self):
        expected = (1, 2, 3, 4, 5, 6)
        self.assertEqual(self._check(()), BlockCheck("empty_block", expected))
        self.assertEqual(check_memory_block(self.source, self.index, None),
                         BlockCheck("missing_block", expected))

    def test_reordering_or_repeated_position_never_passes(self):
        for rows in (self.rows[::-1], self.rows[:1] + self.rows[:1] + self.rows[2:]):
            self.assertEqual(self._check(rows).status, "out_of_order")

    def test_swapped_text_sender_and_wrong_address_are_detected(self):
        first, second = self.rows[:2]
        for change in ({"text": second.text}, {"sender_id": "另一个人"},
                       {"platform_message_id": "changed"}, {"received_at": 13.0}):
            self.assertEqual(self._check((replace(first, **change),) + self.rows[1:]).status,
                             "content_mismatch")
        for change in ({"block_id": "B"}, {"sequence": 100}, {"block_complete": True}):
            bad = replace(first, history_receipt=replace(first.history_receipt, **change))
            self.assertEqual(self._check((bad,) + self.rows[1:]).status, "invalid_address")

    def test_duplicate_delivery_and_unaddressed_messages_cannot_fill_old_slots(self):
        first = self.rows[0]
        duplicate = replace(first, history_status="duplicate", text="重投展示变化",
                            history_receipt=replace(first.history_receipt, duplicate=True))
        unknown = replace(first, history_status="unknown", history_receipt=None)
        for bad in (duplicate, unknown):
            self.assertEqual(self._check((bad,) + self.rows[1:]).status, "invalid_address")

    def test_session_and_account_mismatch_rejects_even_identical_addresses(self):
        for other in (replace(self.source, bot_id="bot2"), replace(self.source, group_id="7"),
                      replace(self.source, unified_msg_origin="other:GroupMessage:42"),
                      MemorySource("private", "qq:FriendMessage:42", "bot")):
            self.assertEqual(check_memory_block(other, self.index, self.block).status, "wrong_source")
            self.assertEqual(self._check((replace(self.rows[0], source=other),)).status, "wrong_source")
            self.assertEqual(check_memory_directory(other, (self.index,), (self.block,)),
                             (BlockCheck("wrong_source"),))

    def test_invalid_directory_bounds_mutability_and_stale_capacity(self):
        for changes in ({"first_retained": 8}, {"received_through": 11},
                        {"slots": self.index.slots[::-1]}, {"slots": list(self.index.slots)},
                        {"slots": self.index.slots * 2}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.index, **changes)
        with self.assertRaises(FrozenInstanceError):
            self.index.slots[0].position = 4
        with self.assertRaises(ValueError):
            replace(self.block, messages=list(self.rows))
        changed = replace(self.block, key=replace(self.key, capacity=9))
        self.assertEqual(check_memory_block(self.source, self.index, changed).status, "wrong_block")

    def test_cross_block_gaps_are_not_filled_by_later_blocks(self):
        index_b, b = _sample(MemoryBlockKey(self.source, "B", 107, 4), 4)
        index_c, c = _sample(MemoryBlockKey(self.source, "C", 111, 4), 2)
        targets = (self.index, index_b, index_c)
        results = check_memory_directory(self.source, targets, (self.block, c))
        self.assertEqual(results, (BlockCheck("ok"), BlockCheck("missing_block", (1, 2, 3, 4)),
                                   BlockCheck("ok")))
        for blocks in ((b, self.block, c), (self.block, b, b)):
            self.assertEqual(check_memory_directory(self.source, targets, blocks),
                             (BlockCheck("wrong_block"),))
        for invalid in ((index_b, self.index), (self.index, self.index),
                        (self.index, replace(index_b, key=replace(index_b.key, start_sequence=106)))):
            self.assertEqual(check_memory_directory(self.source, invalid, ()),
                             (BlockCheck("invalid_directory"),))

    def test_newer_block_cannot_be_trimmed_before_older_retained_items(self):
        index_b, _ = _sample(MemoryBlockKey(self.source, "B", 107, 4), 4)
        for count in (1, 4):
            trimmed = replace(index_b, first_retained=count + 1, slots=index_b.slots[count:])
            self.assertEqual(check_memory_directory(self.source, (self.index, trimmed), ()),
                             (BlockCheck("invalid_directory"),))

    def test_wrong_directory_source_cannot_reuse_same_position_fingerprints(self):
        other = replace(self.source, bot_id="bot2")
        key = replace(self.key, source=other)
        block = MemoryMessageBlock(key, tuple(replace(msg, source=other) for msg in self.rows))
        result = check_memory_block(other, replace(self.index, key=key), block)
        self.assertEqual(result, BlockCheck("content_mismatch"))

    def test_real_receipts_are_usable_in_both_scopes_without_readback(self):
        """真实临时库先按 10 写六条，换容量前重投 A4，随后 B1 触发裁剪 A1–4。"""

        repo = CacheMessageRepository(root=Path(self.enterContext(tempfile.TemporaryDirectory())))
        policy = MessageHistoryConfig(max_messages=6, trim_count=4)
        for source in (self.source, MemorySource("private", "qq:FriendMessage:42", "bot")):
            args = (source.scope, source.unified_msg_origin)

            def append(n, capacity):
                return repo.append(
                    *args, history=policy, messages_per_group=capacity,
                    text="同文", received_at=123.0, platform_message_id=str(n),
                    bot_id=source.bot_id, sender_id="alice", source_id=source.group_id,
                )

            rows = []
            for n in range(1, 7):
                rows.append(MemoryMessage(source, n, 123.0, "同文", "alice", str(n),
                                          "written", append(n, 10)))
            key = MemoryBlockKey(source, rows[0].history_receipt.block_id, 1, 10)
            slots = tuple(memory_slot(key, msg) for msg in rows)
            duplicate = append(4, 4)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual((duplicate.sequence, duplicate.removed_count), (4, 0))
            next_receipt = append(7, 4)
            self.assertEqual((next_receipt.sequence, next_receipt.removed_count), (7, 4))
            self.assertNotEqual(next_receipt.block_id, key.block_id)
            header, new = repo.list_block_headers(*args)
            self.assertEqual((header.first_message_id, header.last_message_id), ("5", "6"))
            self.assertEqual((header.capacity, new.capacity), (10, 4))
            index = MemoryBlockIndex(key, 6, 5, slots[4:])
            with patch.object(repo, "_reader", side_effect=AssertionError("不应回读")):
                self.assertEqual(check_memory_block(source, index, MemoryMessageBlock(key, tuple(rows[4:]))),
                                 BlockCheck("ok"))
