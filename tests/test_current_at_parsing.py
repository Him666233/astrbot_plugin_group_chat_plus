from __future__ import annotations

import copy
import unittest
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from ..common.models.config import GroupChatConfig, MessageParsingConfig
from ..common.parsers.at_parser import (
    AT_ALL_NOTICE,
    AT_DIRECTION_OTHERS_NOTICE,
    AT_DIRECTION_WITH_AI_NOTICE,
)
from ..common.parsers.component_normalizer import normalize_segment
from ..common.utils.config_reader import load_plugin_config
from ..group_chat.pipeline.expand_at_messages import expand_current_at_messages
from ..group_chat.pipeline.message_parsing_pipeline import run_message_parsing_pipeline


class _Bot:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.members = {
            ("777", "111"): {"card": "Alice", "role": "member"},
            ("777", "222"): {"card": "Bob", "role": "admin"},
            ("777", "333"): {"card": "ReplySender", "role": "owner"},
            ("777", "444"): {"card": "CurrentSender", "role": "admin"},
            ("777", "999"): {"card": "Bot", "role": "admin"},
        }

    async def call_action(self, action: str, **params: Any) -> Any:
        self.calls.append({"action": action, **params})
        if action == "get_group_member_info":
            key = (str(params.get("group_id")), str(params.get("user_id")))
            return {"data": self.members.get(key, {})}
        return None


class _Event:
    def __init__(self, chain: list[Any], *, bot: _Bot | None = None) -> None:
        self.bot = bot or _Bot()
        self.message_obj = SimpleNamespace(
            message=chain,
            timestamp=int(datetime(2026, 7, 11, 10, 20, 30).timestamp()),
            group=SimpleNamespace(group_id="777", group_name="MainGroup"),
        )

    def get_sender_id(self) -> str:
        return "444"

    def get_sender_name(self) -> str:
        return "CurrentSender"

    def get_self_id(self) -> str:
        return "999"

    def get_self_name(self) -> str:
        return "Bot"

    def get_group_id(self) -> str:
        return "777"


def _config(**overrides: Any) -> GroupChatConfig:
    values = {
        "include_sender": False,
        "include_timestamp": False,
        "include_environment": False,
        "include_group_role": False,
        "include_at_group_role": False,
        "include_reply_group_role": False,
        "include_reply_group_name": False,
        "include_reply_group_id": False,
    }
    values.update(overrides)
    return GroupChatConfig(message_parsing=MessageParsingConfig(**values))


class CurrentAtParsingTests(unittest.IsolatedAsyncioTestCase):
    async def test_multiple_current_ats_are_replaced_in_place_with_distinct_targets(self) -> None:
        chain = [
            {"type": "text", "data": {"text": "start:user:colon-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-middle-"}},
            {"type": "at", "data": {"qq": "222", "name": "Bob"}},
            {"type": "text", "data": {"text": "-again-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-self-"}},
            {"type": "at", "data": {"qq": "999"}},
            {"type": "text", "data": {"text": "-all-"}},
            {"type": "at_all", "data": {}},
            {"type": "text", "data": {"text": "-end"}},
        ]
        original = copy.deepcopy(chain)
        bot = _Bot()

        output = await run_message_parsing_pipeline(
            _Event(chain, bot=bot),
            config=_config(include_at_group_role=True),
            self_id="999",
        )

        alice = "[At:111|Alice|普通群成员]"
        bob = "[At:222|Bob|管理员]"
        self_at = "[At:999|Bot(你)|管理员]"
        at_all = "[At:all|全体成员]"
        self.assertTrue(output.startswith(f"{AT_DIRECTION_WITH_AI_NOTICE} {AT_ALL_NOTICE}:"))
        self.assertEqual(output.count(alice), 2)
        self.assertLess(output.index("start:user:colon-"), output.index(alice))
        self.assertLess(output.index(alice), output.index(bob))
        self.assertLess(output.index(bob), output.rindex(alice))
        self.assertLess(output.rindex(alice), output.index(self_at))
        self.assertLess(output.index(self_at), output.index(at_all))
        self.assertIn("-end", output)
        self.assertEqual(chain, original)

        member_calls = [
            call
            for call in bot.calls
            if call.get("action") == "get_group_member_info"
        ]
        self.assertEqual(len(member_calls), 3)
        self.assertEqual(
            sum(call.get("user_id") == 111 for call in member_calls),
            1,
        )
        self.assertFalse(any(str(call.get("user_id")) == "all" for call in member_calls))

    async def test_role_switch_off_keeps_two_part_at_format(self) -> None:
        bot = _Bot()
        chain = [
            {"type": "at", "data": {"qq": "111", "name": "Alice"}},
            {"type": "text", "data": {"text": " and "}},
            {"type": "at", "data": {"qq": "999", "name": "Bot"}},
        ]

        output = await run_message_parsing_pipeline(
            _Event(chain, bot=bot),
            config=_config(include_at_group_role=False),
            self_id="999",
        )

        self.assertIn("[At:111|Alice]", output)
        self.assertIn("[At:999|Bot(你)]", output)
        self.assertNotIn("|管理员]", output)
        self.assertTrue(output.startswith(f"{AT_DIRECTION_WITH_AI_NOTICE}:"))
        self.assertEqual(bot.calls, [])

    async def test_current_sender_role_and_same_at_target_share_member_cache(self) -> None:
        bot = _Bot()
        chain = [{"type": "at", "data": {"qq": "444"}}]

        output = await run_message_parsing_pipeline(
            _Event(chain, bot=bot),
            config=_config(
                include_sender=True,
                include_group_role=True,
                include_at_group_role=True,
            ),
            self_id="999",
        )

        self.assertIn("CurrentSender(ID:444)[管理员]", output)
        self.assertIn("[At:444|CurrentSender|管理员]", output)
        member_calls = [
            call
            for call in bot.calls
            if call.get("action") == "get_group_member_info"
            and call.get("user_id") == 444
        ]
        self.assertEqual(len(member_calls), 1)

    async def test_reply_inner_at_uses_reply_parser_and_does_not_create_main_notice(self) -> None:
        reply_time = int(datetime(2026, 7, 10, 8, 9, 10).timestamp())
        chain = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "at", "data": {"qq": "999", "name": "Bot"}},
            {"type": "text", "data": {"text": "-quoted-"}},
            {
                "type": "reply",
                "data": {
                    "sender_id": "333",
                    "sender_nickname": "ReplySender",
                    "time": reply_time,
                    "group_id": "777",
                    "chain": [
                        {"type": "text", "data": {"text": "reply-before-"}},
                        {"type": "at", "data": {"qq": "222"}},
                        {"type": "text", "data": {"text": "-reply-after"}},
                    ],
                },
            },
            {"type": "text", "data": {"text": "-after"}},
        ]

        output = await run_message_parsing_pipeline(
            _Event(chain),
            config=_config(
                include_at_group_role=True,
                include_reply_group_role=True,
            ),
            self_id="999",
        )

        self.assertNotIn("【@指向说明】", output)
        self.assertIn("[At:999|Bot(你)|管理员]", output)
        self.assertIn("@Bob(ID:222)[管理员]", output)
        self.assertNotIn("[At:222|", output)
        self.assertLess(output.index("before-"), output.index("[At:999|"))
        self.assertLess(output.index("[At:999|"), output.index("[引用 >>>"))

    async def test_forward_inner_at_is_not_traversed_by_current_at_step(self) -> None:
        forward = {
            "type": "forward",
            "data": {
                "content": [
                    {
                        "type": "node",
                        "data": {
                            "content": [{"type": "at", "data": {"qq": "222"}}]
                        },
                    }
                ]
            },
        }
        chain: list[Any] = [
            {"type": "text", "data": {"text": "before"}},
            forward,
            {"type": "at", "data": {"qq": "111", "name": "Alice"}},
        ]
        event = _Event(chain)

        result = await expand_current_at_messages(
            chain,
            event=event,
            config=_config().message_parsing,
            self_id="999",
            parse_context={},
        )

        self.assertIs(result.chain[1], forward)
        self.assertEqual(normalize_segment(result.chain[1])[0], "forward")
        self.assertEqual(normalize_segment(result.chain[2])[0], "text")
        self.assertNotIn("222", normalize_segment(result.chain[2])[1].get("text", ""))

    async def test_notices_are_inserted_before_only_system_separator_colon(self) -> None:
        chain = [
            {"type": "text", "data": {"text": "user:body:kept-"}},
            {"type": "at", "data": {"qq": "111", "name": "Alice"}},
        ]

        output = await run_message_parsing_pipeline(
            _Event(chain),
            config=_config(include_sender=True, include_timestamp=True),
            self_id="999",
        )

        expected_prefix = (
            "[2026-07-11 周六 10:20:30] CurrentSender(ID:444) "
            f"{AT_DIRECTION_OTHERS_NOTICE}: user:body:kept-"
        )
        self.assertTrue(output.startswith(expected_prefix))
        self.assertIn("[At:111|Alice]", output)

    async def test_no_metadata_and_no_notice_does_not_add_separator(self) -> None:
        output = await run_message_parsing_pipeline(
            _Event([{"type": "text", "data": {"text": "user:body"}}]),
            config=_config(),
            self_id="999",
        )

        self.assertEqual(output, "user:body")

    async def test_missing_at_fields_and_api_failure_use_stable_fallback(self) -> None:
        async def failing_call_action(action: str, **params: Any) -> Any:
            raise RuntimeError("platform failed")

        bot = _Bot()
        bot.call_action = failing_call_action  # type: ignore[method-assign]
        chain = [{"type": "at", "data": {}}]

        output = await run_message_parsing_pipeline(
            _Event(chain, bot=bot),
            config=_config(include_at_group_role=True),
            self_id="999",
        )

        self.assertIn("[At:未知ID|未知用户]", output)
        self.assertNotIn("|未知身份]", output)

    def test_config_reader_loads_current_at_role_switch(self) -> None:
        config = load_plugin_config(
            {
                "group_chat": {
                    "message_parsing": {"include_at_group_role": True}
                }
            }
        )

        self.assertTrue(config.group_chat.message_parsing.include_at_group_role)


if __name__ == "__main__":
    unittest.main()
