from __future__ import annotations

import copy
import unittest
from datetime import datetime
from typing import Any

from ..common.parsers.platform_api import API_CALL_HARD_LIMIT
from ..common.parsers.reply_parser import parse_reply_segment


class _Event:
    def __init__(self, group_id: str = "777") -> None:
        self._group_id = group_id

    def get_group_id(self) -> str:
        return self._group_id


class ReplyParsingTests(unittest.IsolatedAsyncioTestCase):
    def _timestamp(self) -> int:
        return int(datetime(2026, 7, 10, 12, 34, 56).timestamp())

    async def test_multiple_reply_ats_are_replaced_in_place_and_cached(self) -> None:
        calls: list[dict[str, Any]] = []
        members = {
            111: {"card": "Alice", "role": "member"},
            222: {"card": "Bob", "role": "owner"},
            333: {"card": "Sender", "role": "admin"},
            999: {"card": "Bot", "role": "admin"},
        }

        async def call_action(action: str, **params: Any) -> Any:
            calls.append({"action": action, **params})
            if action == "get_group_member_info":
                return {"data": members.get(params.get("user_id"), {})}
            return None

        reply = {
            "type": "reply",
            "data": {
                "id": "reply-message-1",
                "sender_id": "333",
                "sender_nickname": "Sender",
                "time": self._timestamp(),
                "group_id": "777",
                "chain": [
                    {"type": "text", "data": {"text": "开头"}},
                    {"type": "at", "data": {"qq": "111"}},
                    {"type": "text", "data": {"text": "中间"}},
                    {"type": "at", "data": {"qq": "999", "name": "Bot"}},
                    {"type": "text", "data": {"text": "继续"}},
                    {"type": "at", "data": {"qq": "all", "name": "全体成员"}},
                    {"type": "text", "data": {"text": "然后"}},
                    {"type": "at", "data": {"qq": "111"}},
                    {"type": "text", "data": {"text": "再到"}},
                    {"type": "at", "data": {"qq": "222", "name": "Bob"}},
                    {"type": "text", "data": {"text": "结尾"}},
                ],
            },
        }
        original = copy.deepcopy(reply)
        context: dict[str, Any] = {}

        output = await parse_reply_segment(
            reply,
            event=_Event(),
            self_id="999",
            self_name="Bot",
            call_action=call_action,
            parse_context=context,
            force_required_metadata=True,
            include_group_role=True,
        )

        alice = "@Alice(ID:111)[普通群成员]"
        bot = "@Bot(你)(ID:999)[管理员]"
        at_all = "@全体成员"
        bob = "@Bob(ID:222)[群主]"
        self.assertEqual(output.count(alice), 2)
        self.assertLess(output.index("开头"), output.index(alice))
        self.assertLess(output.index(alice), output.index("中间"))
        self.assertLess(output.index("中间"), output.index(bot))
        self.assertLess(output.index(bot), output.index(at_all))
        self.assertLess(output.index(at_all), output.rindex(alice))
        self.assertLess(output.rindex(alice), output.index(bob))
        self.assertEqual(reply, original)

        member_calls = [call for call in calls if call["action"] == "get_group_member_info"]
        self.assertEqual(len(member_calls), 4)
        self.assertEqual(
            sum(call.get("user_id") == 111 for call in member_calls),
            1,
        )
        self.assertFalse(any(call.get("user_id") == "all" for call in member_calls))
        self.assertEqual(context.get("api_call_count"), 4)

    async def test_missing_at_name_is_resolved_even_when_role_is_disabled(self) -> None:
        calls = 0

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return {"data": {"card": "ResolvedName", "role": "admin"}}

        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "sender_id": "333",
                    "sender_nickname": "Sender",
                    "time": self._timestamp(),
                    "group_id": "777",
                    "chain": [{"type": "at", "data": {"qq": "111"}}],
                },
            },
            event=_Event(),
            self_id="999",
            call_action=call_action,
            parse_context={},
            force_required_metadata=True,
            include_group_role=False,
        )

        self.assertIn("@ResolvedName(ID:111)", output)
        self.assertNotIn("[管理员]", output)
        self.assertEqual(calls, 1)

    async def test_member_api_failure_keeps_at_and_does_not_raise(self) -> None:
        async def call_action(action: str, **params: Any) -> Any:
            raise RuntimeError("platform unavailable")

        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "sender_id": "333",
                    "sender_nickname": "Sender",
                    "time": self._timestamp(),
                    "group_id": "777",
                    "chain": [{"type": "at", "data": {"qq": "111"}}],
                },
            },
            event=_Event(),
            call_action=call_action,
            parse_context={},
            force_required_metadata=True,
            include_group_role=True,
        )

        self.assertIn("@未知用户(ID:111)", output)
        self.assertNotIn("[管理员]", output)

    async def test_reply_message_id_is_not_used_as_sender_user_id(self) -> None:
        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "id": "message-id-not-user-id",
                    "time": self._timestamp(),
                    "chain": [{"type": "text", "data": {"text": "正文"}}],
                },
            },
            event=_Event(),
            parse_context={},
            force_required_metadata=True,
        )

        self.assertIn("未知用户(ID:未知ID)", output)
        self.assertNotIn("ID:message-id-not-user-id", output)

    async def test_missing_reply_sender_name_falls_back_to_member_info(self) -> None:
        async def call_action(action: str, **params: Any) -> Any:
            if action == "get_group_member_info":
                return {"data": {"card": "MemberSender", "role": "admin"}}
            return None

        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "id": "message-x",
                    "sender_id": "333",
                    "time": self._timestamp(),
                    "group_id": "777",
                    "chain": [{"type": "text", "data": {"text": "正文"}}],
                },
            },
            event=_Event(),
            call_action=call_action,
            parse_context={},
            force_required_metadata=True,
            include_group_role=False,
        )

        self.assertIn("MemberSender(ID:333)", output)
        self.assertNotIn("[管理员]", output)

    async def test_get_msg_enriches_missing_metadata_without_replacing_inline_body(self) -> None:
        calls: list[str] = []

        async def call_action(action: str, **params: Any) -> Any:
            calls.append(action)
            if action == "get_msg":
                return {
                    "data": {
                        "sender": {"user_id": "333", "nickname": "FetchedSender"},
                        "time": self._timestamp(),
                        "group_id": "777",
                        "message": [
                            {"type": "text", "data": {"text": "接口正文"}}
                        ],
                    }
                }
            return None

        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "id": "42",
                    "chain": [{"type": "text", "data": {"text": "内联正文"}}],
                },
            },
            event=_Event(),
            call_action=call_action,
            parse_context={},
            force_required_metadata=True,
        )

        self.assertIn("[2026-07-10 周五 12:34:56]", output)
        self.assertIn("FetchedSender(ID:333)", output)
        self.assertIn("内联正文", output)
        self.assertNotIn("接口正文", output)
        self.assertEqual(calls.count("get_msg"), 1)

    async def test_member_lookup_respects_shared_api_limit(self) -> None:
        calls = 0

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return {"data": {"card": "ShouldNotBeUsed", "role": "admin"}}

        context: dict[str, Any] = {"api_call_count": API_CALL_HARD_LIMIT}
        output = await parse_reply_segment(
            {
                "type": "reply",
                "data": {
                    "sender_id": "333",
                    "sender_nickname": "Sender",
                    "time": self._timestamp(),
                    "group_id": "777",
                    "chain": [{"type": "at", "data": {"qq": "111"}}],
                },
            },
            event=_Event(),
            call_action=call_action,
            parse_context=context,
            force_required_metadata=True,
            include_group_role=True,
        )

        self.assertEqual(calls, 0)
        self.assertIn("@未知用户(ID:111)", output)
        self.assertEqual(context["api_call_count"], API_CALL_HARD_LIMIT)

    async def test_reply_depth_limit_returns_placeholder(self) -> None:
        output = await parse_reply_segment(
            {"type": "reply", "data": {"chain": []}},
            max_depth=3,
            depth=4,
            force_required_metadata=True,
        )

        self.assertEqual(output, "[引用 >>> (嵌套层级过深，已省略详细内容)]\n")


if __name__ == "__main__":
    unittest.main()
