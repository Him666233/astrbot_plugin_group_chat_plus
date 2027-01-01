"""双阶段模型、原生工具、人格变化和按整批压缩的离线验收。"""

import json
from unittest.mock import AsyncMock, patch

from ..common.platform.llm_client import calls_of
from .reply_harness import Event, ReplyCase, answer, names, payload, send


def grade(value, note, token, think=""):
    return answer(
        ("adjust_weight", {"message_no": 1, "weight": value}),
        ("set_advice", {"message_no": 1, "suggestion": note}),
        think=think,
        token=token,
    )


class AgentTests(ReplyCase):
    async def test_two_agents_last_valid_edit_wins_and_tool_pairs_are_in_order(self):
        self.configure(ai1={"enabled": True})
        self.ctx.plan = [
            grade(3, "第一次建议", "first", "仅下一步保留的协议片段"),
            grade(85, "最后建议", "second"),
            grade(True, "", "bad"),
            answer(text="分析文字"),
            send("对外答复", text="模型说明"),
            answer(text="结束"),
        ]
        self.assertEqual(await self.run_event(Event("哪一天？")), "对外答复")
        first, second, _, last, writer, stopped = self.ctx.calls
        self.assertEqual(names(first), ["adjust_weight", "set_advice"])
        self.assertEqual(names(writer), ["send_text"])
        self.assertEqual(first["system_prompt"], second["system_prompt"])
        self.assertEqual(first["contexts"][0], last["contexts"][0])
        self.assertNotIn("分析建议_仅作参考", payload(first))
        self.assertEqual(
            payload(writer)["分析建议_仅作参考"], {"修正分数": {"1": 85}, "建议中心": 1, "建议": "最后建议"}
        )
        pair = second["contexts"]
        self.assertEqual([m.role for m in pair], ["user", "assistant", "tool", "tool"])
        self.assertEqual(pair[1].content[0].encrypted, "sig")
        self.assertEqual(pair[1].content[0].think, "仅下一步保留的协议片段")
        self.assertEqual([m.tool_call_id for m in pair[2:]], ["first-0", "first-1"])
        self.assertIn("本轮提醒", json.loads(pair[-1].content))
        self.assertEqual(stopped["contexts"][-1].tool_call_id, "act-0")
        self.assertNotIn("仅下一步", str(writer))
        self.assertNotIn("模型说明", str(self.recent()))
        self.assertNotIn("最后建议", str(self.recent()))

    async def test_static_chinese_json_appears_before_dynamic_material(self):
        self.configure(ai2={"instructions": "简明扼要"})
        self.ctx.plan = [send(), answer(), send(), answer()]
        await self.run_event(Event("上一轮"))
        await self.run_event(Event("只出现一次的最新内容"))
        before, current = self.ctx.calls[0], self.ctx.calls[2]
        self.assertEqual(before["system_prompt"], current["system_prompt"])
        self.assertIn("简明扼要", current["system_prompt"])
        self.assertNotIn("上一轮", current["system_prompt"])
        self.assertEqual(
            list(payload(current)),
            ["往轮已公开回复大块", "本会话原始小块", "本轮可选消息", "机器人账号", "分析建议_仅作参考"],
        )
        self.assertEqual(str(payload(current)).count("只出现一次的最新内容"), 1)

    async def test_provider_name_ids_can_be_reused_across_steps_with_real_call_budget(self):
        self.configure(ai1={"enabled": True, "max_calls": 4})
        values = [grade(i, f"改为{i}", "unused") for i in (20, 80, 30)]
        for response in values:
            response.tools_call_ids = list(response.tools_call_name)
            response.role = "tool"
        self.ctx.plan = [*values, answer()]
        await self.run_event(Event())
        current = payload(self.ctx.calls[-1])["分析建议_仅作参考"]
        self.assertEqual(current["修正分数"], {"1": 80})
        self.assertEqual(current["建议"], "改为80")

    async def test_model_text_without_send_is_always_silence(self):
        self.ctx.plan = [answer(text='{"send_text":{"message_no":1,"text":"不发"}}', think="非工具")]
        event = Event()
        self.assertIsNone(await self.run_event(event))
        self.assertTrue(event.call_llm and event.stopped)
        self.assertFalse(self.recent())
        self.assertFalse(self.ctx.pairs)

    async def test_invalid_mixed_repeated_and_injected_sends(self):
        self.ctx.plan = [
            answer(("send_text", {"text": "坏", "message_no": True})),
            send("<think>内容</think>", token="bad"),
            answer(("send_text", {"text": "混合", "message_no": 1}), ("look", {}), token="mix"),
            send("合法", token="ok"),
            send("重复", token="again"),
            answer(),
        ]
        self.assertEqual(await self.run_event(Event()), "合法")
        self.assertEqual(len(self.ctx.pairs), 1)
        self.assertIn("不得重复发送", self.ctx.calls[-1]["contexts"][-1].content)

    def test_invalid_arguments_reject_whole_batch_before_any_call(self):
        for value in (float("inf"), float("nan"), {1: 2}, ("not", "a", "list")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                calls_of(answer(("query", {"value": 1}), ("query", {"value": value})))

    async def test_call_ids_and_budget(self):
        invalid = answer(("x", {}), ("y", {}))
        invalid.tools_call_ids = ["same", "same"]
        with self.assertRaises(ValueError):
            calls_of(invalid)
        self.ctx.plan = [send("先提议"), send("重复调用号")]
        self.assertIsNone(await self.run_event(Event()))
        self.assertFalse(self.recent())
        self.configure(ai2={"max_steps": 1})
        self.ctx.plan = [send("最后一步")]
        self.assertEqual(await self.run_event(Event()), "最后一步")
        self.assertEqual(len(self.ctx.calls), 3)

    async def test_session_profile_is_reloaded_and_explicit_model_wins(self):
        await self.run_event(Event())
        self.ctx.current = "另一人格"
        self.ctx.provider = "切换后的模型"
        await self.run_event(Event())
        self.assertIn("使用本群", self.ctx.calls[0]["system_prompt"])
        self.assertIn("使用另一人格", self.ctx.calls[1]["system_prompt"])
        self.assertEqual(self.ctx.calls[1]["chat_provider_id"], "切换后的模型")
        self.assertEqual(set(scope for _, scope in self.ctx.lookups), {self.source.unified_msg_origin})
        self.configure(
            ai1={"provider_id": "分析模型", "persona_mode": "none"},
            ai2={"provider_id": "回复模型", "persona_mode": "named", "persona_name": "本群"},
        )
        await self.run_event(Event())
        previous, writer = self.ctx.calls[-2:]
        self.assertEqual(previous["chat_provider_id"], "分析模型")
        self.assertEqual(writer["chat_provider_id"], "回复模型")
        self.assertNotIn("使用", json.loads(previous["system_prompt"])["优先级3_人格"]["说明"])
        self.assertIn("使用本群", writer["system_prompt"])

    async def test_change_in_flight_invalidates_decision_before_tool_execution(self):
        async def switch(kw):
            self.ctx.current = "另一人格"
            return send()

        self.ctx.plan = [switch]
        self.assertIsNone(await self.run_event(Event()))
        self.assertFalse(self.recent() or self.ctx.pairs)
        self.configure(ai2={"persona_mode": "named", "persona_name": "不存在"})
        self.assertIsNone(await self.run_event(Event()))
        self.assertEqual(len(self.ctx.calls), 1)

    async def test_compression_zero_preserves_authoritative_state_and_protected_material(self):
        self.configure(
            ai1={"enabled": True},
            compression={
                "threshold_chars": 256,
                "keep_recent": 0,
                "prompt": "自定义摘要任务",
                "provider_id": "摘要模型",
            },
        )
        self.ctx.plan = [
            grade(77, "保留建议", "one", "推理片段" * 200),
            answer(text="已核实"),
            answer(),
            send("答复", think="协议片段" * 200),
            answer(text="已经提交答复"),
            answer(),
        ]
        self.assertEqual(await self.run_event(Event("不可压缩的原始群消息")), "答复")
        first, summary, next_step, writer, writer_summary, done = self.ctx.calls
        for compacted in (summary, writer_summary):
            self.assertIsNone(compacted["tools"])
            self.assertEqual(compacted["chat_provider_id"], "摘要模型")
            self.assertIn("自定义摘要任务", compacted["system_prompt"])
            for secret in ("使用本群", "推理片段", "协议片段", "不可压缩的原始群消息"):
                self.assertNotIn(secret, str(compacted))
        self.assertEqual(first["contexts"][0], next_step["contexts"][0])
        self.assertEqual([m.role for m in next_step["contexts"]], ["user", "user"])
        self.assertIn("保留建议", next_step["contexts"][1].content[0].text)
        self.assertIn("保留建议", str(payload(writer)))
        self.assertEqual(writer["contexts"][0], done["contexts"][0])
        status = json.loads(done["contexts"][1].content[0].text)
        self.assertTrue(status["当前已确认操作"]["发言已提交"])
        self.assertEqual(status["较早工具过程摘要_仅供参考"], "已经提交答复")

    async def test_compression_retains_complete_recent_group_and_pairing(self):
        self.configure(ai1={"enabled": True}, compression={"threshold_chars": 256, "keep_recent": 1})
        self.ctx.plan = [
            grade(1, "一", "first", "片段甲" * 150),
            grade(98, "二", "recent", "片段乙" * 120),
            answer(text="先做了第一次判断"),
            answer(),
            answer(),
        ]
        await self.run_event(Event())
        recent = self.ctx.calls[3]["contexts"]
        self.assertEqual([m.role for m in recent], ["user", "user", "assistant", "tool", "tool"])
        self.assertEqual(recent[2].content[0].think, "片段乙" * 120)
        self.assertEqual([m.tool_call_id for m in recent[3:]], ["recent-0", "recent-1"])
        self.assertNotIn("片段甲", str(recent))
        self.assertNotIn("recent-0", str(self.ctx.calls[2]))

    async def test_failed_summary_leaves_all_raw_groups_and_no_extra_retry(self):
        self.configure(compression={"threshold_chars": 256, "keep_recent": 0})
        self.ctx.plan = [send(think="分组" * 300), RuntimeError("摘要错误"), answer()]
        self.assertEqual(await self.run_event(Event()), "答复")
        self.assertEqual([m.role for m in self.ctx.calls[2]["contexts"]], ["user", "assistant", "tool"])
        self.assertEqual(len(self.ctx.calls), 3)

    async def test_hard_budget_does_not_split_or_reach_model(self):
        self.configure(reply={"enabled": True, "max_context_chars": 4096})
        self.assertIsNone(await self.run_event(Event("必要内容" * 1200)))
        self.assertFalse(self.ctx.calls)
        self.assertEqual(self.repo.count("group", self.source.unified_msg_origin), 1)

    async def test_failed_analysis_degrades_reply_failure_stops_and_logs_are_redacted(self):
        self.configure(detail=True, ai1={"enabled": True})
        self.ctx.plan = [RuntimeError("模型私密错误"), send("公开答复"), answer()]
        with self.assertLogs(self.logger, level="DEBUG") as log:
            self.assertEqual(await self.run_event(Event("问题原文")), "公开答复")
        self.assertFalse(any(r.levelname == "DEBUG" for r in log.records))
        for item in ("模型私密错误", "问题原文", "公开答复"):
            self.assertNotIn(item, str(log.output))
        self.assertIn("已轮到本条", str(log.output))
        self.assertIn("AI1 降级", str(log.output))
        self.configure(detail=False)
        self.ctx.plan = [RuntimeError("失败原文")]
        with self.assertLogs(self.logger, level="INFO") as log:
            self.assertIsNone(await self.run_event(Event("第二条")))
        self.assertNotIn("已轮到本条", str(log.output))
        self.assertNotIn("失败原文", str(log.output))
        self.assertEqual(len(self.ctx.pairs), 1)

    async def test_platform_pair_only_on_same_or_confirmed_empty_selection(self):
        self.ctx.current_cid = None
        self.ctx.plan = [send(), answer(), send(), answer(), send(), answer()]
        self.assertEqual(await self.run_event(Event()), "答复")
        self.assertEqual(self.ctx.created, [self.source.unified_msg_origin])
        event = Event()
        await self.start(event)
        self.ctx.current_cid = "被切换"
        self.assertEqual(await self.deliver(event), "答复")
        self.assertEqual(len(self.ctx.pairs), 1)
        with patch.object(self.ctx, "get_curr_conversation_id", AsyncMock(side_effect=RuntimeError)):
            self.assertEqual(await self.run_event(Event()), "答复")
        self.assertEqual(len(self.ctx.pairs), 1)
        self.assertEqual(len(self.ctx.created), 1)
        self.assertEqual(len(self.recent()), 3)
