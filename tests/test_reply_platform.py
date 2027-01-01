"""验证最终响应派发、原事件交付、群历史补记及工具权限收口。"""

from unittest.mock import AsyncMock, patch

from ..common.models.reply_config import ToolConfig
from ..common.platform import response_bridge
from ..common.platform.persona_reader import Persona
from ..common.platform.tool_catalog import available, unchanged
from .reply_harness import Chain, Event, Item, ReplyCase, answer, send, until


def _response(role, result_chain):
    return Item(
        role=role,
        result_chain=result_chain,
        completion_text=result_chain.chain[0].text,
        tools_call_name=[],
        reasoning_content=None,
        is_chunk=False,
    )


class PlatformTests(ReplyCase):
    def hooks(self, callback):
        self.configure(compatibility={"notify_llm_response": True})
        hooks = Item(on_llm_response=AsyncMock(side_effect=callback))
        bridge = (hooks, Item, Item, _response, Chain)
        self.enterContext(patch.object(response_bridge, "_bridge", return_value=bridge))
        return hooks.on_llm_response

    def trace(self):
        with self.archive._transaction(self.source, write=False) as db:
            return [tuple(row) for row in db.execute("SELECT state,sync FROM actions ORDER BY serial")]

    def group_rows(self, event):
        self.ctx.config = {"provider_ltm_settings": {"group_message_history_enable": True}}
        event.set_extra("_current_platform_message_history_id", 10)
        row = Item(
            user_id=event.unified_msg_origin,
            platform_id=event.get_platform_id(),
            sender_id=event.get_sender_id(),
            id=10,
            content={"type": "user"},
        )
        self.ctx.message_history_manager = Item(
            get=AsyncMock(return_value=[row]), insert_message_chain=AsyncMock(return_value=Item(id=11))
        )
        return row, self.ctx.message_history_manager.insert_message_chain

    async def test_modified_reply_delegated_once_and_only_final_text_archived(self):
        event = Event("用于测试的问题")

        async def change(run, response):
            self.assertIs(run.context.event, event)
            self.assertFalse(run.context.send_to_user)
            self.assertEqual(response.completion_text, "初稿")
            response.completion_text = "改稿"

        hook = self.hooks(change)
        _, append = self.group_rows(event)
        self.ctx.plan = [send("初稿"), answer()]
        self.assertEqual(await self.run_event(event, "前缀"), "前缀改稿")
        await self.receiver.after_delivery(event)
        self.assertIsNone(await self.receiver.platform_reply(event))
        hook.assert_awaited_once()
        append.assert_not_awaited()
        self.assertEqual(self.trace(), [("sent", "pair=ok,group=delegated")])
        self.assertEqual(self.ctx.pairs[0]["user_message"].content[0].text, event.text)
        self.assertEqual(self.ctx.pairs[0]["assistant_message"].content[0].text, "前缀改稿")
        self.assertEqual(self.recent()[0]["助手"]["公开回复"], "前缀改稿")
        self.assertNotIn("初稿", str(self.recent()))

    async def test_stopped_or_invalid_notification_never_falls_back_to_direct_send(self):
        mode = ""

        async def reject(run, response):
            if mode == "stop":
                run.context.event.stop_event()
            elif mode == "reason":
                response.reasoning_content = "不应发送"
            elif mode == "switch":
                self.ctx.current = "另一人格"
            elif mode == "tool":
                response.tools_call_name = ["调用"]
            else:
                response.result_chain.chain[0].type = "image"

        hook = self.hooks(reject)
        for mode in ("stop", "reason", "tool", "media", "switch"):
            with self.subTest(mode=mode):
                self.ctx.plan = [send(), answer()]
                self.assertIsNone(await self.run_event(Event()))
        await until(lambda: not self.receiver._sessions.busy)
        self.assertEqual(hook.await_count, 5)
        self.assertFalse(self.ctx.pairs or self.recent())
        self.assertEqual(self.trace(), [("unknown", "none")] * 5)

    async def test_response_hook_cannot_reactivate_default_model_on_aborted_reply(self):
        event = Event()
        request = object()

        async def change(run, response):
            run.context.event.should_call_llm(False)
            run.context.event.set_extra("provider_request", request)

        hook = self.hooks(change)
        self.ctx.plan = [send(), answer()]
        self.assertIsNone(await self.run_event(event))
        await until(lambda: not self.receiver._sessions.busy)
        hook.assert_awaited_once()
        self.assertTrue(event.call_llm)
        self.assertIs(event.get_extra("provider_request"), request)
        self.assertFalse(self.ctx.pairs or self.recent())
        self.assertEqual(self.trace(), [("unknown", "none")])

    async def test_persona_changes_between_selection_and_submission(self):
        hook = self.hooks(None)
        event = Event()
        self.ctx.plan = [send(), answer()]
        await self.start(event)
        self.ctx.current = "另一人格"
        self.assertIsNone(await self.deliver(event))
        await until(lambda: not self.receiver._sessions.busy)
        hook.assert_not_awaited()
        self.assertEqual(self.trace(), [("failed", "none")])

    async def test_unavailable_hook_appends_only_after_matching_native_user_row(self):
        self.configure(compatibility={"notify_llm_response": True})
        event = Event()
        _, append = self.group_rows(event)
        self.ctx.plan = [send(), answer()]
        with patch.object(response_bridge, "_bridge", return_value=None):
            self.assertEqual(await self.run_event(event, "实际"), "实际答复")
        append.assert_awaited_once()
        kw = append.await_args.kwargs
        self.assertEqual(
            (kw["sender_id"], kw["role"], kw["user_id"]), ("bot1", "bot", event.unified_msg_origin)
        )
        self.assertEqual(kw["message_chain"].chain[0].text, "实际答复")
        self.assertEqual(self.trace(), [("sent", "pair=ok,group=ok")])

    async def test_mismatched_native_records_never_receive_an_assistant_row(self):
        for name in ("id", "user_id", "platform_id", "sender_id", "content"):
            with self.subTest(name=name):
                event = Event()
                row, append = self.group_rows(event)
                setattr(row, name, {"type": "bot"} if name == "content" else "不同")
                self.ctx.plan = [send(), answer()]
                self.assertEqual(await self.run_event(event), "答复")
                append.assert_not_awaited()
        self.assertEqual(self.trace(), [("sent", "pair=ok,group=unconfirmed")] * 5)

    async def test_disable_all_sync_leaves_local_public_reply_only(self):
        self.configure(
            compatibility={
                "notify_llm_response": False,
                "sync_conversation": False,
                "sync_group_history": False,
            }
        )
        event = Event()
        _, append = self.group_rows(event)
        self.ctx.plan = [send(), answer()]
        self.assertEqual(await self.run_event(event), "答复")
        append.assert_not_awaited()
        self.assertFalse(self.ctx.pairs)
        self.assertEqual(self.trace(), [("sent", "off")])

    async def test_no_receipt_on_unload_keeps_unknown_and_cannot_replay(self):
        event = Event()
        self.ctx.plan = [send(), answer()]
        delivery = await self.start(event)
        self.assertIsNotNone(await self.receiver.platform_reply(event))
        await self.receiver.close()
        self.assertEqual(self.trace(), [("unknown", "none")])
        self.assertFalse(self.archive.begin(delivery.view))
        self.assertFalse(self.recent() or self.ctx.pairs)

    async def test_invalid_decorated_payload_is_not_recorded_as_confirmed(self):
        event = Event()
        self.ctx.plan = [send(), answer()]
        delivery = await self.start(event)
        event.result = await self.receiver.platform_reply(event)
        event.result.chain = [Item(type="Image")]
        event._has_send_oper = True
        await self.receiver.after_delivery(event)
        self.assertFalse(delivery.completed.result())
        self.assertEqual(self.trace(), [("unknown", "none")])
        self.assertFalse(self.recent() or self.ctx.pairs)

    async def test_broken_status_reader_cannot_release_held_event(self):
        event = Event()
        self.ctx.plan = [send(), answer()]
        delivery = await self.start(event)
        event.get_extra = lambda key: 1 / 0
        self.assertIsNone(await self.receiver.platform_reply(event))
        self.assertFalse(delivery.completed.result())

    async def test_persona_tool_group_requires_explicit_valid_items(self):
        group = {"kind": "tool", "source": "plugin", "source_id": "owner"}
        event = Event()
        cfg = ToolConfig(enable_plugin_tools=True, allowed_tools=("query",))
        tool = Item(
            name="query",
            active=True,
            parameters={},
            call=AsyncMock(),
            resource_ref=Item(**group, name="query"),
        )
        self.ctx.stars = [Item(plugin_id="owner", name="demo", reserved=False, activated=True)]
        self.ctx.registered = [tool]

        def selected(entry):
            persona = Persona(tools=(entry,))
            return available(self.ctx, event, cfg, persona, self.logger)

        self.assertFalse(selected(group))
        for items in ([], ["other"], ["query", ""], ["query", 7], "query"):
            self.assertFalse(selected(dict(group, items=items)))
        for items in (None, ["query"]):
            self.assertEqual(selected(dict(group, items=items)), {"query": tool})
        event.plugins_name = "demo_extended"
        self.assertFalse(selected(dict(group, items=None)))

    async def test_tool_conflicts_remote_refs_scope_and_replaced_registration(self):
        def tool(name="query"):
            return Item(
                name=name,
                parameters={"type": "object"},
                active=True,
                call=AsyncMock(),
                resource_ref=Item(kind="tool", source="plugin", source_id="owner", name=name),
            )

        event = Event()
        event.plugins_name = ["demo"]
        self.ctx.stars = [Item(plugin_id="owner", activated=True, reserved=False, name="demo")]
        cfg = ToolConfig(enable_plugin_tools=True, allowed_tools=("query", "send_text", "risky"))
        original = tool()
        remote = tool("risky")
        remote.parameters["properties"] = {"x": {"$ref": "https://example.invalid/data"}}
        self.ctx.registered = [original, tool("send_text"), remote]

        def offered(persona=Persona()):
            return available(self.ctx, event, cfg, persona, self.logger)

        self.assertEqual(offered(), {"query": original})
        self.assertFalse(offered(Persona(tools=())))
        self.assertFalse(unchanged(original, tool()))
        event.plugins_name = ["another"]
        self.assertFalse(offered())
        event.plugins_name = None
        self.ctx.registered.append(tool())
        self.assertFalse(offered())
