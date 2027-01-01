from __future__ import annotations

import copy
import unittest
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from . import PLUGIN_PACKAGE
from ..common.models.config import (
    ForwardMessageParsingConfig,
    GroupChatConfig,
    MessageParsingConfig,
)
from ..common.parsers.chain_renderer import render_chain_text
from ..common.parsers.current_forward_chain_expander import (
    build_fallback_current_forward_expansion,
    expand_current_forward_chain,
)
from ..common.parsers.message_parser import parse_current_message_text, parse_message_text
from ..group_chat.pipeline.expand_forward_messages import expand_current_forward_messages
from ..group_chat.pipeline.message_parsing_pipeline import run_message_parsing_pipeline


class _Bot:
    """只记录公开 API 调用；内联节点测试不应触发任何拉取。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def call_action(self, action: str, **params: Any) -> Any:
        self.calls.append({"action": action, **params})
        return None


class _Event:
    def __init__(
        self,
        chain: list[Any],
        *,
        raw_message: Any = None,
        bot: _Bot | None = None,
        message_str: str = "unchanged-message-string",
    ) -> None:
        self.bot = bot or _Bot()
        self.message_str = message_str
        self.message_obj = SimpleNamespace(
            message=chain,
            raw_message=raw_message,
            timestamp=int(datetime(2026, 8, 17, 12, 34, 56).timestamp()),
            sender=SimpleNamespace(user_id="444", nickname="CurrentSender", card=""),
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

    def get_message_str(self) -> str:
        return self.message_str


class _AttributeRaisingLogger:
    """模拟在读取 info/warning 属性时就抛错的动态日志代理。"""

    def __getattribute__(self, name: str) -> Any:
        if name in {"info", "warning"}:
            raise RuntimeError("logger attribute unavailable")
        return object.__getattribute__(self, name)


class _WriteRaisingLogger:
    """模拟方法可读、但 handler 在真正写入时失败的日志对象。"""

    def info(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("logger write failed")

    def warning(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("logger write failed")


class _EightItemReadableList(list[Any]):
    """第九次取项即失败，锁定候选评分只消费前八个节点/组件。"""

    def __iter__(self):  # type: ignore[override]
        for index, item in enumerate(list.__iter__(self)):
            if index >= 8:
                raise RuntimeError("candidate scoring read beyond eight items")
            yield item


def _text(value: str) -> dict[str, Any]:
    return {"type": "text", "data": {"text": value}}


def _forward_with_text(
    value: str,
    *,
    sender_name: str = "NodeSender",
    sender_id: str = "111",
) -> dict[str, Any]:
    return {
        "type": "forward",
        "data": {
            "nodes": [
                {
                    "type": "node",
                    "data": {
                        "nickname": sender_name,
                        "user_id": sender_id,
                        "time": int(datetime(2026, 8, 16, 1, 2, 3).timestamp()),
                        "content": [_text(value)],
                    },
                }
            ]
        },
    }


def _quiet_forward_config(**overrides: Any) -> ForwardMessageParsingConfig:
    values = {
        "include_node_sender": False,
        "include_node_timestamp": False,
        "include_node_environment_name": False,
        "include_node_environment_id": False,
        "include_node_group_role": False,
    }
    values.update(overrides)
    return ForwardMessageParsingConfig(**values)


def _group_config(
    forward_config: ForwardMessageParsingConfig | None = None,
) -> GroupChatConfig:
    return GroupChatConfig(
        message_parsing=MessageParsingConfig(
            include_sender=False,
            include_timestamp=False,
            include_environment=False,
            include_group_role=False,
            forward_message=forward_config or _quiet_forward_config(),
        )
    )


class ForwardPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_logger_proxy_failures_never_discard_full_chain_result(self) -> None:
        """日志属性读取或写入失败都不能影响 Reply/At/Poke/Forward 已解析产物。"""

        chain = [
            _text("LOGGER-BEGIN|"),
            {
                "type": "reply",
                "data": {
                    "sender_nickname": "QuotedLoggerUser",
                    "sender_id": "301",
                    "time": int(datetime(2026, 8, 15, 1, 2, 3).timestamp()),
                    "chain": [_text("LOGGER-REPLY")],
                },
            },
            {"type": "at", "data": {"qq": "999", "name": "Bot"}},
            {"type": "poke", "data": {"target_id": "302"}},
            _forward_with_text("LOGGER-FORWARD"),
            _text("|LOGGER-END"),
        ]

        for logger in (_AttributeRaisingLogger(), _WriteRaisingLogger()):
            with self.subTest(logger=type(logger).__name__):
                event = _Event(copy.deepcopy(chain))
                output = await run_message_parsing_pipeline(
                    event,
                    config=_group_config(),
                    self_id="999",
                    logger=logger,
                )
                self.assertIn("LOGGER-BEGIN|", output)
                self.assertIn("LOGGER-REPLY", output)
                self.assertIn("[At:999|Bot(你)]", output)
                self.assertIn("[ComponentType.Poke]", output)
                self.assertIn("LOGGER-FORWARD", output)
                self.assertIn("|LOGGER-END", output)

    async def test_multiple_top_level_forward_slots_use_matching_raw_candidates_in_place(
        self,
    ) -> None:
        source_chain = [
            _text("before"),
            {"type": "forward", "data": {"id": "wrapped-1"}},
            _text("middle"),
            {"type": "forward_msg", "data": {"id": "wrapped-2"}},
            _text("after"),
        ]
        raw_first = _forward_with_text("RAW-FIRST")
        raw_second = {
            "type": "nodes",
            "data": {"content": _forward_with_text("RAW-SECOND")["data"]["nodes"]},
        }
        raw_chain = [_text("raw-before"), raw_first, _text("raw-gap"), raw_second]
        source_original = copy.deepcopy(source_chain)
        raw_original = copy.deepcopy(raw_chain)
        working_chain = list(source_chain)

        async def _fake_parse(segment: Any, **_: Any) -> str:
            if segment is raw_first:
                return "PARSED-FIRST"
            if segment is raw_second:
                return "PARSED-SECOND"
            return "WRONG-SOURCE"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(side_effect=_fake_parse),
        ) as parser_mock:
            result = await expand_current_forward_chain(
                working_chain,
                source_content=source_chain,
                raw_event_content=raw_chain,
                forward_config=_quiet_forward_config(),
            )

        rendered = render_chain_text(result.chain)
        self.assertEqual(result.parsed_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(parser_mock.await_count, 2)
        self.assertLess(rendered.index("before"), rendered.index("PARSED-FIRST"))
        self.assertLess(rendered.index("PARSED-FIRST"), rendered.index("middle"))
        self.assertLess(rendered.index("middle"), rendered.index("PARSED-SECOND"))
        self.assertLess(rendered.index("PARSED-SECOND"), rendered.index("after"))
        self.assertEqual(source_chain, source_original)
        self.assertEqual(raw_chain, raw_original)

    async def test_forward_id_prevents_preceding_raw_without_id_from_being_paired(self) -> None:
        """raw 前面多出无 ID Forward 时，必须按目标 ID 找到后面的同一资源。"""

        wrapped_target = {"type": "forward", "data": {"id": "valid-second"}}
        raw_wrong = _forward_with_text("WRONG-PRECEDING-RAW")
        raw_target = {
            "type": "forward",
            "data": {
                "id": "valid-second",
                "nodes": _forward_with_text("EXPECTED-ID-MATCH")["data"]["nodes"],
            },
        }

        bot = _Bot()
        result = await expand_current_forward_chain(
            [wrapped_target],
            source_content=[wrapped_target],
            raw_event_content=[raw_wrong, raw_target],
            bot=bot,
            call_action=bot.call_action,
            forward_config=_quiet_forward_config(),
        )

        rendered = render_chain_text(result.chain)
        self.assertIn("EXPECTED-ID-MATCH", rendered)
        self.assertNotIn("WRONG-PRECEDING-RAW", rendered)
        self.assertEqual(bot.calls, [])

    async def test_forward_candidate_with_conflicting_id_is_not_merged(self) -> None:
        """候选带有另一个明确 ID 时，不能仅凭同序号覆盖当前 Forward。"""

        current = {"type": "forward", "data": {"id": "target-id"}}
        conflicting = {
            "type": "forward",
            "data": {
                "id": "other-id",
                "nodes": _forward_with_text("CONFLICTING-CANDIDATE")["data"]["nodes"],
            },
        }

        async def _fake_parse(segment: Any, **_: Any) -> str:
            return "CONFLICT-USED" if segment is conflicting else "CURRENT-USED"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(side_effect=_fake_parse),
        ):
            result = await expand_current_forward_chain(
                [current],
                source_content=[current],
                raw_event_content=[conflicting],
                forward_config=_quiet_forward_config(),
            )

        rendered = render_chain_text(result.chain)
        self.assertIn("CURRENT-USED", rendered)
        self.assertNotIn("CONFLICT-USED", rendered)

    async def test_misaligned_anonymous_raw_candidates_preserve_current_inline_body(self) -> None:
        """两侧 Forward 数量变化后，无 ID 节点不能靠位置补进另一个槽。"""

        current = _forward_with_text("CURRENT-INLINE-BODY")
        raw_candidates = [
            _forward_with_text("WRONG-RAW-FIRST"),
            _forward_with_text("WRONG-RAW-SECOND"),
        ]
        result = await expand_current_forward_chain(
            [current],
            source_content=[current],
            raw_event_content=raw_candidates,
            forward_config=_quiet_forward_config(),
        )
        rendered = render_chain_text(result.chain)
        self.assertIn("CURRENT-INLINE-BODY", rendered)
        self.assertNotIn("WRONG-RAW", rendered)

    async def test_anonymous_current_does_not_hide_conflicting_source_and_raw_ids(self) -> None:
        """current 无 ID 时仍以已配对 source 身份为锚，拒绝另一个资源的 raw 正文。"""

        current = _forward_with_text("CURRENT-INLINE-BODY")
        source = {"type": "forward", "data": {"id": "source-id"}}
        conflicting_raw = _forward_with_text("WRONG-RAW-RESOURCE")
        conflicting_raw["data"]["id"] = "different-raw-id"

        result = await expand_current_forward_chain(
            [current],
            source_content=[source],
            raw_event_content=[conflicting_raw],
            forward_config=_quiet_forward_config(),
        )
        rendered = render_chain_text(result.chain)
        self.assertIn("CURRENT-INLINE-BODY", rendered)
        self.assertNotIn("WRONG-RAW-RESOURCE", rendered)

    async def test_shifted_id_anchor_disables_anonymous_positional_reuse(self) -> None:
        """即便总数相等，已知 ID 跨槽出现也不能把同一 raw 再借给无 ID 的后槽。"""

        current_first = {"type": "forward", "data": {"id": "first-id"}}
        current_second = _forward_with_text("CURRENT-SECOND-BODY")
        raw_first = _forward_with_text("WRONG-ANONYMOUS-RAW")
        raw_second = _forward_with_text("EXPECTED-FIRST-BODY")
        raw_second["data"]["id"] = "first-id"
        result = await expand_current_forward_chain(
            [current_first, current_second],
            source_content=[current_first, current_second],
            raw_event_content=[raw_first, raw_second],
            forward_config=_quiet_forward_config(),
        )
        rendered = render_chain_text(result.chain)
        self.assertIn("CURRENT-SECOND-BODY", rendered)
        self.assertEqual(rendered.count("EXPECTED-FIRST-BODY"), 1)
        self.assertNotIn("WRONG-ANONYMOUS-RAW", rendered)

    async def test_more_complete_source_beats_raw_id_only_candidate(self) -> None:
        inline_source = _forward_with_text("INLINE-SOURCE")
        raw_id_only = {"type": "forward", "data": {"id": "raw-only-id"}}

        async def _fake_parse(segment: Any, **_: Any) -> str:
            return "SOURCE-WON" if segment is inline_source else "RAW-WON"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(side_effect=_fake_parse),
        ):
            result = await expand_current_forward_chain(
                [inline_source],
                source_content=[inline_source],
                raw_event_content=[raw_id_only],
                forward_config=_quiet_forward_config(),
            )

        self.assertIn("SOURCE-WON", render_chain_text(result.chain))
        self.assertNotIn("RAW-WON", render_chain_text(result.chain))

    async def test_richer_inline_metadata_wins_regardless_of_source_side(self) -> None:
        """raw/source 都有节点时，选择真实信息更完整者，而不是固定偏袒某一来源。"""

        rich = _forward_with_text(
            "SAME-INLINE-BODY",
            sender_name="MetadataRichSender",
            sender_id="701",
        )
        poor = {
            "type": "forward",
            "data": {
                "nodes": [
                    {
                        "type": "node",
                        "data": {"content": [_text("SAME-INLINE-BODY")]},
                    }
                ]
            },
        }

        async def _fake_parse(segment: Any, **_: Any) -> str:
            return "RICH-CANDIDATE" if segment is rich else "POOR-CANDIDATE"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(side_effect=_fake_parse),
        ):
            source_wins = await expand_current_forward_chain(
                [rich],
                source_content=[rich],
                raw_event_content=[poor],
                forward_config=_quiet_forward_config(),
            )
            raw_wins = await expand_current_forward_chain(
                [poor],
                source_content=[poor],
                raw_event_content=[rich],
                forward_config=_quiet_forward_config(),
            )

        self.assertIn("RICH-CANDIDATE", render_chain_text(source_wins.chain))
        self.assertNotIn("POOR-CANDIDATE", render_chain_text(source_wins.chain))
        self.assertIn("RICH-CANDIDATE", render_chain_text(raw_wins.chain))
        self.assertNotIn("POOR-CANDIDATE", render_chain_text(raw_wins.chain))

    async def test_candidate_scoring_never_reads_beyond_eight_nodes_or_components(self) -> None:
        """raw/source 选择阶段必须先有界采样，不能在 [:8] 前全量复制外部列表。"""

        node_content = _EightItemReadableList([_text(f"part-{index}") for index in range(20)])
        nodes = _EightItemReadableList(
            [
                {
                    "type": "node",
                    "data": {
                        "nickname": f"Sender-{index}",
                        "user_id": str(index),
                        "content": node_content,
                    },
                }
                for index in range(20)
            ]
        )
        bounded_candidate = {"type": "forward", "data": {"nodes": nodes}}

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(return_value="BOUNDED-SCORE-WON"),
        ) as parser_mock:
            result = await expand_current_forward_chain(
                [bounded_candidate],
                source_content=[bounded_candidate],
                raw_event_content=[{"type": "forward", "data": {"id": "raw-id"}}],
                forward_config=_quiet_forward_config(),
            )

        parser_mock.assert_awaited_once()
        self.assertIn("BOUNDED-SCORE-WON", render_chain_text(result.chain))

    async def test_disabled_forward_writes_explicit_placeholder_without_api_calls(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        async def _call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return None

        result = await expand_current_forward_chain(
            [{"type": "forward", "data": {"id": "must-not-fetch"}}],
            call_action=_call_action,
            forward_config=_quiet_forward_config(enabled=False),
        )

        rendered = render_chain_text(result.chain)
        self.assertEqual(result.parsed_count, 1)
        self.assertEqual(result.failed_count, 0)
        self.assertIn("解析已禁用", rendered)
        self.assertEqual(calls, [])

    async def test_public_body_parser_forwards_disabled_config_and_uses_zero_api(self) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        async def _call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return None

        output = await parse_message_text(
            [{"type": "forward", "data": {"id": "body-parser-id"}}],
            call_action=_call_action,
            forward_message_config=_quiet_forward_config(enabled=False),
        )

        self.assertIn("解析已禁用", output)
        self.assertEqual(calls, [])

    async def test_forward_reply_nested_forward_keeps_sticky_depth_config(self) -> None:
        nested_forward = _forward_with_text("NESTED-BODY-MUST-NOT-EXPAND")
        outer_forward = {
            "type": "forward",
            "data": {
                "nodes": [
                    {
                        "type": "node",
                        "data": {
                            "nickname": "OuterNode",
                            "user_id": "111",
                            "time": int(datetime(2026, 8, 16, 1, 2, 3).timestamp()),
                            "content": [
                                {
                                    "type": "reply",
                                    "data": {
                                        "sender_nickname": "QuotedSender",
                                        "sender_id": "222",
                                        "time": int(
                                            datetime(2026, 8, 15, 4, 5, 6).timestamp()
                                        ),
                                        "chain": [
                                            _text("quoted-before"),
                                            nested_forward,
                                            _text("quoted-after"),
                                        ],
                                    },
                                }
                            ],
                        },
                    }
                ]
            },
        }
        config = _quiet_forward_config(max_nesting_depth=0)

        output = await parse_message_text(
            [outer_forward],
            forward_message_config=config,
        )

        self.assertIn("quoted-before", output)
        self.assertIn("超过配置限制", output)
        self.assertIn("quoted-after", output)
        self.assertNotIn("NESTED-BODY-MUST-NOT-EXPAND", output)

    async def test_unreadable_forward_does_not_block_the_next_slot(self) -> None:
        class Forward(dict):
            def get(self, *_: Any, **__: Any) -> Any:
                raise RuntimeError("broken component proxy")

        broken = Forward({"type": "forward", "data": {"id": "broken"}})
        good = _forward_with_text("GOOD")
        working_chain = [broken, _text("between"), good, _text("tail")]

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(return_value="SECOND-PARSED"),
        ) as parser_mock:
            result = await expand_current_forward_chain(
                working_chain,
                forward_config=_quiet_forward_config(),
            )

        rendered = render_chain_text(result.chain)
        self.assertEqual(result.parsed_count, 2)
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(parser_mock.await_count, 1)
        self.assertIn("无法获取内容", rendered)
        self.assertIn("between", rendered)
        self.assertIn("SECOND-PARSED", rendered)
        self.assertTrue(rendered.endswith("tail"))

    async def test_unreadable_wrapped_forward_can_be_rescued_by_matching_raw_slot(self) -> None:
        class Forward(dict):
            def get(self, *_: Any, **__: Any) -> Any:
                raise RuntimeError("wrapped fields unavailable")

        broken_wrapper = Forward({"type": "forward", "data": {"id": "hidden"}})
        raw_forward = _forward_with_text("RAW-RECOVERY")

        async def _fake_parse(segment: Any, **_: Any) -> str:
            return "RAW-RECOVERED" if segment is raw_forward else "WRONG-CANDIDATE"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(side_effect=_fake_parse),
        ):
            result = await expand_current_forward_chain(
                [broken_wrapper],
                source_content=[broken_wrapper],
                raw_event_content=[raw_forward],
                forward_config=_quiet_forward_config(),
            )

        self.assertEqual(result.parsed_count, 1)
        self.assertEqual(result.failed_count, 0)
        self.assertIn("RAW-RECOVERED", render_chain_text(result.chain))

    async def test_group_adapter_chain_failure_uses_per_slot_fallback(self) -> None:
        chain = [_text("A"), _forward_with_text("X"), _text("B")]
        event = _Event(chain)
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.expand_forward_messages.expand_current_forward_chain",
            new=AsyncMock(side_effect=RuntimeError("unexpected chain failure")),
        ):
            result = await expand_current_forward_messages(
                list(chain),
                event=event,
                config=_group_config().message_parsing,
                source_content=chain,
            )

        rendered = render_chain_text(result.chain)
        self.assertEqual(result.parsed_count, 1)
        self.assertEqual(result.failed_count, 1)
        self.assertIn("A", rendered)
        self.assertIn("无法获取内容", rendered)
        self.assertIn("B", rendered)

    async def test_public_and_group_entries_share_raw_forward_behavior_and_do_not_mutate_event(
        self,
    ) -> None:
        wrapped_chain = [
            _text("prefix:https://example.test/a:b "),
            {"type": "forward", "data": {"id": "wrapped-only"}},
            _text(" suffix:reply-like"),
        ]
        raw_forward = _forward_with_text("RAW-NODE-BODY: https://inside.test/a:b")
        raw_message = {"message": [_text("raw-prefix"), raw_forward]}
        forward_config = _quiet_forward_config()
        group_event = _Event(copy.deepcopy(wrapped_chain), raw_message=copy.deepcopy(raw_message))
        public_event = _Event(copy.deepcopy(wrapped_chain), raw_message=copy.deepcopy(raw_message))
        group_original = copy.deepcopy(group_event.message_obj.message)
        public_original = copy.deepcopy(public_event.message_obj.message)
        group_raw_original = copy.deepcopy(group_event.message_obj.raw_message)
        public_raw_original = copy.deepcopy(public_event.message_obj.raw_message)
        group_message_str = group_event.message_str
        public_message_str = public_event.message_str

        group_output = await run_message_parsing_pipeline(
            group_event,
            config=_group_config(forward_config),
            self_id="999",
        )
        public_output = await parse_current_message_text(
            public_event.message_obj.message,
            event=public_event,
            include_sender=False,
            include_timestamp=False,
            forward_message_config=forward_config,
        )

        self.assertEqual(public_output, group_output)
        self.assertIn("RAW-NODE-BODY: https://inside.test/a:b", group_output)
        self.assertIn("prefix:https://example.test/a:b", group_output)
        self.assertIn("suffix:reply-like", group_output)
        self.assertEqual(group_event.message_obj.message, group_original)
        self.assertEqual(public_event.message_obj.message, public_original)
        self.assertEqual(group_event.message_obj.raw_message, group_raw_original)
        self.assertEqual(public_event.message_obj.raw_message, public_raw_original)
        self.assertEqual(group_event.message_str, group_message_str)
        self.assertEqual(public_event.message_str, public_message_str)
        self.assertEqual(group_event.bot.calls, [])
        self.assertEqual(public_event.bot.calls, [])

    async def test_group_pipeline_parses_each_inline_forward_in_original_order(self) -> None:
        chain = [
            _text("A"),
            _forward_with_text("NODE-ONE"),
            _text("B"),
            _forward_with_text("NODE-TWO", sender_id="222"),
            _text("C"),
        ]
        original = copy.deepcopy(chain)
        event = _Event(chain)

        output = await run_message_parsing_pipeline(
            event,
            config=_group_config(),
            self_id="999",
        )

        self.assertLess(output.index("A"), output.index("NODE-ONE"))
        self.assertLess(output.index("NODE-ONE"), output.index("B"))
        self.assertLess(output.index("B"), output.index("NODE-TWO"))
        self.assertLess(output.index("NODE-TWO"), output.rindex("C"))
        self.assertEqual(chain, original)
        self.assertEqual(event.bot.calls, [])

    async def test_group_and_public_entries_keep_mixed_media_forward_order(self) -> None:
        chain = [
            _text("T0"),
            {
                "type": "image",
                "data": {"url": "https://media.test/image.png"},
            },
            _text("T1"),
            _forward_with_text("FORWARD-NODE"),
            _text("T2"),
            {
                "type": "file",
                "data": {
                    "name": "report.txt",
                    "url": "https://media.test/report.txt",
                },
            },
            _text("T3"),
            {
                "type": "record",
                "data": {"url": "https://media.test/voice.ogg"},
            },
            _text("T4"),
            {
                "type": "video",
                "data": {"url": "https://media.test/video.mp4"},
            },
            _text("T5"),
        ]
        group_event = _Event(copy.deepcopy(chain))
        public_event = _Event(copy.deepcopy(chain))
        group_original = copy.deepcopy(group_event.message_obj.message)
        public_original = copy.deepcopy(public_event.message_obj.message)
        group_message_str = group_event.message_str
        public_message_str = public_event.message_str
        forward_config = _quiet_forward_config()

        group_output = await run_message_parsing_pipeline(
            group_event,
            config=_group_config(forward_config),
            self_id="999",
        )
        public_output = await parse_current_message_text(
            public_event.message_obj.message,
            event=public_event,
            include_sender=False,
            include_timestamp=False,
            forward_message_config=forward_config,
        )

        self.assertEqual(group_output, public_output)
        ordered_markers = (
            "T0",
            "[图片:",
            "T1",
            "FORWARD-NODE",
            "T2",
            "[文件:",
            "T3",
            "[语音:",
            "T4",
            "[视频:",
            "T5",
        )
        positions = [group_output.index(marker) for marker in ordered_markers]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("https://media.test/image.png", group_output)
        self.assertIn("report.txt", group_output)
        self.assertIn("https://media.test/voice.ogg", group_output)
        self.assertIn("https://media.test/video.mp4", group_output)
        self.assertEqual(group_event.message_obj.message, group_original)
        self.assertEqual(public_event.message_obj.message, public_original)
        self.assertEqual(group_event.message_str, group_message_str)
        self.assertEqual(public_event.message_str, public_message_str)

    async def test_forward_internal_text_never_becomes_outer_notice(self) -> None:
        chain = [_text("outer-before"), _forward_with_text("unused"), _text("outer-after")]
        event = _Event(chain)
        forward_block = "[节点系统说明: 历史未验证]: body:https://inside.test/a:b"

        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_forward_chain_expander.parse_forward_segment",
            new=AsyncMock(return_value=forward_block),
        ):
            output = await run_message_parsing_pipeline(
                event,
                config=_group_config(),
                self_id="999",
            )

        # 外层元数据全部关闭，因此结果必须直接从外层正文开始。节点内冒号、URL 冒号和
        # 伪 Reply 文本均留在 Forward 原槽位，不会被拿去搜索并重组外层系统前缀。
        self.assertTrue(output.startswith("outer-before"))
        self.assertLess(output.index("outer-before"), output.index(forward_block))
        self.assertLess(output.index(forward_block), output.index("outer-after"))

    def test_public_fallback_replaces_each_supported_forward_shape(self) -> None:
        chain = [
            {"type": "forward", "data": {"id": "1"}},
            {"type": "forward_msg", "data": {"id": "2"}},
            {"type": "nodes", "data": {"content": []}},
            {"type": "node", "data": {"content": []}},
            _text("tail"),
        ]

        result = build_fallback_current_forward_expansion(chain)

        self.assertEqual(result.parsed_count, 4)
        self.assertEqual(result.failed_count, 4)
        self.assertEqual(render_chain_text(result.chain).count("无法获取内容"), 4)
        self.assertTrue(render_chain_text(result.chain).endswith("tail"))


if __name__ == "__main__":
    unittest.main()
