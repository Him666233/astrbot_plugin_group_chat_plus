"""消息解析完成出口与返回值兼容性测试。

这些测试只锁定“解析结束后怎样把结果交给下一阶段”，不会假装已经存在 LLM 调用或
消息发送能力。解析子管线本身在这里用异步替身隔离，避免把 Forward、Reply、媒体等
组件专项测试重复搬到出口测试中。
"""

from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, patch


from .astrbot_stub import Plain as _Plain

from . import PLUGIN_PACKAGE
from ..common.models.config import GroupChatConfig, PluginConfig, RuntimeConfig
from ..common.models.message import MessagePipelineResult, ParsedMessageResult
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.reply_pipeline import run_reply_pipeline
from ..group_chat.pipeline_entry import launch_reply_pipeline


class _Event:
    """只提供入口和回复管线所需最小接口的事件替身。"""

    def __init__(self, *, fail_extra: bool = False) -> None:
        self.fail_extra = fail_extra
        self.extras: dict[str, object] = {}
        self._has_send_oper = False

    def set_extra(self, key: str, value: object) -> None:
        """模拟正常 extra 存储，或模拟平台拒绝写入的兼容分支。"""

        if self.fail_extra:
            raise RuntimeError("extra storage unavailable")
        self.extras[key] = value

    def get_sender_id(self) -> str:
        return "sender-1"

    def get_self_id(self) -> str:
        return "bot-1"

    def get_group_id(self) -> str:
        return "group-1"

    def get_platform_name(self) -> str:
        return "test"

    def get_message_str(self) -> str:
        return "原始消息"

    def get_messages(self) -> list[str]:
        # 非空链保证 receiver 的空消息守卫不会提前返回。
        return ["原始消息"]

    def is_private_chat(self) -> bool:
        return False


class _ScopedMessageObject:
    """模拟只在当前会话内唯一的原生消息 ID。"""

    def __init__(self, message_id: str) -> None:
        self.message_id = message_id


class _ScopedCommandEvent(_Event):
    """提供原生 ID 和会话作用域，用于验证命令标记不会跨群串联。"""

    def __init__(self, group_id: str, text: str) -> None:
        super().__init__()
        self.message_obj = _ScopedMessageObject("42")
        self._group_id = group_id
        self._text = text

    def get_group_id(self) -> str:
        return self._group_id

    def get_message_str(self) -> str:
        return self._text

    def get_messages(self) -> list[object]:
        return [_Plain(self._text)]


class _RaisingLogger:
    """模拟日志后端在真正写入时失败。"""

    def info(self, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("logger unavailable")

    def exception(self, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("logger unavailable")


class _UnreadableMessageFields:
    """模拟 message_id/timestamp descriptor 在属性读取阶段失败。"""

    @property
    def message_id(self) -> str:
        raise RuntimeError("message id proxy unavailable")

    @property
    def timestamp(self) -> int:
        raise RuntimeError("timestamp proxy unavailable")


class _BrokenIdCommandEvent(_Event):
    """指令事件仍有可读消息链，但 ID 相关属性和一个 getter 不可读。"""

    @property
    def message_obj(self) -> _UnreadableMessageFields:
        return _UnreadableMessageFields()

    @property
    def get_platform_name(self) -> object:
        # get_event_message_id 的 getter 读取阶段必须单独失败关闭。
        raise RuntimeError("platform getter proxy unavailable")

    def get_message_str(self) -> str:
        return "/help"

    def get_messages(self) -> list[object]:
        return [_Plain("/help")]


class _UnreadableMessageObjectEvent(_Event):
    """普通非空消息的 message_obj 与发送者 getter 属性均不可读。"""

    @property
    def message_obj(self) -> object:
        raise RuntimeError("message object proxy unavailable")

    @property
    def get_sender_id(self) -> object:
        raise RuntimeError("sender getter proxy unavailable")


class _AttributeRaisingLogger:
    """模拟动态代理在读取日志方法属性时就抛出非 AttributeError。"""

    def __getattribute__(self, name: str) -> object:
        if name in {"info", "warning", "exception"}:
            raise RuntimeError("logger attribute unavailable")
        return object.__getattribute__(self, name)


class _GuardAttributeRaisingEvent(_Event):
    """按字段模拟入口守卫动态属性读取/写入失败。"""

    def __init__(
        self,
        *failed_reads: str,
        empty_text: bool = False,
        fail_call_llm_write: bool = False,
    ) -> None:
        super().__init__()
        object.__setattr__(self, "_failed_reads", frozenset(failed_reads))
        object.__setattr__(self, "_empty_text", empty_text)
        object.__setattr__(self, "_fail_call_llm_write", fail_call_llm_write)

    def __getattribute__(self, name: str) -> object:
        try:
            failed_reads = object.__getattribute__(self, "_failed_reads")
        except AttributeError:
            failed_reads = frozenset()
        if name in failed_reads:
            raise RuntimeError(f"guard attribute unavailable: {name}")
        return object.__getattribute__(self, name)

    def __setattr__(self, name: str, value: object) -> None:
        try:
            fail_write = object.__getattribute__(self, "_fail_call_llm_write")
        except AttributeError:
            fail_write = False
        if name == "call_llm" and fail_write:
            raise RuntimeError("call_llm write unavailable")
        object.__setattr__(self, name, value)

    def get_message_str(self) -> str:
        return "" if self._empty_text else super().get_message_str()


class _BoolRaisingMessageChain:
    """模拟读取成功、但在判断消息链是否非空时失败的动态容器。"""

    def __bool__(self) -> bool:
        raise RuntimeError("message chain truth value unavailable")


class _BoolRaisingMessageChainEvent(_Event):
    """返回布尔状态不可读的消息链，验证入口按空事件失败关闭。"""

    def __init__(self) -> None:
        super().__init__()
        # 沿用现有 subTest 标签字段，让失败输出能指出异常发生在容器真值判断阶段。
        self._failed_reads = frozenset({"get_messages.__bool__"})

    def get_message_str(self) -> str:
        return ""

    def get_messages(self) -> _BoolRaisingMessageChain:
        return _BoolRaisingMessageChain()


class MessagePipelineResultTests(unittest.IsolatedAsyncioTestCase):
    """验证结构化出口、旧 extra 以及各层透传关系。"""

    async def test_success_returns_ready_result_and_completion_markers(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="[发送者: Alice(ID:1)]: 解析后的正文"),
        ):
            result = await run_reply_pipeline(event, config=GroupChatConfig())

        # accepted 只表示守卫通过；真正可交给回复阶段还要由 ready_for_reply 复核解析产物。
        self.assertTrue(result.accepted)
        self.assertIsNone(result.stop_reason)
        self.assertTrue(result.ready_for_reply)
        self.assertEqual(result.parsed_text, "[发送者: Alice(ID:1)]: 解析后的正文")
        self.assertIsInstance(result.parsed_message, ParsedMessageResult)
        self.assertTrue(result.parsed_message.parsing_completed)
        self.assertTrue(result.parsing_completed)
        self.assertTrue(result.parsed_message.has_text)

        self.assertTrue(event.extras["_chat_plus_reply_accepted"])
        self.assertTrue(event.extras["_chat_plus_message_parsing_completed"])
        self.assertTrue(event.extras["_chat_plus_reply_ready"])

    async def test_blacklist_returns_explicit_stopped_result_without_parsing(self) -> None:
        event = _Event()
        config = GroupChatConfig(
            enable_user_blacklist=True,
            blacklist_user_ids=("sender-1",),
        )
        # 黑名单必须早于解析。若实现误调用解析替身，side_effect 会让测试立即失败。
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(side_effect=AssertionError("blacklisted message was parsed")),
        ) as parser:
            result = await run_reply_pipeline(
                event,
                config=config,
                sender_id="sender-1",
            )

        parser.assert_not_awaited()
        self.assertFalse(result.accepted)
        self.assertEqual(result.stop_reason, "sender_blacklisted")
        self.assertIsNone(result.parsed_message)
        self.assertEqual(result.parsed_text, "")
        self.assertFalse(result.ready_for_reply)
        self.assertTrue(event.extras["_chat_plus_skipped_by_blacklist"])
        self.assertFalse(event.extras["_chat_plus_message_parsing_completed"])
        self.assertFalse(event.extras["_chat_plus_reply_ready"])

    async def test_blacklist_result_survives_logger_failure(self) -> None:
        event = _Event()
        result = await run_reply_pipeline(
            event,
            config=GroupChatConfig(
                enable_user_blacklist=True,
                blacklist_user_ids=("sender-1",),
            ),
            sender_id="sender-1",
            logger=_RaisingLogger(),
        )

        self.assertFalse(result.accepted)
        self.assertEqual(result.stop_reason, "sender_blacklisted")
        self.assertFalse(result.ready_for_reply)

    async def test_extra_write_failure_does_not_discard_real_return_value(self) -> None:
        event = _Event(fail_extra=True)
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="仍然有效的解析正文"),
        ):
            result = await run_reply_pipeline(event, config=GroupChatConfig())

        # event.extra 只是观测通道；平台拒绝写入时，结构化返回值仍是唯一可信出口。
        self.assertTrue(result.accepted)
        self.assertTrue(result.ready_for_reply)
        self.assertEqual(result.parsed_text, "仍然有效的解析正文")
        self.assertEqual(event.extras, {})

    async def test_logger_failure_does_not_discard_completed_result(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="日志失败时仍应返回"),
        ):
            result = await run_reply_pipeline(
                event,
                config=GroupChatConfig(),
                logger=_RaisingLogger(),
            )

        self.assertTrue(result.ready_for_reply)
        self.assertEqual(result.parsed_text, "日志失败时仍应返回")

    async def test_parser_exception_returns_explicit_incomplete_result(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(side_effect=RuntimeError("unexpected parser failure")),
        ):
            result = await run_reply_pipeline(
                event,
                config=GroupChatConfig(),
                logger=_RaisingLogger(),
            )

        # 消息已通过黑名单守卫，所以 accepted=True；但解析没有走到出口，必须和成功结果
        # 明确区分，且失败日志后端也不能让这个结构化结果再次丢失。
        self.assertTrue(result.accepted)
        self.assertEqual(result.stop_reason, "message_parsing_failed")
        self.assertIsNotNone(result.parsed_message)
        self.assertFalse(result.parsed_message.parsing_completed)
        self.assertFalse(result.parsing_completed)
        self.assertFalse(result.parsed_message.has_text)
        self.assertEqual(result.parsed_text, "")
        self.assertFalse(result.ready_for_reply)
        self.assertTrue(event.extras["_chat_plus_reply_accepted"])
        self.assertFalse(event.extras["_chat_plus_message_parsing_completed"])
        self.assertFalse(event.extras["_chat_plus_reply_ready"])
        self.assertNotIn("_chat_plus_parsed_message", event.extras)

    async def test_launch_reply_pipeline_returns_exact_downstream_object(self) -> None:
        event = _Event()
        expected = MessagePipelineResult(
            accepted=True,
            parsed_message=ParsedMessageResult("透传文本", True),
        )
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline_entry.run_reply_pipeline",
            new=AsyncMock(return_value=expected),
        ) as downstream:
            actual = await launch_reply_pipeline(event, config=GroupChatConfig())

        # pipeline_entry 只汇聚参数，不能重新包装结果，否则未来附加结果字段可能被遗漏。
        self.assertIs(actual, expected)
        self.assertEqual(downstream.await_args.kwargs["sender_id"], "sender-1")
        self.assertEqual(downstream.await_args.kwargs["self_id"], "bot-1")

    async def test_receiver_success_path_returns_pipeline_result(self) -> None:
        event = _Event()
        receiver = GroupChatReceiver(PluginConfig(), logger=None)
        expected = MessagePipelineResult(
            accepted=True,
            parsed_message=ParsedMessageResult("接收器返回文本", True),
        )
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(return_value=expected),
        ) as launch:
            actual = await receiver.handle_message(event)

        launch.assert_awaited_once()
        self.assertIs(actual, expected)

    async def test_dynamic_id_fields_do_not_break_high_or_low_command_paths(self) -> None:
        event = _BrokenIdCommandEvent()
        receiver = GroupChatReceiver(PluginConfig(), logger=None)

        # 高优先级路径必须在 message_id/timestamp/getter 不可读时仍用其余字段生成同一
        # fallback key；随后低优先级路径应命中该标记并跳过，而不是重新抛动态属性异常。
        await receiver.handle_command_filter(event)
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(side_effect=AssertionError("command entered reply pipeline")),
        ) as launch:
            result = await receiver.handle_message(event)

        self.assertIsNone(result)
        launch.assert_not_awaited()
        self.assertTrue(event.extras.get("_chat_plus_command_message"))
        self.assertTrue(event.extras.get("_chat_plus_skipped_by_command_filter"))

    async def test_native_message_ids_are_scoped_to_their_chat(self) -> None:
        receiver = GroupChatReceiver(PluginConfig(), logger=None)
        command_event = _ScopedCommandEvent("group-a", "/help")
        ordinary_event = _ScopedCommandEvent("group-b", "普通消息")

        await receiver.handle_command_filter(command_event)
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(
                return_value=MessagePipelineResult(
                    accepted=True,
                    parsed_message=ParsedMessageResult("群 B 应继续进入管线", True),
                ),
            ),
        ) as launch:
            result = await receiver.handle_message(ordinary_event)

        # Telegram 等平台的原生 message_id 只在单个会话内递增；群 A 的 42 不能吞掉群 B 的 42。
        launch.assert_awaited_once()
        self.assertIsNotNone(result)
        self.assertFalse(ordinary_event.extras.get("_chat_plus_skipped_by_command_filter", False))

    async def test_unreadable_message_obj_and_getter_keep_low_path_handoff(self) -> None:
        event = _UnreadableMessageObjectEvent()
        receiver = GroupChatReceiver(PluginConfig(), logger=None)
        expected = MessagePipelineResult(
            accepted=True,
            parsed_message=ParsedMessageResult("动态 ID 回退后仍进入管线", True),
        )

        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(return_value=expected),
        ) as launch:
            actual = await receiver.handle_message(event)

        # get_message_str/get_messages 已确认事件非空；message_obj 和 sender getter 只影响
        # 事件 ID 的部分字段，不能阻止低优先级入口把消息交给回复管线。
        launch.assert_awaited_once()
        self.assertIs(actual, expected)

    async def test_receiver_debug_logger_proxy_cannot_block_pipeline_handoff(self) -> None:
        """debug 日志属性读取失败时，入口仍必须原样交付结构化下游结果。"""

        event = _Event()
        receiver = GroupChatReceiver(
            PluginConfig(runtime=RuntimeConfig(debug_log=True)),
            logger=_AttributeRaisingLogger(),
        )
        expected = MessagePipelineResult(
            accepted=True,
            parsed_message=ParsedMessageResult("入口日志失败仍返回", True),
        )
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(return_value=expected),
        ) as launch:
            actual = await receiver.handle_message(event)

        launch.assert_awaited_once()
        self.assertIs(actual, expected)

    async def test_receiver_dynamic_guard_fields_fail_closed_without_raising(self) -> None:
        """私聊/send_oper/空事件关键属性不可读时不能误放行或截断守卫返回。"""

        receiver = GroupChatReceiver(PluginConfig(), logger=None)
        cases = (
            _GuardAttributeRaisingEvent("is_private_chat"),
            _GuardAttributeRaisingEvent("_has_send_oper"),
            _GuardAttributeRaisingEvent(
                "get_messages",
                "should_call_llm",
                empty_text=True,
                fail_call_llm_write=True,
            ),
            _BoolRaisingMessageChainEvent(),
        )
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.entry.launch_reply_pipeline",
            new=AsyncMock(side_effect=AssertionError("unsafe event was misallowed")),
        ) as launch:
            for event in cases:
                with self.subTest(failures=event._failed_reads):
                    result = await receiver.handle_message(event)
                    self.assertIsNone(result)

        launch.assert_not_awaited()
        # getter 不可读与“getter 成功但返回容器无法做布尔判断”都必须按空事件失败关闭；
        # 前一项的默认 LLM 控制字段同时不可读/不可写也不能让入口抛异常。
        self.assertTrue(cases[-2].extras["_chat_plus_empty_message"])
        self.assertTrue(cases[-1].extras["_chat_plus_empty_message"])

    async def test_legacy_parsed_message_extra_remains_plain_string(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="旧消费者读取的字符串"),
        ):
            result = await run_reply_pipeline(event, config=GroupChatConfig())

        # 结构化模型通过 return 交付；旧 key 必须继续保存 str，不能突然换成 dataclass。
        legacy_value = event.extras["_chat_plus_parsed_message"]
        self.assertIsInstance(legacy_value, str)
        self.assertEqual(legacy_value, result.parsed_text)

    def test_models_are_frozen_slotted_read_only_values(self) -> None:
        parsed = ParsedMessageResult("不可变正文", True)
        pipeline = MessagePipelineResult(accepted=True, parsed_message=parsed)

        with self.assertRaises(FrozenInstanceError):
            parsed.text = "被篡改"  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            pipeline.accepted = False  # type: ignore[misc]
        self.assertFalse(hasattr(parsed, "__dict__"))
        self.assertFalse(hasattr(pipeline, "__dict__"))

    def test_ready_semantics_require_acceptance_completion_and_text(self) -> None:
        complete = ParsedMessageResult("正文", True)
        incomplete = ParsedMessageResult("正文", False)
        whitespace = ParsedMessageResult("   \n", True)

        self.assertTrue(MessagePipelineResult(True, complete).ready_for_reply)
        self.assertFalse(MessagePipelineResult(False, complete, "stopped").ready_for_reply)
        self.assertFalse(MessagePipelineResult(True, incomplete).ready_for_reply)
        self.assertFalse(MessagePipelineResult(True, whitespace).ready_for_reply)
        self.assertFalse(MessagePipelineResult(True, complete, "late_stop").ready_for_reply)
        self.assertFalse(MessagePipelineResult(True, None).ready_for_reply)
        self.assertTrue(MessagePipelineResult(True, complete).parsing_completed)
        self.assertFalse(MessagePipelineResult(True, None).parsing_completed)
        self.assertFalse(whitespace.has_text)
        self.assertEqual(complete.final_text, "正文")


if __name__ == "__main__":
    unittest.main()
