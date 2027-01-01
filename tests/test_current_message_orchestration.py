"""当前完整消息唯一公共编排器的入口一致性回归测试。"""

from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from . import PLUGIN_PACKAGE
from ..common.parsers import platform_api
from ..common.models.config import GroupChatConfig, MessageParsingConfig
from ..common.parsers.current_message_orchestrator import (
    build_current_message_parsing_options,
    parse_current_message,
)
from ..common.parsers.current_poke_chain_expander import CurrentPokeExpansionResult
from ..common.parsers.message_parser import parse_current_message_text
from ..common.parsers.text_segment import make_text_segment
from ..group_chat.pipeline.message_parsing_pipeline import run_message_parsing_pipeline
from ..group_chat.pipeline.reply_pipeline import run_reply_pipeline


class _Bot:
    """记录解析器请求的平台调用顺序，并用本地替身按被查询用户返回不同身份。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def call_action(self, action: str, **params: Any) -> Any:
        self.calls.append({"action": action, **params})
        user_id = str(params.get("user_id") or "")
        profiles = {
            "111": {"user_id": 111, "card": "AtTarget", "role": "admin"},
            "444": {"user_id": 444, "card": "CurrentSender", "role": "owner"},
        }
        return {"data": profiles.get(user_id, {})}


class _Event:
    """同时满足公共入口和群聊薄适配入口的最小事件。"""

    def __init__(self, chain: list[Any], bot: _Bot) -> None:
        self.bot = bot
        self.message_obj = SimpleNamespace(
            message=chain,
            raw_message={"message": chain},
            timestamp=1786538400,
            group=SimpleNamespace(group_id="777", group_name="MainGroup"),
        )

    def get_messages(self) -> list[Any]:
        return self.message_obj.message

    def get_sender_id(self) -> str:
        return "444"

    def get_sender_name(self) -> str:
        return "CurrentSender"

    def get_self_id(self) -> str:
        return "999"

    def get_self_name(self) -> str:
        return "Assistant"

    def get_group_id(self) -> str:
        return "777"

    def get_group_name(self) -> str:
        return "MainGroup"


class CurrentMessageOrchestrationTests(unittest.IsolatedAsyncioTestCase):
    """锁定公共、旧字符串与群聊三种入口共用同一阶段和预算顺序。"""

    async def test_low_budget_at_role_precedes_current_sender_role_everywhere(self) -> None:
        """只留一次 API 额度，三个公开或兼容入口都必须先给 At 身份补全使用。"""
        chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "text", "data": {"text": "-after"}},
        ]
        parsing = MessageParsingConfig(
            include_sender=True,
            include_timestamp=False,
            include_group_role=True,
            include_at_group_role=True,
        )
        group_config = GroupChatConfig(message_parsing=parsing)
        group_bot = _Bot()
        structured_bot = _Bot()
        legacy_bot = _Bot()
        group_event = _Event(copy.deepcopy(chain), group_bot)
        structured_event = _Event(copy.deepcopy(chain), structured_bot)
        legacy_event = _Event(copy.deepcopy(chain), legacy_bot)

        original_limit = platform_api.API_CALL_HARD_LIMIT
        platform_api.API_CALL_HARD_LIMIT = 1
        try:
            # 三个入口分别使用独立 event/context；唯一共同约束是同一公共编排顺序。
            # 额度只有一次，At 阶段必须先查询 111，随后前缀阶段查询发送者 444 时应因
            # 预算耗尽降级。若群聊仍提前构建前缀，它会错误地先查询 444 并导致输出分叉。
            group_text = await run_message_parsing_pipeline(
                group_event,
                config=group_config,
                self_id="999",
            )
            structured_result = await parse_current_message(
                copy.deepcopy(chain),
                event=structured_event,
                self_id="999",
                options=build_current_message_parsing_options(parsing),
            )
            legacy_text = await parse_current_message_text(
                copy.deepcopy(chain),
                event=legacy_event,
                self_id="999",
                include_sender=True,
                include_timestamp=False,
                include_group_role=True,
                include_at_role=True,
            )
        finally:
            platform_api.API_CALL_HARD_LIMIT = original_limit

        self.assertEqual(group_text, structured_result.text)
        self.assertEqual(group_text, legacy_text)
        self.assertIn("[At:111|AtTarget|管理员]", group_text)
        self.assertNotIn("[群主]", group_text)
        for bot in (group_bot, structured_bot, legacy_bot):
            self.assertEqual(len(bot.calls), 1)
            self.assertEqual(str(bot.calls[0].get("user_id")), "111")

    async def test_chain_level_failure_keeps_completed_slots_and_continues(self) -> None:
        """At 阶段先替换成功一槽再抛错时，后续阶段仍保留该文本并继续解析图片。"""
        chain: list[Any] = [
            {"type": "text", "data": {"text": "before-"}},
            {"type": "at", "data": {"qq": "111"}},
            {"type": "image", "data": {"url": "https://example.test/a.png"}},
        ]
        event = _Event(copy.deepcopy(chain), _Bot())

        async def partially_failing_at(working_chain: list[Any], **_kwargs: Any) -> Any:
            # 模拟链级异常发生前第一个目标槽位已经成功替换。公共边界必须保留该替换，
            # 后续通用阶段还要继续处理 image，而不是回滚或丢弃整条工作链。
            working_chain[1] = make_text_segment("[At:111|Partial]")
            raise RuntimeError("adapter failed after one slot")

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.expand_current_at_chain",
            side_effect=partially_failing_at,
        ):
            result = await parse_current_message(
                copy.deepcopy(chain),
                event=event,
                self_id="999",
                options=build_current_message_parsing_options(
                    MessageParsingConfig(
                        include_sender=False,
                        include_timestamp=False,
                    )
                ),
            )

        self.assertIn("before-", result.text)
        self.assertIn("[At:111|Partial]", result.text)
        self.assertIn("图片", result.text)
        self.assertEqual(len(result.parsed_chain), 3)

    async def test_working_chain_exception_uses_explicit_unknown_placeholder(self) -> None:
        """非空输入无法建立工作链时，输出一个明确未知段，避免静默变成空消息。"""
        event = _Event([], _Bot())
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.build_working_chain",
            side_effect=RuntimeError("normalizer unavailable"),
        ):
            result = await parse_current_message(
                object(),
                event=event,
                options=build_current_message_parsing_options(
                    MessageParsingConfig(
                        include_sender=False,
                        include_timestamp=False,
                    )
                ),
            )

        # 非空输入确实在归一化阶段异常时不能变成空正文；明确占位让下游知道该槽存在。
        self.assertEqual(result.text, "[未知消息段]")
        self.assertEqual(result.body_text, "[未知消息段]")
        self.assertEqual(len(result.parsed_chain), 1)

    async def test_render_fallback_keeps_each_slot_and_marks_unreadable_one(self) -> None:
        """整链渲染失败后按槽降级；单槽 renderer 也失败但原文本可读时，独立读取保留原文。"""
        event = _Event([], _Bot())
        call_count = 0

        def partially_failing_renderer(_chain: list[Any]) -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # 第一次是整链渲染，模拟某个动态槽位导致 renderer 越界失败。
                raise RuntimeError("whole chain render failed")
            if call_count == 2:
                return "first"
            raise RuntimeError("second slot unreadable")

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.render_chain_text",
            side_effect=partially_failing_renderer,
        ):
            result = await parse_current_message(
                [
                    {"type": "text", "data": {"text": "first"}},
                    {"type": "text", "data": {"text": "second"}},
                ],
                event=event,
                options=build_current_message_parsing_options(
                    MessageParsingConfig(
                        include_sender=False,
                        include_timestamp=False,
                    )
                ),
            )

        # 第二槽仅渲染函数不可用，文本本身仍可读；最后备用不能把可恢复正文降成未知段。
        self.assertEqual(result.text, "firstsecond")

    async def test_notice_assembly_failure_keeps_prefix_body_and_ready_result(self) -> None:
        """可选系统说明拼接失败时，已有前缀与正文仍构成可交付的解析结果。"""
        event = _Event(
            [{"type": "text", "data": {"text": "body"}}],
            _Bot(),
        )
        config = GroupChatConfig(
            message_parsing=MessageParsingConfig(
                include_sender=True,
                include_timestamp=False,
            )
        )
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.append_current_message_notices",
            side_effect=RuntimeError("notice formatter unavailable"),
        ):
            pipeline_result = await run_reply_pipeline(
                event,
                config=config,
                sender_id="444",
                self_id="999",
            )

        # notice 属于可选系统说明边界；异常时基础发送者前缀和正文仍是完整解析结果，
        # 外层出口不能把它误报为 message_parsing_failed。
        self.assertTrue(pipeline_result.parsing_completed)
        self.assertTrue(pipeline_result.ready_for_reply)
        self.assertIsNone(pipeline_result.stop_reason)
        self.assertIn("CurrentSender(ID:444):", pipeline_result.parsed_text)
        self.assertIn("body", pipeline_result.parsed_text)

    async def test_remaining_runtime_construction_failure_preserves_plain_slots(self) -> None:
        """通用解析运行时尚未建立就抛错时，备用渲染仍保留无需外部查询的纯文本。"""
        event = _Event([], _Bot())
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.build_parser_runtime",
            side_effect=RuntimeError("runtime proxy failed"),
        ):
            result = await parse_current_message(
                [{"type": "text", "data": {"text": "plain survives"}}],
                event=event,
                options=build_current_message_parsing_options(
                    MessageParsingConfig(
                        include_sender=False,
                        include_timestamp=False,
                    )
                ),
            )

        self.assertEqual(result.text, "plain survives")

    async def test_role_switch_blocks_event_role_but_keeps_explicit_role(self) -> None:
        """角色开关约束自动读取字段，同时保留旧公共调用方显式指定角色的契约。"""
        hidden_event = _Event(
            [{"type": "text", "data": {"text": "body"}}],
            _Bot(),
        )
        hidden_event.role = "admin"
        hidden = await parse_current_message(
            hidden_event.get_messages(),
            event=hidden_event,
            options=build_current_message_parsing_options(
                MessageParsingConfig(
                    include_sender=True,
                    include_timestamp=False,
                    include_group_role=False,
                )
            ),
        )

        explicit_event = _Event(
            [{"type": "text", "data": {"text": "body"}}],
            _Bot(),
        )
        explicit_event.role = "admin"
        explicit = await parse_current_message_text(
            explicit_event.get_messages(),
            event=explicit_event,
            include_sender=True,
            include_timestamp=False,
            include_group_role=False,
            group_role="owner",
        )

        # 关闭开关时 event.role 只是平台附带字段，不能绕过配置进入前缀；显式 group_role
        # 则是旧公共调用方已经作出的选择，新增开关不能破坏这条兼容契约。
        self.assertNotIn("管理员", hidden.text)
        self.assertIn("[群主]", explicit)

    async def test_group_adapter_does_not_read_missing_raw_twice(self) -> None:
        """群聊入口已经读取到 raw=None 时应明确传递该状态，Forward 不得再次读取动态属性。"""
        class _CountingMessageObject:
            def __init__(self, message: list[Any]) -> None:
                self.message = message
                self.timestamp = 1786538400
                self.group = SimpleNamespace(
                    group_id="777",
                    group_name="MainGroup",
                )
                self.raw_reads = 0

            @property
            def raw_message(self) -> None:
                self.raw_reads += 1
                return None

        event = _Event(
            [{"type": "text", "data": {"text": "body"}}],
            _Bot(),
        )
        counting = _CountingMessageObject(event.get_messages())
        event.message_obj = counting

        async def no_poke_raw_read(chain: list[Any], **_kwargs: Any) -> Any:
            # 本测试只锁定 group adapter -> Forward 的 raw 交接。Poke 有自己独立的受信
            # notice 读取契约，在这里隔离，避免把两个不同消费者的读取次数混为一谈。
            return CurrentPokeExpansionResult(chain=chain)

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.expand_current_poke_chain",
            side_effect=no_poke_raw_read,
        ):
            text = await run_message_parsing_pipeline(
                event,
                config=GroupChatConfig(
                    message_parsing=MessageParsingConfig(
                        include_sender=False,
                        include_timestamp=False,
                    )
                ),
            )

        # 群聊薄适配已经把“一次读取后的 None”明确传给公共层；None 不能再被解释为未提供，
        # 否则 Forward 阶段会二次访问动态 raw_message property。
        self.assertEqual(text, "body")
        self.assertEqual(counting.raw_reads, 1)


if __name__ == "__main__":
    unittest.main()
