"""群聊回复路径骨架测试：扁平化输入打包与回复派发接线。

这些测试锁定"解析出口之后怎样把消息交给回复路径"：
1. build_group_chat_reply_input 把 ready 的解析结果与一次性会话上下文打包成
   不可变的 GroupChatReplyInput，其中 ai_visible_text 必须原样等于最终解析文本；
2. 未满足 ready 条件的结果不会被打包，守卫停止、解析失败与空文本都不例外；
3. reply_pipeline 在 ready 时才把扁平输入派发给群聊回复路径，回复路径内部的
   异常不能反向破坏已经完成的解析结果。

回复路径本身是骨架占位，不会真正生成或发送回复；这里同样不假装存在 LLM 调用。
"""

from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from . import PLUGIN_PACKAGE
from ..common.models.config import GroupChatConfig
from ..common.models.message import MessagePipelineResult, ParsedMessageResult
from ..common.utils.logging import configure_logging
from ..group_chat.pipeline.reply_pipeline import run_reply_pipeline
from ..group_chat.reply_input import (
    GroupChatReplyInput,
    build_group_chat_reply_input,
)
from ..group_chat.reply_service import run_group_chat_reply


class _Event:
    """提供回复输入打包所需最小接口的事件替身。"""

    def __init__(self) -> None:
        self.extras: dict[str, object] = {}
        # message_obj 提供原生消息 ID，让 get_event_message_id 走带作用域的 native 分支。
        self.message_obj = SimpleNamespace(message_id="1001", timestamp=None)

    def set_extra(self, key: str, value: object) -> None:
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
        return ["原始消息"]


class _GetterRaisingEvent(_Event):
    """模拟会话上下文 getter 在属性读取阶段失败的动态代理。"""

    def __init__(self) -> None:
        # 不调用父类构造：父类会写入 message_obj 实例属性，与本类的只读
        # property 冲突；这里只需要 extras 存储和抛错的上下文 getter。
        self.extras: dict[str, object] = {}

    @property
    def get_group_id(self) -> object:
        raise RuntimeError("group getter proxy unavailable")

    @property
    def get_platform_name(self) -> object:
        raise RuntimeError("platform getter proxy unavailable")

    @property
    def message_obj(self) -> object:
        raise RuntimeError("message object proxy unavailable")


class _RaisingLogger:
    """模拟日志后端在真正写入时失败。"""

    def info(self, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("logger unavailable")

    def exception(self, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("logger unavailable")


def _ready_result(text: str = "[发送者: Alice(ID:1)]: 解析后的正文") -> MessagePipelineResult:
    """构造一个满足 ready_for_reply 的完成结果。"""

    return MessagePipelineResult(
        accepted=True,
        parsed_message=ParsedMessageResult(text=text, parsing_completed=True),
    )


class GroupChatReplyInputTests(unittest.TestCase):
    """验证扁平化回复输入模型的打包契约与不可变性。"""

    def test_ready_result_is_flattened_with_session_context(self) -> None:
        result = _ready_result("[发送者: Alice(ID:1)]: AI 实际看到的完整文本")
        reply_input = build_group_chat_reply_input(
            _Event(),
            result=result,
            sender_id="sender-1",
            self_id="bot-1",
        )

        self.assertIsNotNone(reply_input)
        # ai_visible_text 必须原样等于解析出口的最终文本；打包层不做二次解释。
        self.assertEqual(
            reply_input.ai_visible_text,
            "[发送者: Alice(ID:1)]: AI 实际看到的完整文本",
        )
        self.assertEqual(reply_input.platform_name, "test")
        self.assertEqual(reply_input.group_id, "group-1")
        self.assertEqual(reply_input.sender_id, "sender-1")
        self.assertEqual(reply_input.self_id, "bot-1")
        # _Event 提供原生 message_id=1001；稳定标识应携带该原生 ID 与作用域信息。
        self.assertIn("1001", reply_input.message_id)
        self.assertTrue(reply_input.message_id.startswith("native|"))
        self.assertTrue(reply_input.has_text)

    def test_not_ready_results_are_never_packaged(self) -> None:
        # 守卫停止、解析失败与空文本都必须返回 None，不能被伪装成可回复输入。
        cases = (
            MessagePipelineResult(accepted=False, stop_reason="sender_blacklisted"),
            MessagePipelineResult(
                accepted=True,
                parsed_message=ParsedMessageResult("正文", False),
                stop_reason="message_parsing_failed",
            ),
            MessagePipelineResult(
                accepted=True,
                parsed_message=ParsedMessageResult("   \n", True),
            ),
            MessagePipelineResult(accepted=True, parsed_message=None),
        )
        for result in cases:
            with self.subTest(stop_reason=result.stop_reason):
                self.assertIsNone(
                    build_group_chat_reply_input(
                        _Event(),
                        result=result,
                        sender_id="sender-1",
                        self_id="bot-1",
                    )
                )

    def test_getter_failures_degrade_fields_without_discarding_result(self) -> None:
        reply_input = build_group_chat_reply_input(
            _GetterRaisingEvent(),
            result=_ready_result(),
            sender_id="sender-1",
            self_id="bot-1",
        )

        # 单个会话字段不可读只让该字段降级为空字符串，已完成的解析文本必须保留。
        self.assertIsNotNone(reply_input)
        self.assertEqual(reply_input.ai_visible_text, "[发送者: Alice(ID:1)]: 解析后的正文")
        self.assertEqual(reply_input.platform_name, "")
        self.assertEqual(reply_input.group_id, "")
        # message_obj 不可读时 get_event_message_id 走兜底组合键，仍能生成稳定标识。
        self.assertNotEqual(reply_input.message_id, "")

    def test_model_is_frozen_slotted_read_only_value(self) -> None:
        reply_input = GroupChatReplyInput(
            ai_visible_text="文本",
            platform_name="test",
            group_id="group-1",
            sender_id="sender-1",
            self_id="bot-1",
            message_id="native|test|1001",
        )

        with self.assertRaises(FrozenInstanceError):
            reply_input.group_id = "被篡改"  # type: ignore[misc]
        self.assertFalse(hasattr(reply_input, "__dict__"))


class GroupChatReplyServiceTests(unittest.IsolatedAsyncioTestCase):
    """验证群聊回复路径骨架入口的观测行为与异常边界。"""

    async def test_skeleton_entry_completes_without_side_effects(self) -> None:
        reply_input = GroupChatReplyInput(
            ai_visible_text="[发送者: Alice(ID:1)]: 正文",
            platform_name="test",
            group_id="group-1",
            sender_id="sender-1",
            self_id="bot-1",
            message_id="native|test|1001",
        )

        # 骨架阶段固定返回 None；等待完成本身即说明接线没有引入未预期异常。
        self.assertIsNone(
            await run_group_chat_reply(reply_input, config=GroupChatConfig())
        )

    async def test_skeleton_entry_survives_broken_logger(self) -> None:
        reply_input = GroupChatReplyInput(
            ai_visible_text="文本",
            platform_name="test",
            group_id="group-1",
            sender_id="sender-1",
            self_id="bot-1",
            message_id="native|test|1001",
        )

        # 详细日志开关打开后，日志后端写入失败也不能让回复路径抛异常。
        configure_logging(detail_enabled=True, logger=None)
        self.addCleanup(configure_logging, detail_enabled=False, logger=None)
        self.assertIsNone(
            await run_group_chat_reply(
                reply_input,
                config=GroupChatConfig(),
                logger=_RaisingLogger(),
            )
        )


class ReplyDispatchTests(unittest.IsolatedAsyncioTestCase):
    """验证 reply_pipeline 把 ready 消息派发到群聊回复路径的接线关系。"""

    async def test_ready_message_is_dispatched_with_flattened_input(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="[发送者: Alice(ID:1)]: 解析后的正文"),
        ), patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_group_chat_reply",
            new=AsyncMock(return_value=None),
        ) as reply_service:
            result = await run_reply_pipeline(
                event,
                config=GroupChatConfig(),
                sender_id="sender-1",
                self_id="bot-1",
            )

        reply_service.assert_awaited_once()
        reply_input = reply_service.await_args.args[0]
        self.assertIsInstance(reply_input, GroupChatReplyInput)
        # 回复路径收到的正是"AI 实际看到的完整形式"，且携带一次性会话上下文。
        self.assertEqual(
            reply_input.ai_visible_text,
            "[发送者: Alice(ID:1)]: 解析后的正文",
        )
        self.assertEqual(reply_input.group_id, "group-1")
        self.assertEqual(reply_input.sender_id, "sender-1")
        self.assertEqual(reply_input.self_id, "bot-1")
        # 派发后的管线结果本身不受影响，观测标记明确"已进入回复路径"。
        self.assertTrue(result.ready_for_reply)
        self.assertTrue(event.extras["_chat_plus_reply_dispatched"])

    async def test_blacklisted_message_never_enters_reply_path(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_group_chat_reply",
            new=AsyncMock(side_effect=AssertionError("blacklisted message was dispatched")),
        ) as reply_service:
            result = await run_reply_pipeline(
                event,
                config=GroupChatConfig(
                    enable_user_blacklist=True,
                    blacklist_user_ids=("sender-1",),
                ),
                sender_id="sender-1",
            )

        reply_service.assert_not_awaited()
        self.assertFalse(result.ready_for_reply)
        self.assertNotIn("_chat_plus_reply_dispatched", event.extras)

    async def test_parsing_failure_never_enters_reply_path(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(side_effect=RuntimeError("unexpected parser failure")),
        ), patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_group_chat_reply",
            new=AsyncMock(side_effect=AssertionError("failed parse was dispatched")),
        ) as reply_service:
            result = await run_reply_pipeline(event, config=GroupChatConfig())

        reply_service.assert_not_awaited()
        self.assertFalse(result.ready_for_reply)
        self.assertNotIn("_chat_plus_reply_dispatched", event.extras)

    async def test_reply_path_exception_preserves_completed_result(self) -> None:
        event = _Event()
        with patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_message_parsing_pipeline",
            new=AsyncMock(return_value="解析已完成的正文"),
        ), patch(
            f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_group_chat_reply",
            new=AsyncMock(side_effect=RuntimeError("reply stage exploded")),
        ):
            result = await run_reply_pipeline(
                event,
                config=GroupChatConfig(),
                logger=_RaisingLogger(),
            )

        # 回复路径内部的异常不能反向丢弃已完成的解析结果；观测标记说明本次回复被跳过。
        self.assertTrue(result.accepted)
        self.assertTrue(result.ready_for_reply)
        self.assertEqual(result.parsed_text, "解析已完成的正文")
        self.assertTrue(event.extras["_chat_plus_reply_dispatched"])
        self.assertTrue(event.extras["_chat_plus_reply_stage_failed"])


if __name__ == "__main__":
    unittest.main()
