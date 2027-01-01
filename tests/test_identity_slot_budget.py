"""身份槽位补齐也必须遵守整条消息的 API 预算、账号路由与失败回退。

这里从真实槽位入口传入运行时，不替换身份构建函数；通过平台异步替身记录实际请求，
验证同一消息内群资料、登录资料和成员角色不会各自新建预算或混用机器人账号。
"""

from __future__ import annotations

from types import SimpleNamespace
import unittest

from ..common.parsers.identity_parser import build_current_identity, resolve_self_name
from ..common.parsers.identity_slot_parser import (
    replace_current_sender_identity_slot,
    replace_self_environment_identity_slot,
)
from ..common.parsers.parser_runtime import build_parser_runtime
from ..common.parsers.text_segment import extract_text_segment


class _Event:
    """仅提供 AstrBot 公开取值方法，不自带群名、机器人昵称或成员角色。"""

    def __init__(self, action) -> None:
        self.bot = SimpleNamespace(api=SimpleNamespace(call_action=action))
        self.message_obj = SimpleNamespace(raw_message={})
        self.group_calls = 0

    def get_platform_name(self):
        return "aiocqhttp"

    def get_group_id(self):
        return "100"

    def get_self_id(self):
        return "900"

    def get_sender_id(self):
        return "200"

    def get_sender_name(self):
        return "发送者"

    async def get_group(self):
        self.group_calls += 1
        return SimpleNamespace(group_name="不应绕过预算的群", group_id="100")


class IdentitySlotBudgetTests(unittest.IsolatedAsyncioTestCase):
    """覆盖额度耗尽、缓存复用、入口优先级、账号隔离和错误载荷等实际故障。"""

    async def test_both_slots_stop_network_at_shared_limit(self):
        """正文已用完 30 次预算时两个身份槽位保留已知 ID，不再补查任何资料。"""
        for replace_slot in (
            replace_current_sender_identity_slot,
            replace_self_environment_identity_slot,
        ):
            with self.subTest(slot=replace_slot.__name__):
                calls = []

                async def action(name, **params):
                    calls.append((name, params))
                    return {"nickname": "越限资料", "group_name": "越限群", "role": "admin"}

                context = {"api_call_count": 30}
                event = _Event(action)
                runtime = build_parser_runtime(event=event, parse_context=context)
                chain = [None]
                await replace_slot(chain, 0, runtime)

                self.assertEqual(calls, [])
                self.assertEqual(context["api_call_count"], 30)
                self.assertEqual(event.group_calls, 0)
                self.assertIn("100", extract_text_segment(chain[0]))
                self.assertNotIn("越限", extract_text_segment(chain[0]))

    async def test_repeated_slots_share_group_member_and_login_caches(self):
        """同一链中多次出现身份槽位时，每个目标仅补查一次，群资料在两类槽位间共享。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            if name == "get_login_info":
                return {"user_id": "900", "nickname": "机器人"}
            if name == "get_group_info":
                return {"group_id": "100", "group_name": "当前群"}
            return {"user_id": params["user_id"], "role": "admin"}

        context = {}
        runtime = build_parser_runtime(event=_Event(action), parse_context=context)
        chain = [None] * 4
        for index, replace_slot in enumerate((
            replace_current_sender_identity_slot,
            replace_self_environment_identity_slot,
            replace_current_sender_identity_slot,
            replace_self_environment_identity_slot,
        )):
            await replace_slot(chain, index, runtime)

        self.assertEqual([name for name, _ in calls], [
            "get_group_info", "get_group_member_info", "get_login_info", "get_group_member_info",
        ])
        self.assertEqual(context["api_call_count"], 4)
        self.assertTrue(all(params["self_id"] == "900" for _, params in calls))
        self.assertEqual(chain[0], chain[2])
        self.assertEqual(chain[1], chain[3])
        self.assertIn("机器人", extract_text_segment(chain[1]))

    async def test_runtime_self_identity_wins_and_routes_all_slot_queries(self):
        """上游已确认账号和名称时直接沿用，群名与角色查询也必须由同一显式账号执行。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            if name == "get_group_info":
                return {"group_name": "当前群"}
            return {"role": "admin"}

        runtime = build_parser_runtime(
            event=_Event(action), self_id="901", self_name="已确认机器人", parse_context={},
        )
        chain = [None, None]
        await replace_self_environment_identity_slot(chain, 0, runtime)
        await replace_current_sender_identity_slot(chain, 1, runtime)

        self.assertEqual([name for name, _ in calls], [
            "get_group_info", "get_group_member_info", "get_group_member_info",
        ])
        self.assertTrue(all(params["self_id"] == "901" for _, params in calls))
        self.assertEqual(calls[1][1]["user_id"], 901)
        self.assertIn("当前账号名称: 已确认机器人", extract_text_segment(chain[0]))
        self.assertIn("当前账号用户ID: 901", extract_text_segment(chain[0]))

    async def test_explicit_action_is_used_for_login_and_group_lookup(self):
        """注入的平台入口用于整个身份补齐，不能在昵称或群名分支偷偷换回 event.bot。"""
        wrong_calls = []
        calls = []

        async def wrong_action(name, **params):
            wrong_calls.append((name, params))
            return {"nickname": "错误入口", "group_name": "错误入口"}

        async def action(name, **params):
            calls.append((name, params))
            return {"nickname": "指定机器人", "group_name": "指定群", "role": "admin"}

        runtime = build_parser_runtime(event=_Event(wrong_action), call_action=action, parse_context={})
        chain = [None]
        await replace_self_environment_identity_slot(chain, 0, runtime)

        self.assertEqual(wrong_calls, [])
        self.assertEqual(len(calls), 3)
        self.assertIn("指定机器人", extract_text_segment(chain[0]))
        self.assertIn("指定群", extract_text_segment(chain[0]))

    async def test_failed_login_payload_cannot_replace_raw_name(self):
        """OneBot 明确失败但 data 里带昵称时拒绝该昵称，并继续原有 raw 名称备用。"""
        async def action(name, **params):
            return {"status": "failed", "retcode": 100, "data": {"nickname": "失败载荷"}}

        event = _Event(action)
        event.message_obj.raw_message["self_nickname"] = "原始账号名"
        self.assertEqual(await resolve_self_name(event=event), "原始账号名")

    async def test_wrong_login_account_cannot_supply_name(self):
        """响应明确属于另一个登录账号时不接受其昵称，避免多账号连接资料串线。"""
        async def action(name, **params):
            return {"user_id": "901", "nickname": "另一个账号"}

        self.assertEqual(await resolve_self_name(event=_Event(action)), "")

    async def test_login_cache_isolated_by_account_in_shared_context(self):
        """公共调用方复用上下文时，两个账号分别查询且重复查询命中各自缓存。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"data": {"user_id": params["self_id"], "nickname": "账号" + params["self_id"]}}

        context = {}
        results = []
        for self_id in ("900", "901", "900"):
            results.append(await resolve_self_name(
                call_action=action, self_id=self_id, parse_context=context,
            ))
        self.assertEqual(results, ["账号900", "账号901", "账号900"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(context["api_call_count"], 2)

    async def test_failed_login_is_cached_and_last_budget_is_not_reused(self):
        """失败昵称查询也占用最后一次额度并缓存，后续身份槽位不能再次查询或重置预算。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"status": "failed", "retcode": 1}

        context = {"api_call_count": 29}
        runtime = build_parser_runtime(event=_Event(action), parse_context=context)
        chain = [None, None]
        await replace_self_environment_identity_slot(chain, 0, runtime)
        await replace_self_environment_identity_slot(chain, 1, runtime)

        self.assertEqual(calls, [("get_login_info", {"self_id": "900"})])
        self.assertEqual(context["api_call_count"], 30)
        self.assertEqual(chain[0], chain[1])

    async def test_failed_login_cache_prevents_retry_with_budget_remaining(self):
        """尚有额度时同账号失败也不重试；业务失败、非法返回码和账号错配均不可作昵称。"""
        for response in (
            {"status": "failed", "nickname": "错误昵称"},
            {"retcode": 100, "nickname": "错误昵称"},
            {"retcode": "invalid", "nickname": "错误昵称"},
            {"user_id": "901", "nickname": "错误昵称"},
            {"self_id": "901", "nickname": "错误昵称"},
        ):
            with self.subTest(response=response):
                calls = []

                async def action(name, **params):
                    calls.append((name, params))
                    return response

                context = {}
                event = _Event(action)
                for _ in range(2):
                    self.assertEqual(await resolve_self_name(event=event, parse_context=context), "")
                self.assertEqual(len(calls), 1)
                self.assertEqual(context["api_call_count"], 1)

    async def test_known_names_and_missing_account_keep_existing_fallbacks(self):
        """显式昵称和事件昵称不耗额度；没有账号 ID 的旧 bot 调用仍可查询昵称。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"nick": "旧接口昵称"}

        event = _Event(action)
        event.get_self_name = lambda: "事件昵称"
        context = {"api_call_count": 30}
        self.assertEqual(await resolve_self_name(event=event, fallback="显式昵称", parse_context=context), "显式昵称")
        self.assertEqual(await resolve_self_name(event=event, parse_context=context), "事件昵称")
        self.assertEqual(calls, [])
        self.assertEqual(await resolve_self_name(bot=event.bot), "旧接口昵称")
        self.assertEqual(calls, [("get_login_info", {})])

    async def test_legacy_identity_builder_keeps_known_fields_at_budget_limit(self):
        """旧身份构建入口也接入共享预算，保留调用方已经提供的昵称、账号及群角色。"""
        calls = []

        async def action(name, **params):
            calls.append((name, params))
            return {"group_name": "越限群"}

        text = await build_current_identity(
            event=_Event(action), self_id="901", self_name="已确认昵称",
            group_role="admin", parse_context={"api_call_count": 30},
        )
        self.assertEqual(calls, [])
        self.assertIn("已确认昵称", text)
        self.assertIn("当前账号用户ID: 901", text)
        self.assertIn("AI在当前环境内身份: 管理员", text)

    async def test_explicit_other_account_skips_event_and_raw_names(self):
        """显式目标与事件账号冲突时，不能用事件 getter 或 raw 中的旧账号昵称补目标。"""
        for has_getter in (False, True):
            for api_succeeds in (False, True):
                with self.subTest(has_getter=has_getter, api_succeeds=api_succeeds):
                    calls = []

                    async def action(name, **params):
                        calls.append((name, params))
                        return ({"user_id": "901", "nickname": "目标账号昵称"}
                                if api_succeeds else {"status": "failed"})

                    event = _Event(action)
                    event.message_obj.raw_message["self_nickname"] = "事件账号原始昵称"
                    if has_getter:
                        event.get_self_name = lambda: "事件账号方法昵称"
                    result = await resolve_self_name(event=event, self_id="901", parse_context={})

                    self.assertEqual(result, "目标账号昵称" if api_succeeds else "")
                    self.assertEqual(calls, [("get_login_info", {"self_id": "901"})])
                    self.assertEqual(await resolve_self_name(
                        event=event, self_id="901", fallback="显式目标昵称",
                    ), "显式目标昵称")
                    self.assertEqual(len(calls), 1)

    async def test_unconfirmed_event_account_preserves_local_name_fallbacks(self):
        """事件账号 ID 不可得且没有明确冲突时，仍保留旧适配器 getter 和 raw 昵称备用。"""
        async def action(name, **params):
            return {"status": "failed"}

        event = _Event(action)
        event.get_self_id = lambda: ""
        event.message_obj.raw_message["self_nickname"] = "兼容原始昵称"
        self.assertEqual(await resolve_self_name(event=event, self_id="901"), "兼容原始昵称")
        event.get_self_name = lambda: "兼容方法昵称"
        self.assertEqual(await resolve_self_name(event=event, self_id="901"), "兼容方法昵称")


if __name__ == "__main__":
    unittest.main()
