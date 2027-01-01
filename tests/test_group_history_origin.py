"""群聊会话归属检查只读本地字段，防止合法但错放的 UMO 触发其他群的写入或清理。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ..group_chat.history_origin import get_group_history_origin


def _event(session: str = "123") -> SimpleNamespace:
    """模拟 AstrBot 的会话 getter 和 UMO 一起被改写，其他独立来源保持原值。"""

    return SimpleNamespace(
        unified_msg_origin=f"qq1:GroupMessage:{session}",
        get_platform_name=lambda: "aiocqhttp",
        get_platform_id=lambda: "qq1",
        get_session_id=lambda: session,
        get_group_id=lambda: "123",
        get_sender_id=lambda: "42",
        get_self_id=lambda: "700",
        get_message_type=lambda: SimpleNamespace(value="GroupMessage"),
        is_private_chat=lambda: False,
        message_obj=SimpleNamespace(
            group_id="123", group=SimpleNamespace(group_id="123"),
            sender=SimpleNamespace(user_id="42"), self_id="700", session_id="123",
            raw_message={
                "message_type": "group", "group_id": 123, "self_id": 700,
                "user_id": 42, "sender": {"user_id": 42}, "message": "保密正文",
            },
        ),
    )


class GroupHistoryOriginTests(unittest.TestCase):
    """核对 UMO 只能用于定位已被其他事件字段支持的消息来源。"""

    def assert_rejected(self, event):
        """来源冲突一律告警，日志只写固定原因，不暴露标识和正文。"""

        logger = Mock()
        self.assertEqual(get_group_history_origin(event, logger), "")
        logger.warning.assert_called_once()
        arguments = str(logger.warning.call_args)
        for secret in ("保密正文", "123", "456", "qq1", "失败原因"):
            self.assertNotIn(secret, arguments)

    def test_regular_and_isolated_onebot_use_exact_umo(self):
        for session in ("123", "42_123"):
            event = _event(session)
            event.bot = Mock()
            logger = Mock()
            self.assertEqual(get_group_history_origin(event, logger), event.unified_msg_origin)
            logger.warning.assert_not_called()
            self.assertEqual(event.bot.mock_calls, [])

    def test_wrong_group_or_wrong_isolated_sender_is_rejected(self):
        for session in ("456", "42_456", "77_123", "42_123:other"):
            with self.subTest(session=session):
                self.assert_rejected(_event(session))

    def test_platform_and_session_conflicts_are_rejected_before_storage(self):
        event = _event()
        event.get_platform_id = lambda: "qq2"
        self.assert_rejected(event)
        event = _event()
        event.get_session_id = lambda: "456"
        self.assert_rejected(event)

    def test_wrapped_group_or_raw_account_conflict_is_rejected(self):
        for key, value in (
            ("group_id", 456), ("user_id", 76), ("self_id", 99),
            ("sender", {"user_id": 76}), ("message_type", "private"),
        ):
            with self.subTest(field=key):
                event = _event()
                event.message_obj.raw_message[key] = value
                self.assert_rejected(event)
        event = _event()
        event.message_obj.group.group_id = "456"
        self.assert_rejected(event)
        event = _event()
        event.message_obj.session_id = "456"
        self.assert_rejected(event)

    def test_onebot_dict_proxy_cannot_hide_a_different_group(self):
        """重写 get 的字典不能隐藏原始事件内仍存在的冲突群号。"""

        class Raw(dict):
            def get(self, key, default=None):
                return default

        event = _event()
        event.get_platform_name = lambda: "OneBot_V11"
        event.message_obj.raw_message = Raw(group_id=456)
        self.assert_rejected(event)

    def test_private_event_cannot_borrow_group_umo(self):
        event = _event()
        event.is_private_chat = lambda: True
        self.assert_rejected(event)
        event = _event()
        event.message_obj.type = SimpleNamespace(value="FriendMessage")
        self.assert_rejected(event)

    def test_onebot_fails_closed_without_group_or_isolated_sender(self):
        event = _event()
        event.message_obj = SimpleNamespace()
        event.get_group_id = lambda: ""
        self.assert_rejected(event)
        event = _event("42_123")
        event.message_obj = SimpleNamespace()
        event.get_sender_id = None
        self.assert_rejected(event)

    def test_member_join_checks_member_and_group_not_operator(self):
        event = _event("42_123")
        event.get_sender_id = None
        event.get_group_id = None
        event.message_obj = SimpleNamespace(raw_message=SimpleNamespace(
            post_type="notice", notice_type="group_increase", sub_type="invite",
            group_id=123, user_id=42, operator_id=85, self_id=700,
        ))
        self.assertEqual(get_group_history_origin(event), event.unified_msg_origin)
        event.message_obj.raw_message.group_id = 456
        self.assert_rejected(event)

    def test_other_platforms_keep_custom_sessions_and_ignore_onebot_raw_fields(self):
        for session in ("thread:board:456", "456", "77_123"):
            event = _event(session)
            event.get_platform_name = lambda: "other"
            event.message_obj.raw_message = {"group_id": 456, "self_id": 1}
            self.assertEqual(get_group_history_origin(event), event.unified_msg_origin)

    def test_old_events_with_only_group_and_numeric_origin_reject_conflicts(self):
        event = SimpleNamespace(unified_msg_origin="other:GroupMessage:123", get_group_id=lambda: "456")
        self.assert_rejected(event)
        event.get_group_id = lambda: "123"
        self.assertEqual(get_group_history_origin(event), event.unified_msg_origin)

    def test_unreadable_identity_and_failing_logger_do_not_leak_or_propagate(self):
        event = _event()
        event.get_group_id = Mock(side_effect=RuntimeError("失败原因"))
        self.assert_rejected(event)
        logger = Mock()
        logger.warning.side_effect = RuntimeError("日志故障")
        self.assertEqual(get_group_history_origin(event, logger), "")

    def test_missing_malformed_or_wrong_type_is_never_reconstructed(self):
        for origin in (None, "", "123", "qq1:FriendMessage:123", "qq1:GroupMessage:"):
            event = _event()
            event.unified_msg_origin = origin
            self.assertEqual(get_group_history_origin(event), "")
