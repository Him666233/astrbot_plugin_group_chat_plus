"""验证公开 OneBot 调用约定优先，旧参数备用、跨接口降级和共享预算同时生效。

所有 action 都由本地异步替身记录，断言关注入口选择、参数类型、调用次数及超时取消；
这证明插件调用契约和冗余顺序，不代替真实 OneBot 实现的返回结构验证。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
import unittest

from ..common.parsers.forward_fetcher import fetch_forward_nodes
from ..common.parsers.platform_api import (
    call_action_safely,
    fetch_message_node_by_id,
    resolve_call_action,
)


class PlatformApiContractTests(unittest.IsolatedAsyncioTestCase):
    """将成功、失败、超时与预算耗尽分开测试，避免仅覆盖正常主路径。"""

    def test_documented_endpoint_wins_and_direct_endpoint_is_retained(self):
        """优先选择文档中的 bot.api.call_action，缺失或属性抛错才保留直接入口。"""
        async def public(action, **params):
            return "public"

        async def direct(action, **params):
            return "direct"

        bot = SimpleNamespace(api=SimpleNamespace(call_action=public), call_action=direct)
        self.assertIs(resolve_call_action(bot=bot), public)

        class BrokenApi:
            @property
            def call_action(self):
                raise RuntimeError("public endpoint unavailable")

        for api in (None, BrokenApi(), SimpleNamespace(call_action=None)):
            bot.api = api
            self.assertIs(resolve_call_action(bot=bot), direct)
        bot.call_action = None
        self.assertIsNone(resolve_call_action(bot=bot))

    async def test_get_msg_uses_documented_integer_including_negative_ids(self):
        """数字消息 ID 的首个请求使用整数 message_id，负号不能被误判为非数字。"""
        for message_id in ("123", "-123"):
            calls = []

            async def action(name, **params):
                calls.append((name, params))
                return {"message": [{"type": "text", "data": {"text": "body"}}]}

            context = {}
            result = await fetch_message_node_by_id(action, message_id, self_id="999", parse_context=context)
            self.assertIsNotNone(result)
            self.assertEqual(calls, [("get_msg", {"message_id": int(message_id), "self_id": "999"})])
            self.assertEqual(context["api_call_count"], 1)

    async def test_nonstandard_id_variant_still_works_and_is_cached(self):
        """标准参数失败后仍可到达旧 id 参数；命中结果缓存后再次查询不重新扣预算。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            if params.get("id") == "123":
                return {"message": "legacy body"}
            return {"status": "failed", "retcode": 1}

        context = {}
        first = await fetch_message_node_by_id(action, "123", parse_context=context)
        second = await fetch_message_node_by_id(action, "123", parse_context=context)
        self.assertEqual(first["message"], "legacy body")
        self.assertIs(first, second)
        self.assertEqual(len(calls), 3)
        self.assertEqual(context["api_call_count"], 3)

    async def test_forward_standard_id_precedes_alias(self):
        """Forward 首选字符串 id，成功后不再尝试别名，也不触发单消息备用查询。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"message": [{"type": "node", "data": {"content": "forward body"}}]}

        context = {}
        result = await fetch_forward_nodes(action, "resource", self_id="999", parse_context=context)
        self.assertIsNotNone(result)
        self.assertEqual(calls, [("get_forward_msg", {"id": "resource", "self_id": "999"})])
        self.assertEqual(context["api_call_count"], 1)

    async def test_forward_can_still_fall_back_to_single_message(self):
        """Forward 参数变体都失败后继续用 get_msg，证明第二层接口备用仍可到达。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            if name == "get_msg":
                return {"message": "single message body"}
            return {"status": "failed"}

        context = {}
        result = await fetch_forward_nodes(action, "resource", parse_context=context)
        self.assertEqual(result[0]["message"], "single message body")
        self.assertEqual([name for name, _ in calls], ["get_forward_msg", "get_forward_msg", "get_msg"])
        self.assertEqual(context["api_call_count"], 3)

    async def test_failed_variants_and_second_level_fallback_share_limit(self):
        """只余一次额度时，各参数重试和后续 get_msg 必须共用 30 次上限并及时停止。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"status": "failed", "retcode": 1}

        context = {"api_call_count": 29}
        self.assertIsNone(await fetch_forward_nodes(action, "123", parse_context=context))
        self.assertIsNone(await fetch_message_node_by_id(action, "456", parse_context=context))
        self.assertEqual(calls, [("get_forward_msg", {"id": "123"})])
        self.assertEqual(context["api_call_count"], 30)

    async def test_timeout_returns_none_and_cancels_pending_request(self):
        """平台调用超时后降为空结果，并取消未完成协程，避免后台请求继续占用资源。"""
        cancelled = []

        async def action(name, **params):
            try:
                await asyncio.sleep(10)
            finally:
                cancelled.append(True)

        self.assertIsNone(await call_action_safely(action, "get_msg", timeout=0.001))
        self.assertEqual(cancelled, [True])
