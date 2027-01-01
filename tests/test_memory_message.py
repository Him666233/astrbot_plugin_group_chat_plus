"""群聊转换不读 event，私聊共用模型只接收调用方显式提供的只读信息。"""

from dataclasses import FrozenInstanceError, replace
import unittest

from ..common.models.cache_message import HistoryReceipt
from ..common.models.memory_message import MemoryMessage, MemorySource
from ..common.models.message import ParsedMessageResult
from ..group_chat.history_handoff import CollectedMessage, HistoryIdentity
from ..group_chat.history_origin import GroupHistorySource
from ..group_chat.memory_message import group_memory_message


class MemoryMessageTests(unittest.TestCase):
    def setUp(self):
        origin = GroupHistorySource("qq:GroupMessage:42", "42", "alice", "bot")
        identity = HistoryIdentity(origin, "alice", "bot", "p1", None)
        self.receipt = HistoryReceipt("A", "2", 102, 0, False)
        self.parsed = ParsedMessageResult("  测试正文\n第二行  ", True)
        self.collection = CollectedMessage(identity, self.parsed, self.receipt)

    def _convert(self, **changes):
        return group_memory_message(
            replace(self.collection, **changes), received_at=12.5, arrival_sequence=4,
        )

    def test_handoff_preserves_text_identity_and_original_address(self):
        item = self._convert()
        self.assertIs(item.text, self.parsed.text)
        self.assertIs(item.history_receipt, self.receipt)
        self.assertEqual(item.source, MemorySource("group", "qq:GroupMessage:42", "bot", "42"))
        self.assertEqual((item.sender_id, item.platform_message_id), ("alice", "p1"))
        self.assertEqual((item.arrival_sequence, item.received_at), (4, 12.5))
        self.assertNotIn("测试正文", repr(item))
        with self.assertRaises(FrozenInstanceError):
            item.text = "改写"

    def test_missing_receipt_never_becomes_a_history_position(self):
        for status in ("not_collected", "failed", "unknown"):
            with self.subTest(status=status):
                item = self._convert(receipt=None, missing_status=status)
                self.assertEqual(item.history_status, status)
                self.assertIsNone(item.history_receipt)
                self.assertIs(item.text, self.parsed.text)
        self.assertEqual(self._convert(receipt=replace(self.receipt, duplicate=True)).history_status,
                         "duplicate")

    def test_unverified_source_and_unparsed_text_are_rejected(self):
        for field in ("bot_id", "sender_id"):
            with self.assertRaises(ValueError):
                self._convert(identity=replace(self.collection.identity, **{field: "changed"}))
        for bad in (ParsedMessageResult("正文", False), ParsedMessageResult(" ", True)):
            with self.assertRaises(ValueError):
                self._convert(parsed=bad)

    def test_private_and_group_cannot_share_scope_or_empty_account(self):
        private = MemorySource("private", "test:FriendMessage:alice:extra", "bot")
        item = MemoryMessage(private, 1, 123.0, "已组装的私聊正文")
        self.assertIs(item.source, private)
        for args in (("group", private.unified_msg_origin, "bot", "42"),
                     ("private", private.unified_msg_origin, "bot", "42"),
                     ("private", private.unified_msg_origin, " ", ""),
                     ("group", "qq:GroupMessage:42", "bot", ""),
                     ("group", "42", "bot", "42")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                MemorySource(*args)

    def test_inconsistent_status_and_invalid_clock_are_rejected(self):
        item = self._convert()
        for changes in ({"history_receipt": None}, {"history_status": "duplicate"},
                        {"history_status": "failed"}, {"history_status": "made-up"},
                        {"received_at": float("nan")}, {"received_at": float("inf")},
                        {"received_at": 10**400}, {"received_at": -1}, {"received_at": True}, {"arrival_sequence": 0},
                        {"arrival_sequence": True}, {"text": ["可变"]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(item, **changes)

    def test_strict_history_id_never_falls_back_to_one(self):
        for value in ("", "01", "0", " 1", "１", "-1", "201", "x", 1, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self._convert(receipt=replace(self.receipt, message_id=value))
        for changes in ({"sequence": 1}, {"sequence": 2**63}, {"sequence": True},
                        {"removed_count": -1}, {"removed_count": 102}, {"block_id": ""},
                        {"block_complete": 1}, {"duplicate": True, "removed_count": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self._convert(receipt=replace(self.receipt, **changes))
