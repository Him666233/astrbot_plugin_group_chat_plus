"""从公开事件读取器、指令检测和群聊入口验证连续故障后的备用路径。

测试覆盖公开消息链、包装链、纯文本方法和字段的优先级，以及整链渲染、
单槽渲染都失败后的独立文本读取；最后一层也不能泄漏异常对象或误报可用正文。
"""

from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import PLUGIN_PACKAGE
from ..common.models.config import CommandFilterConfig, PluginConfig
from ..common.parsers.current_message_orchestrator import _render_chain_safely
from ..common.parsers.event_message_reader import extract_event_message_content
from ..common.utils.command_filter import CommandDetector
from ..group_chat.entry import GroupChatReceiver, _has_send_operation_or_unknown, _prevent_default_llm


def _fail():
    """模拟动态 getter 抛错，区别于成功读取到空值的情况。"""
    raise RuntimeError("getter unavailable")


def _text(text):
    return {"type": "text", "data": {"text": text}}


class EventReadFallbackTests(unittest.IsolatedAsyncioTestCase):
    """锁定正常优先级与失败后的下一层入口，避免兜底代码存在却无法到达。"""

    def test_whole_and_single_slot_renderer_failure_preserves_text_and_unknown(self):
        """整链和逐槽 renderer 均抛错时，独立读文本保留前后文，坏槽固定降为未知段。"""
        class BrokenText:
            def __str__(self):
                raise RuntimeError("text unavailable")

        chain = [_text("before "), _text(BrokenText()), _text(" after")]
        with patch(
            f"{PLUGIN_PACKAGE}.common.parsers.current_message_orchestrator.render_chain_text",
            side_effect=RuntimeError("renderer unavailable"),
        ):
            output = _render_chain_safely(chain, logger=None)
        self.assertEqual(output, "before [未知消息段] after")

    def test_public_chain_wins_without_reading_wrapped_chain(self):
        """公开 get_messages 已成功时，不应再访问会抛错的低优先级 message_obj。"""
        class Event:
            @property
            def message_obj(self):
                raise AssertionError("lower-priority source should not be read")

            def get_messages(self):
                return [_text("public")]

        self.assertEqual(extract_event_message_content(Event()), [_text("public")])

    def test_empty_public_chain_is_an_authoritative_result(self):
        """公开方法明确返回空链时，禁止复用陈旧包装正文触发指令检测。"""
        event = SimpleNamespace(
            get_messages=lambda: [],
            get_message_str=lambda: "/stale",
            message_obj=SimpleNamespace(message=[_text("/stale")]),
        )
        self.assertEqual(extract_event_message_content(event), [])
        self.assertFalse(CommandDetector(CommandFilterConfig()).is_command_message(event))

    def test_failed_public_getter_uses_wrapped_chain_for_command_detection(self):
        """公开方法抛错才降级到包装链，并让指令检测与正文解析读取同一来源。"""
        event = SimpleNamespace(
            get_messages=_fail,
            message_obj=SimpleNamespace(message=[_text("/help")]),
        )
        self.assertEqual(extract_event_message_content(event), [_text("/help")])
        self.assertTrue(CommandDetector(CommandFilterConfig()).is_command_message(event))

    def test_all_structured_sources_failing_still_use_text_fields(self):
        """公开链、包装链与文本方法依次失败后，包装对象的文本字段仍应可用。"""
        class BrokenMessage:
            message_str = "/help"

            @property
            def message(self):
                raise RuntimeError("chain unavailable")

        event = SimpleNamespace(
            get_messages=_fail,
            get_message_str=_fail,
            message_obj=BrokenMessage(),
        )
        self.assertEqual(extract_event_message_content(event), "/help")
        self.assertTrue(CommandDetector(CommandFilterConfig()).is_command_message(event))

    def test_every_source_failing_returns_empty_without_raising(self):
        """所有事件属性都不可读时，返回空内容且不误判指令，不向外传播读取异常。"""
        class Event:
            def __getattribute__(self, name):
                raise RuntimeError("all event reads unavailable")

        self.assertEqual(extract_event_message_content(Event()), "")
        self.assertFalse(CommandDetector(CommandFilterConfig()).is_command_message(Event()))

    def test_bad_component_does_not_hide_later_plain_command(self):
        """坏组件不能遮住后续文本指令；文件名看似指令也不能当成普通文本执行。"""
        class BrokenComponent:
            @property
            def type(self):
                raise RuntimeError("unreadable component")

        event = SimpleNamespace(get_messages=lambda: [BrokenComponent(), _text("/help")])
        self.assertTrue(CommandDetector(CommandFilterConfig()).is_command_message(event))
        event.get_messages = lambda: [{"type": "file", "data": {"name": "/help"}}]
        self.assertFalse(CommandDetector(CommandFilterConfig()).is_command_message(event))

    def test_llm_control_uses_public_method_then_internal_compatibility_field(self):
        """优先调用事件公开方法；方法失败才写兼容字段，True 的语义由参考源码确认。"""
        calls = []
        event = SimpleNamespace(should_call_llm=lambda value: calls.append(value))
        _prevent_default_llm(event)
        self.assertEqual(calls, [True])
        self.assertFalse(hasattr(event, "call_llm"))

        event.should_call_llm = lambda value: _fail()
        _prevent_default_llm(event)
        self.assertIs(event.call_llm, True)

    def test_broken_internal_guards_remain_fail_closed(self):
        """发送状态不可读且兼容字段不可写时，守卫保持保守状态，阻止重复进入处理。"""
        class Event:
            __slots__ = ()

            @property
            def _has_send_oper(self):
                raise RuntimeError("send state unavailable")

        _prevent_default_llm(Event())
        self.assertTrue(_has_send_operation_or_unknown(Event()))

    async def test_receiver_keeps_readable_wrapped_media_after_getter_failure(self):
        """公开链读取失败后，群聊入口应接收包装链里的图片并交付可读解析文本。"""
        event = SimpleNamespace(
            get_messages=_fail,
            get_message_str=lambda: "",
            get_platform_name=lambda: "test",
            get_group_id=lambda: "777",
            get_sender_id=lambda: "111",
            get_self_id=lambda: "999",
            message_obj=SimpleNamespace(message=[{"type": "image", "data": {"url": "https://example.test/image.png"}}]),
        )
        result = await GroupChatReceiver(PluginConfig(), logger=None).handle_message(event)
        self.assertIsNotNone(result)
        self.assertTrue(result.ready_for_reply)
        self.assertIn("https://example.test/image.png", result.parsed_text)
