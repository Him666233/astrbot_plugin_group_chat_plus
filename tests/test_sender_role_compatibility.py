"""锁定 AstrBot 全局管理员权限与平台群角色之间的边界。

AstrBot 4.30.4 的事件角色仍默认为 role=member，框架管理员可被标为 admin。这两个值
都不是 QQ 群角色。只有调用方确认的群成员资料或受共享预算控制的成员 API 能提供
群身份，失败时保留未知，不能把昵称、正文或已完成的解析一起丢弃。
"""

from __future__ import annotations

from types import SimpleNamespace
import unittest

from ..common.models.config import MessageParsingConfig
from ..common.parsers.current_message_orchestrator import (
    build_current_message_parsing_options,
    parse_current_message,
)
from ..common.parsers.sender_parser import resolve_sender_info
from ..group_chat.pipeline.prepend_message_metadata import build_message_metadata_prefix


def _event(global_role: str = "member", call_action=None):
    """公开 getter 提供发送者与群上下文，role 专门模拟 AstrBot 的全局权限字段。"""
    chain = [{"type": "text", "data": {"text": "保留正文"}}]
    return SimpleNamespace(
        role=global_role,
        bot=SimpleNamespace(api=SimpleNamespace(call_action=call_action)),
        message_obj=SimpleNamespace(message=chain, raw_message={"message": chain}),
        get_messages=lambda: chain,
        get_platform_name=lambda: "aiocqhttp",
        get_sender_name=lambda: "当前发送者",
        get_sender_id=lambda: "444",
        get_group_id=lambda: "777",
        get_self_id=lambda: "999",
    )


def _config(enabled: bool = True) -> MessageParsingConfig:
    return MessageParsingConfig(
        include_sender=True,
        include_timestamp=False,
        include_environment=False,
        include_group_role=enabled,
    )


class SenderRoleCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    """覆盖独立读取器、实时编排和旧前缀包装器，避免兼容入口重新引入错误身份。"""

    def test_event_global_role_never_becomes_group_role(self) -> None:
        """平台管理员与普通框架用户都不能被直接判为群管理员或普通群成员。"""
        for global_role in ("admin", "member"):
            with self.subTest(global_role=global_role):
                info = resolve_sender_info(event=_event(global_role))
                self.assertEqual(info.name, "当前发送者")
                self.assertEqual(info.user_id, "444")
                self.assertEqual(info.group_role, "")

    def test_confirmed_sender_data_keeps_priority_over_global_permission(self) -> None:
        """调用方已确认归属的群成员字典仍可提供群角色，缺少名称和 ID 则逐字段回退。"""
        info = resolve_sender_info(
            event=_event("admin"),
            data={"sender": {"role": "member"}},
        )
        self.assertEqual(info.name, "当前发送者")
        self.assertEqual(info.user_id, "444")
        self.assertEqual(info.group_role, "普通群成员")
        explicit = resolve_sender_info(
            event=_event("member"),
            data={"group_role": "owner", "sender": {"role": "member"}},
        )
        self.assertEqual(explicit.group_role, "群主")

    async def test_group_member_api_supplies_actual_role_despite_global_permission(self) -> None:
        """框架默认 member 不再阻止查询群主，框架 admin 也可以在群里只是普通成员。"""
        for global_role, actual_role, label in (
            ("member", "owner", "群主"),
            ("admin", "member", "普通群成员"),
        ):
            with self.subTest(global_role=global_role, actual_role=actual_role):
                calls = []

                async def call_action(action, **params):
                    calls.append((action, params))
                    return {"data": {"user_id": 444, "role": actual_role}}

                event = _event(global_role, call_action)
                context = {}
                result = await parse_current_message(
                    event.get_messages(),
                    event=event,
                    parse_context=context,
                    options=build_current_message_parsing_options(_config()),
                )
                self.assertIn(f"当前发送者(ID:444)[{label}]", result.text)
                self.assertIn("保留正文", result.text)
                self.assertEqual([name for name, _ in calls], ["get_group_member_info"])
                self.assertEqual(calls[0][1]["group_id"], 777)
                self.assertEqual(calls[0][1]["user_id"], 444)
                self.assertEqual(context["api_call_count"], 1)

    async def test_missing_or_failed_api_keeps_group_role_unknown(self) -> None:
        """无接口或成员接口失败都保留发送者与正文，不能回退到全局管理员标签。"""
        async def failed_action(action, **params):
            raise RuntimeError("member information unavailable")

        for action in (None, failed_action):
            with self.subTest(has_api=action is not None):
                event = _event("admin", action)
                result = await parse_current_message(
                    event.get_messages(),
                    event=event,
                    options=build_current_message_parsing_options(_config()),
                )
                self.assertIn("当前发送者(ID:444):", result.text)
                self.assertIn("保留正文", result.text)
                self.assertNotIn("[管理员]", result.text)

    async def test_current_role_lookup_obeys_shared_hard_limit(self) -> None:
        """正文阶段已消耗 30 次平台额度时，前缀不能额外查询或用框架默认 member 冒充。"""
        calls = []

        async def call_action(action, **params):
            calls.append(action)
            return {"data": {"role": "owner"}}

        event = _event("member", call_action)
        context = {"api_call_count": 30}
        result = await parse_current_message(
            event.get_messages(),
            event=event,
            parse_context=context,
            options=build_current_message_parsing_options(_config()),
        )
        self.assertIn("当前发送者(ID:444):", result.text)
        self.assertNotIn("[普通群成员]", result.text)
        self.assertEqual(calls, [])
        self.assertEqual(context["api_call_count"], 30)

    async def test_legacy_prefix_keeps_role_switch_and_unknown_role_boundary(self) -> None:
        """旧前缀接口在关闭开关及没有成员 API 时，也不能泄漏 AstrBot 全局权限。"""
        calls = []

        async def call_action(action, **params):
            calls.append(action)
            return {"data": {"role": "owner"}}

        hidden = await build_message_metadata_prefix(
            _event("admin", call_action), config=_config(False)
        )
        unknown = await build_message_metadata_prefix(_event("admin"), config=_config())
        self.assertEqual(hidden, "当前发送者(ID:444):")
        self.assertEqual(unknown, hidden)
        self.assertEqual(calls, [])
