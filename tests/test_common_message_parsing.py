from __future__ import annotations

import copy
import unittest
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from ..common.parsers import platform_api
from ..common.models.config import GroupChatConfig, MessageParsingConfig
from ..common.parsers.at_parser import AT_ALL_NOTICE, AT_DIRECTION_WITH_AI_NOTICE
from ..common.parsers.current_at_parser import parse_current_at_segment
from ..common.parsers.current_poke_parser import POKE_SPOOF_NOTICE_PREFIX
from ..common.parsers.event_message_reader import extract_event_message_content
from ..common.parsers.forward_parser import parse_forward_segment
from ..common.parsers.message_parser import parse_current_message_text, parse_message_text
from ..common.parsers.platform_api import API_CALL_HARD_LIMIT, fetch_message_node_by_id
from ..common.parsers.reply_at_parser import parse_reply_at_segment
from ..group_chat.pipeline.message_parsing_pipeline import run_message_parsing_pipeline


class _Bot:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.members = {
            111: {"card": "Alice", "role": "member"},
            222: {"card": "Bob", "role": "admin"},
            333: {"card": "QuotedSender", "role": "owner"},
            999: {"card": "AssistantName", "role": "admin"},
        }

    async def call_action(self, action: str, **params: Any) -> Any:
        self.calls.append({"action": action, **params})
        if action == "get_group_member_info":
            return {"data": self.members.get(params.get("user_id"), {})}
        return None


class _Event:
    def __init__(self, chain: list[Any], bot: _Bot) -> None:
        self.bot = bot
        self.message_obj = SimpleNamespace(
            message=chain,
            timestamp=int(datetime(2026, 7, 11, 10, 20, 30).timestamp()),
            group=SimpleNamespace(group_id="777", group_name="EnvironmentName"),
        )

    def get_sender_id(self) -> str:
        return "444"

    def get_sender_name(self) -> str:
        return "CurrentSender"

    def get_self_id(self) -> str:
        return "999"

    def get_self_name(self) -> str:
        return "AssistantName"

    def get_group_id(self) -> str:
        return "777"


class CommonMessageParsingTests(unittest.IsolatedAsyncioTestCase):
    def test_empty_wrapped_chain_falls_back_to_public_message_getter(self) -> None:
        event = SimpleNamespace(
            message_obj=SimpleNamespace(message=[]),
            get_messages=lambda: [{"type": "text", "data": {"text": "fallback"}}],
        )

        self.assertEqual(
            extract_event_message_content(event),
            [{"type": "text", "data": {"text": "fallback"}}],
        )

    async def test_public_parser_treats_unreadable_event_method_as_missing(self) -> None:
        class _UnreadableSelfMethodEvent:
            def __getattribute__(self, name: str) -> Any:
                if name == "get_self_id":
                    # 真实动态代理可能在读取属性时失败，而不是等到方法调用时才失败。
                    raise RuntimeError("self id method is unavailable")
                return object.__getattribute__(self, name)

        output = await parse_current_message_text(
            [{"type": "text", "data": {"text": "hello"}}],
            event=_UnreadableSelfMethodEvent(),
            include_sender=False,
            include_timestamp=False,
        )

        self.assertEqual(output, "hello")

    async def test_public_and_group_pipeline_share_low_limit_at_poke_order(self) -> None:
        chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-self-"}},
            {"type": "at", "data": {"qq": "999"}},
            {"type": "poke", "data": {"id": "222"}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        config = GroupChatConfig(
            message_parsing=MessageParsingConfig(
                include_sender=False,
                include_timestamp=False,
                include_at_group_role=True,
                include_poke_group_role=True,
            )
        )
        group_bot = _Bot()
        public_bot = _Bot()
        original_limit = platform_api.API_CALL_HARD_LIMIT
        platform_api.API_CALL_HARD_LIMIT = 1
        try:
            # 两个入口各自解析同一语义的事件；硬上限只有一次，最先运行的 At 必须稳定
            # 获得这次查询额度，后续 At/Poke 再按相同顺序进入名称和身份回退。
            group_output = await run_message_parsing_pipeline(
                _Event(copy.deepcopy(chain), group_bot),
                config=config,
                self_id="999",
            )
            public_output = await parse_current_message_text(
                copy.deepcopy(chain),
                event=_Event(copy.deepcopy(chain), public_bot),
                include_sender=False,
                include_timestamp=False,
                include_at_role=True,
                include_poke_group_role=True,
            )
        finally:
            # 模块常量只在本测试进程内临时缩小；无论断言或解析是否抛错都恢复全局值，
            # 避免污染同进程运行的 API 上限测试。
            platform_api.API_CALL_HARD_LIMIT = original_limit

        self.assertEqual(public_output, group_output)
        self.assertLess(
            group_output.index(AT_DIRECTION_WITH_AI_NOTICE),
            group_output.index(POKE_SPOOF_NOTICE_PREFIX),
        )
        self.assertIn("[At:111|Alice|普通群成员]", group_output)
        for bot in (group_bot, public_bot):
            member_calls = [
                call
                for call in bot.calls
                if call.get("action") == "get_group_member_info"
            ]
            self.assertEqual(len(member_calls), 1)
            self.assertEqual(member_calls[0].get("user_id"), 111)

    async def test_public_current_parser_reuses_full_at_and_reply_behavior(self) -> None:
        quoted_time = int(datetime(2026, 7, 10, 8, 9, 10).timestamp())
        chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-again-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-self-"}},
            {"type": "at", "data": {"qq": "999"}},
            {
                "type": "reply",
                "data": {
                    "sender_id": "333",
                    "time": quoted_time,
                    "group_id": "777",
                    "chain": [
                        {"type": "text", "data": {"text": "quoted-"}},
                        {"type": "at", "data": {"qq": "222"}},
                    ],
                },
            },
            {"type": "at_all", "data": {}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        original = copy.deepcopy(chain)
        bot = _Bot()

        output = await parse_current_message_text(
            chain,
            event=_Event(chain, bot),
            include_sender=False,
            include_timestamp=False,
            include_at_role=True,
            include_reply_role=True,
        )

        self.assertTrue(output.startswith(f"{AT_DIRECTION_WITH_AI_NOTICE} {AT_ALL_NOTICE}:"))
        self.assertEqual(output.count("[At:111|Alice|普通群成员]"), 2)
        self.assertIn("[At:999|AssistantName(你)|管理员]", output)
        self.assertIn("QuotedSender(ID:333)[群主]", output)
        self.assertIn("@Bob(ID:222)[管理员]", output)
        self.assertIn("[At:all|全体成员]", output)
        self.assertNotIn("群聊", output)
        self.assertLess(output.index("before-"), output.index("[At:111|"))
        self.assertLess(output.index("[At:999|"), output.index("[引用 >>>"))
        self.assertLess(output.index("[引用 >>>"), output.index("[At:all|"))
        self.assertEqual(chain, original)

        member_calls = [
            call for call in bot.calls if call.get("action") == "get_group_member_info"
        ]
        self.assertEqual(sum(call.get("user_id") == 111 for call in member_calls), 1)
        self.assertEqual(len(member_calls), 4)

    async def test_name_equal_to_id_falls_back_to_unknown_when_lookup_fails(self) -> None:
        async def failing_call_action(action: str, **params: Any) -> Any:
            raise RuntimeError("unavailable")

        output = await parse_current_at_segment(
            {"type": "at", "data": {"qq": "111", "name": "111"}},
            call_action=failing_call_action,
            environment_id="777",
        )

        self.assertEqual(output, "[At:111|未知用户]")

    async def test_at_all_aliases_are_consistent_across_scopes(self) -> None:
        segment = {"type": "at", "data": {"name": "全体成员"}}

        current = await parse_current_at_segment(segment, include_role=True)
        reply = await parse_reply_at_segment(segment, include_group_role=True)

        self.assertEqual(current, "[At:all|全体成员]")
        self.assertEqual(reply, "@全体成员")

    async def test_public_body_parser_preserves_media_and_at_slot_order(self) -> None:
        chain: list[Any] = [
            {"type": "text", "data": {"text": "A"}},
            {"type": "image", "data": {"url": "https://example.test/a.png"}},
            {"type": "text", "data": {"text": "B"}},
            {"type": "at", "data": {"qq": "111", "name": "Alice"}},
            {"type": "text", "data": {"text": "C"}},
            {
                "type": "file",
                "data": {"name": "report.txt", "url": "https://example.test/report.txt"},
            },
            {"type": "text", "data": {"text": "D"}},
        ]
        original = copy.deepcopy(chain)

        output = await parse_message_text(chain)

        self.assertLess(output.index("A"), output.index("[图片:"))
        self.assertLess(output.index("[图片:"), output.index("B"))
        self.assertLess(output.index("B"), output.index("[At:111|Alice]"))
        self.assertLess(output.index("[At:111|Alice]"), output.index("C"))
        self.assertLess(output.index("C"), output.index("[文件:"))
        self.assertLess(output.index("[文件:"), output.rindex("D"))
        self.assertEqual(chain, original)

    async def test_message_fetch_retry_respects_real_api_call_limit(self) -> None:
        calls = 0

        async def failing_call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return None

        context: dict[str, Any] = {"api_call_count": API_CALL_HARD_LIMIT - 1}
        result = await fetch_message_node_by_id(
            failing_call_action,
            "123",
            parse_context=context,
        )

        self.assertIsNone(result)
        self.assertEqual(calls, 1)
        self.assertEqual(context["api_call_count"], API_CALL_HARD_LIMIT)

    async def test_forward_fetch_retry_shares_the_same_real_call_limit(self) -> None:
        calls = 0

        async def failing_call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return None

        context: dict[str, Any] = {"api_call_count": API_CALL_HARD_LIMIT - 1}
        output = await parse_forward_segment(
            {"type": "forward", "data": {"id": "123"}},
            call_action=failing_call_action,
            parse_context=context,
        )

        self.assertIn("无法获取内容", output)
        self.assertEqual(calls, 1)
        self.assertEqual(context["api_call_count"], API_CALL_HARD_LIMIT)


if __name__ == "__main__":
    unittest.main()
