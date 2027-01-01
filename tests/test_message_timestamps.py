"""验证消息发送时间的来源边界，以及 Reply 补时失败时的正文与预算保留。

刻意设置不同的发送时间和适配器接收时间，防止测试因两者接近而掩盖来源错误；
查询只用于补足包装 Reply 的真实时间，不替换已有引用正文或修改传入组件。
"""

from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from typing import Any

from ..common.parsers.chain_renderer import render_chain_text
from ..common.parsers.current_reply_chain_expander import expand_current_reply_chain
from ..common.parsers.placeholders import UNKNOWN_TIME
from ..common.parsers.platform_api import API_CALL_HARD_LIMIT
from ..common.parsers.reply_parser import parse_reply_segment
from ..common.parsers.timestamp_parser import format_timestamp, resolve_message_timestamp


SENT_TIME = 1700000000
RECEIVED_TIME = 1800000000


def _reply() -> SimpleNamespace:
    """模拟 aiocqhttp 已补齐引用正文、但 time 取自接收时刻的包装 Reply。"""
    return SimpleNamespace(
        type="Reply",
        id="123",
        sender_id="333",
        sender_nickname="Sender",
        time=RECEIVED_TIME,
        chain=[{"type": "text", "data": {"text": "quoted body"}}],
    )


def _event(*, platform: str = "aiocqhttp", raw_time: Any = SENT_TIME) -> Any:
    """把 raw 发送时间与包装接收时间同时提供，供优先级和无效值场景复用。"""
    return SimpleNamespace(
        get_platform_name=lambda: platform,
        get_group_id=lambda: "777",
        message_obj=SimpleNamespace(
            timestamp=RECEIVED_TIME,
            raw_message={"post_type": "message", "time": raw_time},
        ),
    )


class MessageTimestampTests(unittest.TestCase):
    """当前消息的时间必须遵守显式来源优先与平台差异，不能混用接收时间。"""

    def test_onebot_uses_original_time_instead_of_adapter_receipt_time(self) -> None:
        """OneBot 当前事件从 raw.time 取真实发送时间。"""
        self.assertEqual(resolve_message_timestamp(event=_event()), SENT_TIME)

    def test_onebot_missing_time_does_not_fall_back_to_receipt_time(self) -> None:
        """raw 时间缺失或无效时保留未知，禁止拿包装 timestamp 伪装成发送时间。"""
        for raw_time in (None, "", 0, -1, "invalid"):
            with self.subTest(raw_time=raw_time):
                self.assertEqual(
                    resolve_message_timestamp(event=_event(raw_time=raw_time)), 0
                )
        event = _event()
        del event.message_obj.raw_message
        self.assertEqual(resolve_message_timestamp(event=event), 0)

    def test_explicit_times_and_other_platform_precedence_are_preserved(self) -> None:
        """显式参数、节点时间和调用方备用值仍有效，其他平台继续使用自身包装时间。"""
        self.assertEqual(
            resolve_message_timestamp(timestamp=42, event=_event()), 42
        )
        self.assertEqual(
            resolve_message_timestamp(data={"time": 43}, event=_event()), 43
        )
        self.assertEqual(
            resolve_message_timestamp(event=_event(raw_time=None), fallback=44), 44
        )
        self.assertEqual(
            resolve_message_timestamp(event=_event(platform="other")), RECEIVED_TIME
        )

    def test_explicit_message_object_keeps_its_timestamp_priority(self) -> None:
        """调用方明确传入的消息对象优先于当前事件，不能被 OneBot raw 时间覆盖。"""
        for source in (
            SimpleNamespace(timestamp=1600000000),
            SimpleNamespace(timestamp=1600000000, raw_message={"time": SENT_TIME}),
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    resolve_message_timestamp(event=_event(), message_obj=source),
                    1600000000,
                )


class ReplyTimestampTests(unittest.IsolatedAsyncioTestCase):
    """引用补时共用平台缓存和预算，失败只影响时间字段，不连带丢弃引用正文。"""

    async def test_wrapped_reply_fetches_original_time_once_without_mutation(self) -> None:
        """重复引用只查询一次真实时间，保留包装正文与原对象，不采用接口返回的替代正文。"""
        reply = _reply()
        original = copy.deepcopy(reply)
        calls: list[tuple[str, dict[str, Any]]] = []
        context: dict[str, Any] = {}

        async def call_action(action: str, **params: Any) -> Any:
            calls.append((action, params))
            return {
                "message_id": 123,
                "time": SENT_TIME,
                "sender": {"user_id": 333, "nickname": "Sender"},
                "message": [{"type": "text", "data": {"text": "api body"}}],
            }

        result = await expand_current_reply_chain(
            [reply, reply],
            event=_event(),
            self_id="999",
            call_action=call_action,
            parse_context=context,
        )
        output = render_chain_text(result.chain)
        self.assertEqual(output.count(format_timestamp(SENT_TIME)), 2)
        self.assertNotIn(format_timestamp(RECEIVED_TIME), output)
        self.assertEqual(output.count("quoted body"), 2)
        self.assertNotIn("api body", output)
        self.assertEqual(calls, [("get_msg", {"message_id": 123, "self_id": "999"})])
        self.assertEqual(context["api_call_count"], 1)
        self.assertEqual(reply, original)

    async def test_failed_timestamp_lookup_keeps_body_and_caches_unknown_time(self) -> None:
        """全部兼容参数失败后缓存未知结果；第二个相同引用不再重复四次失败调用。"""
        calls = 0
        context: dict[str, Any] = {}

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return {"status": "failed", "retcode": 1}

        result = await expand_current_reply_chain(
            [_reply(), _reply()],
            event=_event(),
            self_id="999",
            call_action=call_action,
            parse_context=context,
        )
        output = render_chain_text(result.chain)
        self.assertEqual(output.count(UNKNOWN_TIME), 2)
        self.assertEqual(output.count("quoted body"), 2)
        self.assertNotIn(format_timestamp(RECEIVED_TIME), output)
        self.assertEqual(calls, 4)
        self.assertEqual(context["api_call_count"], 4)

    async def test_exhausted_budget_keeps_time_unknown_without_api_call(self) -> None:
        """额度已耗尽时不发送查询，以未知时间保留引用正文，也不增加共享计数。"""
        calls = 0
        context = {"api_call_count": API_CALL_HARD_LIMIT}

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return None

        result = await expand_current_reply_chain(
            [_reply()],
            event=_event(),
            call_action=call_action,
            parse_context=context,
        )
        output = render_chain_text(result.chain)
        self.assertIn(UNKNOWN_TIME, output)
        self.assertIn("quoted body", output)
        self.assertNotIn(format_timestamp(RECEIVED_TIME), output)
        self.assertEqual(calls, 0)
        self.assertEqual(context["api_call_count"], API_CALL_HARD_LIMIT)

    async def test_explicit_dict_and_other_platform_reply_times_are_preserved(self) -> None:
        """显式字典节点和非 OneBot 引用时间不属于适配器补时问题，不触发额外核验。"""
        calls = 0

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return None

        for platform, reply in (
            ("other", _reply()),
            ("aiocqhttp", {"type": "reply", "data": vars(_reply())}),
        ):
            with self.subTest(platform=platform):
                result = await expand_current_reply_chain(
                    [reply], event=_event(platform=platform), call_action=call_action
                )
                self.assertIn(
                    format_timestamp(RECEIVED_TIME), render_chain_text(result.chain)
                )
        self.assertEqual(calls, 0)

    async def test_hidden_timestamp_does_not_trigger_verification(self) -> None:
        """关闭引用时间显示时，无论包装时间有效与否都不为隐藏字段消耗 API 额度。"""
        calls = 0

        async def call_action(action: str, **params: Any) -> Any:
            nonlocal calls
            calls += 1
            return None

        for time in (RECEIVED_TIME, 0, None):
            reply = _reply()
            reply.time = time
            output = await parse_reply_segment(
                reply,
                call_action=call_action,
                force_required_metadata=True,
                include_reply_timestamp=False,
                verify_timestamp=True,
            )
            self.assertIn("quoted body", output)
            self.assertNotIn(format_timestamp(RECEIVED_TIME), output)
        self.assertEqual(calls, 0)
