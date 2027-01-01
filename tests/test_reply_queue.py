"""强制排队、队内历史截止、接管与平台重复交付边界。"""

import asyncio
from dataclasses import replace
from unittest.mock import patch

from .reply_harness import Event, ReplyCase, answer, payload, send, until


class SerialTests(ReplyCase):
    async def test_fifo_does_not_merge_waits_for_settlement_and_refreshes_history(self):
        events = [Event(f"问题{i}") for i in range(3)]
        self.ctx.plan = [send("答0"), answer(), send("答1"), answer(), send("答2"), answer()]
        first = await self.start(events[0])
        self.assertIsNotNone(first)
        waiting = [asyncio.create_task(self.start(e)) for e in events[1:]]
        await until(lambda: self.repo.count("group", self.source.unified_msg_origin) == 3)
        self.assertEqual(len(self.ctx.calls), 2)
        self.assertFalse(any(t.done() for t in waiting))
        entered, resume = asyncio.Event(), asyncio.Event()

        async def save_pair(**kw):
            entered.set()
            await resume.wait()
            self.ctx.pairs.append(kw)

        self.ctx.add_message_pair = save_pair
        deliver = asyncio.create_task(self.deliver(events[0], "平台"))
        async with asyncio.timeout(4):
            await entered.wait()
        self.assertEqual(len(self.ctx.calls), 2)
        self.assertFalse(any(t.done() for t in waiting))
        resume.set()
        self.assertEqual(await deliver, "平台答0")
        for i, task in enumerate(waiting, 1):
            delivery = await asyncio.wait_for(task, 4)
            self.assertIsNotNone(delivery)
            self.assertEqual(len(self.ctx.calls), 2 * i + 2)
            self.assertEqual(delivery.center.plain, f"问题{i}")
            seen = payload(self.ctx.calls[2 * i])
            self.assertEqual(len(seen["本轮可选消息"]), 1)
            self.assertEqual(len(seen["往轮已公开回复大块"]), i)
            self.assertEqual(seen["往轮已公开回复大块"][-1]["助手"]["公开回复"], f"平台答{i - 1}")
            self.assertNotIn("问题2" if i == 1 else "问题3", str(seen))
            self.assertEqual(await self.deliver(events[i], "平台"), f"平台答{i}")
        self.assertEqual(
            [pair["user_message"].content[0].text for pair in self.ctx.pairs], ["问题0", "问题1", "问题2"]
        )
        self.assertEqual(len(self.recent()), 3)

    async def test_round_timeout_does_not_overtake_a_suspended_host_send(self):
        """模型时限到了，平台仍在处理上一条。调度方无权取消宿主，也不能提前开下一轮。"""

        cfg = self.settings()
        group = cfg.group_chat
        group = replace(group, reply=replace(group.reply, round_timeout_seconds=0.5))
        self.receiver.update_config(replace(cfg, group_chat=group))
        first, second = Event("慢发送"), Event("接着问")
        self.ctx.plan = [send(), answer(), send("第二个回答"), answer()]
        delivery = await self.start(first)
        async with self.receiver.platform_dispatch(first) as result:
            self.assertIsNotNone(result)
            await until(lambda: delivery.closed and not self.receiver._sessions.busy)
            room = self.receiver._sessions._rooms[self.source]
            self.assertTrue(room.delivering)
            queued = asyncio.create_task(self.run_event(second))
            await until(lambda: room.lock.locked())
            self.assertEqual(self.repo.count("group", self.source.unified_msg_origin), 2)
            self.assertEqual(len(self.ctx.calls), 2)
            self.assertFalse(queued.done())
        self.assertEqual(await asyncio.wait_for(queued, 3), "第二个回答")
        self.assertEqual(len(self.recent()), 1)
        self.assertFalse(delivery.completed.result())

    async def test_confirmed_reply_still_waits_for_later_host_callbacks(self):
        first = Event("答复成功")
        self.ctx.plan = [send(), answer(), send("下一条"), answer()]
        pending = await self.start(first)
        async with self.receiver.platform_dispatch(first) as result:
            first.result = result
            first._has_send_oper = True
            await self.receiver.after_delivery(first)
            self.assertTrue(pending.completed.result())
            await until(lambda: not self.receiver._sessions.busy)
            self.configure()
            room = self.receiver._sessions._rooms[self.source]
            queued = asyncio.create_task(self.run_event(Event("下一问")))
            await until(lambda: room.lock.locked())
            self.assertTrue(room.delivering)
            self.assertEqual(len(self.ctx.calls), 2)
        self.assertEqual(await asyncio.wait_for(queued, 3), "下一条")

    async def test_exit_without_receipt_frees_queue_without_duplicate_dispatch(self):
        first = Event()
        self.ctx.plan = [send(), answer(), send("可继续"), answer()]
        pending = await self.start(first)
        async with self.receiver.platform_dispatch(first) as result:
            self.assertIsNotNone(result)
            first.should_call_llm(False)
            async with self.receiver.platform_dispatch(first) as duplicate:
                self.assertIsNone(duplicate)
            self.assertTrue(first.call_llm)
            self.assertFalse(pending.completed.done())
        self.assertFalse(pending.completed.result())
        self.assertEqual(await asyncio.wait_for(self.run_event(Event()), 3), "可继续")
        self.assertEqual(len(self.ctx.pairs), 1)

    async def test_late_exit_restores_suppression_without_resubmitting(self):
        """中间处理器取消了默认抑制且本轮已经关闭，出口仍不能触发二次推理。"""

        event = Event()
        self.ctx.plan = [send(), answer()]
        pending = await self.start(event)
        event.should_call_llm(False)
        await until(lambda: pending.closed)
        self.assertIsNone(await self.deliver(event))
        self.assertTrue(event.call_llm)
        self.assertFalse(pending.submitted)
        self.assertFalse(self.ctx.pairs or self.recent())
        self.assertEqual(len(self.ctx.calls), 2)

    async def test_queue_full_and_timeout_never_start_a_second_model(self):
        self.configure(queue={"wait_timeout_seconds": 1, "max_pending": 1})
        self.ctx.plan = [send(), answer()]
        holder, queued, overflow = Event(), Event(), Event()
        self.assertIsNotNone(await self.start(holder))
        task = asyncio.create_task(self.start(queued))
        await until(lambda: self.receiver._sessions._rooms[self.source].occupants == 2)
        self.assertIsNone(await self.start(overflow))
        self.assertTrue(overflow.stopped)
        self.assertIsNone(await asyncio.wait_for(task, 3))
        self.assertTrue(queued.stopped)
        self.assertEqual(await self.deliver(holder), "答复")
        self.assertEqual(len(self.ctx.calls), 2)
        self.assertEqual(self.repo.count("group", self.source.unified_msg_origin), 3)

    async def test_other_complete_umo_has_its_own_lock_and_history(self):
        a, b = Event("甲群"), Event("乙群", session="qq2:GroupMessage:123")
        self.ctx.plan = [send("甲"), answer(), send("乙"), answer()]
        self.assertIsNotNone(await self.start(a))
        self.assertEqual(await asyncio.wait_for(self.run_event(b), 3), "乙")
        self.assertNotIn("甲群", str(payload(self.ctx.calls[2])))
        self.assertEqual(self.recent(), ())
        self.assertEqual(await self.deliver(a), "甲")
        self.assertEqual(len(self.recent()), 1)

    async def test_cancelled_waiter_cannot_come_back(self):
        self.ctx.plan = [send(), answer(), send("后续"), answer()]
        one, two, three = Event("前"), Event("取消"), Event("后")
        await self.start(one)
        task = asyncio.create_task(self.start(two))
        await until(lambda: self.receiver._sessions._rooms[self.source].occupants == 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(two.stopped)
        self.assertEqual(await self.deliver(one), "答复")
        self.assertEqual(await self.run_event(three), "后续")
        self.assertEqual(len(self.ctx.calls), 4)

    async def test_reload_cancels_pending_delivery_and_queued_work(self):
        self.ctx.plan = [send(), answer()]
        first, second = Event("一"), Event("二")
        await self.start(first)
        task = asyncio.create_task(self.start(second))
        await until(lambda: self.receiver._sessions._rooms[self.source].occupants == 2)
        self.configure()
        self.assertIsNone(await asyncio.wait_for(task, 2))
        self.assertIsNone(await self.deliver(first))
        self.assertFalse(self.ctx.pairs)
        self.assertFalse(self.recent())

    async def test_timeout_of_active_round_frees_next_and_no_retry(self):
        cfg = self.settings()
        group = cfg.group_chat
        group = replace(group, reply=replace(group.reply, round_timeout_seconds=0.3))
        self.receiver.update_config(replace(cfg, group_chat=group))

        async def block(call):
            await asyncio.Event().wait()

        self.ctx.plan = [block, send("下条"), answer()]
        blocked = Event("不返回")
        self.assertIsNone(await asyncio.wait_for(self.run_event(blocked), 3))
        self.assertTrue(blocked.stopped)
        self.assertEqual(await self.run_event(Event("下一条")), "下条")
        self.assertEqual(len(self.ctx.calls), 3)

    async def test_only_confirmed_same_object_can_settle_or_be_replayed(self):
        self.ctx.plan = [send(), answer()]
        event = Event(message_id="1122")
        delivery = await self.start(event)
        result = await self.receiver.platform_reply(event)
        self.assertTrue(result.is_llm_result())
        self.assertIs(result.use_t2i_, False)
        event._has_send_oper = True
        event.result = event.plain_result("其他插件").set_result_content_type("LLM_RESULT")
        await self.receiver.after_delivery(event)
        self.assertFalse(delivery.completed.done())
        event.result = result
        await self.receiver.after_delivery(event)
        await self.receiver.after_delivery(event)
        self.assertTrue(delivery.completed.result())
        self.assertIsNone(await self.run_event(Event(message_id="1122")))
        self.assertEqual((len(self.ctx.calls), len(self.ctx.pairs), len(self.recent())), (2, 1, 1))

    async def test_downstream_stops_before_low_callback_and_queue_recovers(self):
        self.ctx.plan = [send(), answer(), send("新回答"), answer()]
        first = Event()
        pending = await self.start(first)
        first.stop_event()
        self.assertEqual(await asyncio.wait_for(self.run_event(Event()), 3), "新回答")
        self.assertFalse(pending.completed.result())
        self.assertEqual(len(self.ctx.pairs), 1)

    async def test_unrelated_after_send_callback_has_no_effect_on_private_event(self):
        event = Event(session="qq1:FriendMessage:user")
        await self.receiver.after_delivery(event)
        self.assertIsNone(self.receiver._handoff.existing(event))
        self.assertFalse(event.extras or self.ctx.calls)

    async def test_later_handler_sends_before_our_low_callback(self):
        self.ctx.plan = [send(), answer()]
        event = Event()
        pending = await self.start(event)
        event._has_send_oper = True
        self.assertIsNone(await self.receiver.platform_reply(event))
        self.assertFalse(await pending.completed)
        self.assertFalse(self.recent())

    async def test_changed_recipient_or_body_not_released(self):
        self.ctx.plan = [send(), answer(), send(), answer()]
        for field in ("sender", "chain"):
            event = Event()
            await self.start(event)
            if field == "sender":
                event.sender = "别人"
            else:
                event.message_obj.message[-1]["data"]["text"] = "被替换了"
            self.assertIsNone(await self.deliver(event))
        self.assertFalse(self.ctx.pairs)

    async def test_activation_boundaries_and_storage_only(self):
        for opt in (
            {"enabled": False},
            {"enabled": True, "groups": []},
            {"enabled": True, "groups": ["456"]},
        ):
            self.configure(takeover=opt)
            event = Event()
            self.assertIsNone(await self.run_event(event))
            self.assertFalse(event.call_llm or event.stopped)
        self.configure(reply={"enabled": False})
        event = Event()
        self.assertIsNone(await self.run_event(event))
        self.assertTrue(event.call_llm and event.stopped)
        self.assertEqual(self.repo.count("group", event.unified_msg_origin), 4)
        self.assertFalse(self.ctx.calls)

    async def test_command_denied_or_exact_allowlist(self):
        self.configure(
            takeover={
                "enabled": True,
                "groups": ["123"],
                "command_policy": "allow_list",
                "allowed_commands": ["/help"],
            }
        )
        good, bad = Event("/help 参数", at=False), Event("/helper", at=False)
        for event in (good, bad):
            self.assertIsNone(await self.run_event(event))
        self.assertFalse(good.stopped or good.call_llm)
        self.assertTrue(bad.stopped and bad.call_llm)
        self.assertFalse(self.ctx.calls)

    async def test_unknown_native_id_no_model_and_blacklist_is_not_claimed(self):
        self.configure(enable_user_blacklist=True, blacklist_user_ids=["受限"])
        missing = Event(message_id="")
        blocked = Event(sender="受限")
        await self.run_event(missing)
        await self.run_event(blocked)
        self.assertTrue(missing.call_llm and missing.stopped)
        self.assertFalse(blocked.call_llm or blocked.stopped)
        self.assertEqual(self.repo.count("group", blocked.unified_msg_origin), 1)
        self.assertFalse(self.ctx.calls)

    async def test_cannot_preempt_started_handler_or_explicit_request(self):
        for marker in ("sent", "result", "request", "stopped"):
            event = Event()
            if marker == "sent":
                event._has_send_oper = True
            if marker == "result":
                event.result = object()
            if marker == "request":
                event.set_extra("provider_request", object())
            if marker == "stopped":
                event.stopped = True
            await self.start(event)
            self.assertFalse(event.call_llm)
        self.assertFalse(self.ctx.calls)

    async def test_host_proactive_and_segmented_reply_profiles_are_collect_only(self):
        for cfg in (
            {"provider_ltm_settings": {"active_reply": {"enable": True}}},
            {"platform_settings": {"segmented_reply": {"enable": True}}},
        ):
            self.ctx.config = cfg
            event = Event()
            self.assertIsNone(await self.run_event(event))
            self.assertTrue(event.stopped and event.call_llm)
        self.assertFalse(self.ctx.calls)

    async def test_before_analysis_requires_verification_and_no_secondary_default(self):
        with patch.object(self.archive, "begin", side_effect=ValueError("错误正文禁止输出")):
            event = Event()
            self.assertIsNone(await self.run_event(event))
            self.assertTrue(event.call_llm and event.stopped)
            self.assertFalse(self.ctx.calls)
