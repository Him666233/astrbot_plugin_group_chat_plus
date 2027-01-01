"""验证群身份补全的公开接口优先级、缓存预算与平台备用边界。

OneBot 可调用 action 时只查询精确群信息，失败或预算耗尽不绕到可能附带成员查询的
get_group；其他平台及缺少 action 的旧事件仍保留受超时保护的兼容读取路径。
"""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from . import PLUGIN_PACKAGE
from ..common.parsers.identity_parser import resolve_group_info


class _Event:
    """同时提供平台标记、已知群 ID 和可计数的旧群对象读取入口。"""

    def __init__(self, platform: str = "aiocqhttp") -> None:
        self.platform = platform
        self.group_calls = 0
        self.bot = SimpleNamespace(api=SimpleNamespace(call_action=None))

    def get_platform_name(self) -> str:
        return self.platform

    def get_group_id(self) -> str:
        return "100"

    def get_self_id(self) -> str:
        return "900"

    async def get_group(self):
        self.group_calls += 1
        return SimpleNamespace(group_name="兼容回退群", group_id="100")


class IdentityApiFallbackTests(unittest.IsolatedAsyncioTestCase):
    """独立验证每条群信息来源，只补缺失字段，并禁止跨群复用名称。"""

    async def test_onebot_uses_public_group_info_and_preserves_id(self) -> None:
        """OneBot 通过公开 action 查询群名，标准参数使用整数群 ID，旧 getter 不运行。"""
        event = _Event()
        calls: list[tuple[str, dict[str, object]]] = []

        async def call_action(action: str, **params: object):
            calls.append((action, params))
            return {"status": "ok", "data": {"group_id": 100, "group_name": "公开群"}}

        event.bot.api.call_action = call_action
        info = await resolve_group_info(
            event=event,
            parse_context={},
        )

        self.assertEqual(info.group_name, "公开群")
        self.assertEqual(info.group_id, "100")
        self.assertEqual([name for name, _ in calls], ["get_group_info"])
        self.assertEqual(event.group_calls, 0)
        self.assertEqual(calls[0][1]["group_id"], 100)

    async def test_group_info_cache_avoids_duplicate_public_calls(self) -> None:
        """同一解析上下文重复读取群信息时复用缓存，不再次查询平台或调用旧入口。"""
        event = _Event()
        calls = 0

        async def call_action(action: str, **params: object):
            nonlocal calls
            calls += 1
            return {"data": {"group_id": "100", "group_name": "缓存群"}}

        context: dict[str, object] = {}
        first = await resolve_group_info(event=event, call_action=call_action, parse_context=context)
        second = await resolve_group_info(event=event, call_action=call_action, parse_context=context)

        self.assertEqual(first, second)
        self.assertEqual(calls, 1)
        self.assertEqual(event.group_calls, 0)

    async def test_budget_exhaustion_does_not_bypass_to_get_group(self) -> None:
        """30 次额度耗尽后保留已知群 ID 与空群名，不能通过 get_group 绕过预算。"""
        event = _Event()
        calls = 0

        async def call_action(action: str, **params: object):
            nonlocal calls
            calls += 1
            return {"data": {"group_name": "不应出现"}}

        context: dict[str, object] = {"api_call_count": 30}
        info = await resolve_group_info(event=event, call_action=call_action, parse_context=context)

        self.assertEqual(info.group_name, "")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(calls, 0)
        self.assertEqual(event.group_calls, 0)

    async def test_public_failure_preserves_known_fields_without_internal_retry(self) -> None:
        """公开查询返回失败时保留已知 ID，不调用可能隐含成员列表查询的群对象接口。"""
        event = _Event()

        async def call_action(action: str, **params: object):
            return {"status": "failed", "retcode": 100}

        info = await resolve_group_info(
            event=event,
            group_id="100",
            call_action=call_action,
            parse_context={},
        )

        self.assertEqual(info.group_name, "")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(event.group_calls, 0)

    async def test_local_name_is_preserved_when_id_sources_fail(self) -> None:
        """群 ID 无法读取时仍保留本地可读群名，也不发送缺少目标 ID 的平台查询。"""
        class PartialEvent(_Event):
            def get_group_id(self) -> str:
                raise RuntimeError("group ID unavailable")

        event = PartialEvent()
        event.message_obj = SimpleNamespace(group={"group_name": "已有群名"})
        calls = 0

        async def call_action(action: str, **params: object):
            nonlocal calls
            calls += 1
            return None

        info = await resolve_group_info(event=event, call_action=call_action)

        self.assertEqual(info.group_name, "已有群名")
        self.assertEqual(info.group_id, "")
        self.assertEqual(calls, 0)
        self.assertEqual(event.group_calls, 0)

    async def test_complete_local_fields_do_not_query_any_api(self) -> None:
        """本地群名和群 ID 都已齐全时，直接交付，任何补充查询都视为错误。"""
        event = _Event()
        event.message_obj = SimpleNamespace(group={"group_name": "本地群名", "group_id": "100"})

        async def call_action(action: str, **params: object):
            raise AssertionError("complete local metadata needs no API")

        info = await resolve_group_info(event=event, call_action=call_action)

        self.assertEqual(info.group_name, "本地群名")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(event.group_calls, 0)

    async def test_other_platform_keeps_get_group_fallback(self) -> None:
        """非 OneBot 平台继续通过公开事件群对象补全，不套用 OneBot action 名。"""
        event = _Event(platform="telegram")

        async def call_action(action: str, **params: object):
            raise AssertionError("non-OneBot event must not use get_group_info")

        info = await resolve_group_info(event=event, call_action=call_action)

        self.assertEqual(info.group_name, "兼容回退群")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(event.group_calls, 1)

    async def test_other_platform_timeout_preserves_id(self) -> None:
        """旧群对象读取超时后取消协程，并保留此前已经确定的群 ID。"""
        class SlowEvent(_Event):
            async def get_group(self):
                self.group_calls += 1
                try:
                    await asyncio.sleep(10)
                finally:
                    self.cancelled = True

        event = SlowEvent(platform="telegram")
        with patch(f"{PLUGIN_PACKAGE}.common.parsers.identity_parser.API_TIMEOUT_SECONDS", 0.001):
            info = await resolve_group_info(event=event)

        self.assertEqual(info.group_name, "")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(event.group_calls, 1)
        self.assertTrue(event.cancelled)

    async def test_onebot_without_action_keeps_legacy_event_fallback(self) -> None:
        """旧 OneBot 事件没有任何可调用 action 时，仍可使用事件自带的群信息读取能力。"""
        event = _Event()

        info = await resolve_group_info(event=event)

        self.assertEqual(info.group_name, "兼容回退群")
        self.assertEqual(info.group_id, "100")
        self.assertEqual(event.group_calls, 1)

    async def test_explicit_historical_group_uses_its_own_public_lookup(self) -> None:
        """显式历史群与当前群不同，必须按历史群 ID 查询，不能继承当前事件的群名。"""
        event = _Event()
        event.message_obj = SimpleNamespace(group=SimpleNamespace(group_id="100", group_name="current"))
        calls = []

        async def call_action(action, **params):
            calls.append((action, params))
            return {"group_id": 200, "group_name": "historical"}

        info = await resolve_group_info(event=event, group_id="200", call_action=call_action)
        self.assertEqual((info.group_id, info.group_name), ("200", "historical"))
        self.assertEqual(calls[0][1]["group_id"], 200)
        self.assertEqual(event.group_calls, 0)

    async def test_explicit_historical_group_never_reuses_current_group_name(self) -> None:
        """历史群查询失败时只留下历史群 ID，各平台都不能借当前群名制造错误归属。"""
        for platform in ("aiocqhttp", "telegram"):
            event = _Event(platform=platform)
            event.message_obj = SimpleNamespace(group=SimpleNamespace(group_id="100", group_name="current"))

            async def call_action(action, **params):
                return {"status": "failed"}

            info = await resolve_group_info(event=event, group_id="200", call_action=call_action)
            self.assertEqual((info.group_id, info.group_name), ("200", ""))


if __name__ == "__main__":
    unittest.main()
