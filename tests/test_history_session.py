"""会话收集使用事件当前的公开 UMO，原样保留框架的会话隔离语义。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from ..common.utils.history_session import get_history_session, validate_history_session


class HistorySessionTests(unittest.TestCase):
    """事件入口跳过无效会话，存储层显式拒绝无效会话。"""

    def test_uses_event_origin_without_reconstructing_from_group_id(self) -> None:
        event = SimpleNamespace(
            get_group_id=lambda: "42",
            get_session_id=lambda: "42",
            unified_msg_origin="a:GroupMessage:42",
        )
        self.assertEqual(get_history_session(event, "group"), "a:GroupMessage:42")
        # 框架开启按成员隔离时，原始群号仍相同，但实际归属由当前 UMO 决定。
        event.unified_msg_origin = "a:GroupMessage:789_42"
        self.assertEqual(get_history_session(event, "group"), event.unified_msg_origin)

    def test_preserves_session_suffix_with_colons_and_whitespace(self) -> None:
        for scope, origin in (
            ("private", "平台:FriendMessage: acct:sub session "),
            ("group", "平台:GroupMessage:123%234:topic"),
        ):
            with self.subTest(origin=origin):
                event = SimpleNamespace(unified_msg_origin=origin)
                self.assertEqual(get_history_session(event, scope), origin)
                self.assertIsNone(validate_history_session(scope, origin))

    def test_missing_or_unreadable_origin_never_falls_back_to_bare_id(self) -> None:
        class BrokenOrigin:
            @property
            def unified_msg_origin(self):
                raise RuntimeError("unreadable")

            def get_group_id(self):
                return "42"

        for event in (BrokenOrigin(), SimpleNamespace(get_group_id=lambda: "42")):
            self.assertEqual(get_history_session(event, "group"), "")

    def test_rejects_empty_invalid_or_wrongly_scoped_origin(self) -> None:
        for scope, value in (
            ("group", None),
            ("group", 123),
            ("group", ""),
            ("group", "42"),
            ("group", "qq:GroupMessage"),
            ("group", ":GroupMessage:42"),
            ("group", "  :GroupMessage:42"),
            ("group", "qq:GroupMessage:"),
            ("private", "qq:FriendMessage:   "),
            ("group", "qq:FriendMessage:42"),
            ("private", "qq:GroupMessage:42"),
            ("group", "qq:OtherMessage:42"),
            ("other", "qq:GroupMessage:42"),
        ):
            with self.subTest(scope=scope, value=value):
                self.assertEqual(get_history_session(SimpleNamespace(unified_msg_origin=value), scope), "")
                with self.assertRaises(ValueError):
                    validate_history_session(scope, value)


if __name__ == "__main__":
    unittest.main()
