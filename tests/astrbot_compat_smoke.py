"""在每个目标宿主的独立解释器中以 -m 运行。仅模拟外部服务，不启动协议端或联网。"""

import asyncio
import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock


async def exercise(root):
    """装配实际唤醒过滤、调度、插件阶段、回复装饰、发送和钩子。"""

    from astrbot import __version__
    from astrbot.api import AstrBotConfig
    from astrbot.api.agents import FunctionTool
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.provider import Provider
    from astrbot.api.star import Context as StarContext
    from astrbot.builtin_stars.astrbot.main import Main as Builtin
    from astrbot.core import astrbot_config
    from astrbot.core.conversation_mgr import ConversationManager
    from astrbot.core.message.components import At, Plain
    from astrbot.core.pipeline.process_stage.method.star_request import StarRequestSubStage
    from astrbot.core.pipeline.process_stage.stage import ProcessStage
    from astrbot.core.pipeline.respond.stage import RespondStage
    from astrbot.core.pipeline.result_decorate.stage import ResultDecorateStage
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.pipeline.waking_check.stage import WakingCheckStage
    from astrbot.core.platform.astrbot_message import AstrBotMessage, Group, MessageMember
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from astrbot.core.platform_message_history_mgr import PlatformMessageHistoryManager
    from astrbot.core.provider.entities import LLMResponse
    from astrbot.core.star.star_handler import EventType, star_handlers_registry, star_map

    from ..common.models.memory_message import MemorySource
    from ..common.platform.host_version import core_version
    from ..main import ChatPlusPlugin
    from .astrbot_compat_model import provider_protocol, session_persona
    from .astrbot_compat_onebot import exercise_onebot
    from .astrbot_compat_tools import exercise_tools

    assert core_version() == __version__ and __version__ in {"4.30.4", "4.30.5"}
    await exercise_onebot(__version__)
    inputs, replies, calls, pairs, host, hooks = [], [], [], [], [], []
    current = "qa-instance:GroupMessage:123"
    await session_persona(current)
    await provider_protocol()
    cfg = deepcopy(dict(astrbot_config))
    cfg["t2i"] = False
    cfg["platform_settings"].update(reply_prefix="前缀 ", reply_with_quote=False, reply_with_mention=False)
    cfg["platform_settings"]["segmented_reply"]["enable"] = False
    cfg["provider_ltm_settings"]["active_reply"]["enable"] = False
    cfg["content_safety"]["also_use_in_response"] = False
    cfg["provider_settings"]["enable"] = True
    cfg["provider_ltm_settings"]["group_message_history_enable"] = True
    history, saved = [], []

    class Database:
        async def insert_platform_message_history(self, **fields):
            row = SimpleNamespace(id=len(history) + 1, **fields)
            history.append(row)
            return row

        async def get_platform_message_history(self, **kw):
            return history[-1:]

        async def read(self, cid):
            return SimpleNamespace(revision=SimpleNamespace(leaf_event_id="leaf"))

        async def append(self, cid, events, expected_leaf):
            assert cid == "qa-cid" and expected_leaf == "leaf"
            saved.extend(e["payload"]["message"] for e in events)

    first_sending, allow_send = asyncio.Event(), asyncio.Event()

    class Event(AstrMessageEvent):
        async def send(self, chain):
            if self.message_obj.message_id == "6":
                first_sending.set()
                await allow_send.wait()
            replies.append(
                (self.message_obj.message_id, "".join(c.text for c in chain.chain if isinstance(c, Plain)))
            )
            self._has_send_oper = True

    def sample(i):
        message = AstrBotMessage()
        message.type = MessageType.GROUP_MESSAGE
        message.self_id = "888"
        message.group = Group("123", "测试")
        message.session_id = "123"
        message.message_id = str(i)
        message.sender = MessageMember("777", "群友")
        message.message_str = "三点提前半小时是几点？" if i == 3 else f"第{i}条普通消息"
        if 6 <= i <= 8:
            message.message_str = f"连续问题{i}"
        message.message = ([At(qq="888")] if i in (3, 6, 7, 8) else []) + [Plain(message.message_str)]
        message.raw_message = {}
        event = Event(
            message.message_str, message, PlatformMetadata("qa", "隔离测试", "qa-instance"), "123"
        )
        return event

    def response(*actions):
        return LLMResponse(
            role="assistant",
            completion_text="不会透传的模拟内容",
            tools_call_name=[a[0] for a in actions],
            tools_call_args=[a[1] for a in actions],
            tools_call_ids=[f"call-{len(calls)}-{i}" for i in range(len(actions))],
            reasoning_content="测试用协议片段" if actions else None,
            reasoning_signature="signature" if actions else None,
        )

    class Context(StarContext):
        def __init__(self):
            self.persona_manager = self
            self.conversations = self
            db = Database()
            db.conversation_store = db
            self.real_conversations = ConversationManager(db)
            self.message_history_manager = PlatformMessageHistoryManager(db)
            provider = Mock(spec=Provider)
            provider.text_chat = AsyncMock(side_effect=self.simulate)
            provider.meta.return_value = SimpleNamespace(id="local-test")
            self.provider_manager = SimpleNamespace(get_provider_by_id=AsyncMock(return_value=provider))
            self.qa_provider = provider

        def get_config(self, umo):
            assert umo == current
            return cfg

        async def resolve_selected_persona(self, *, umo, platform_name):
            assert umo == current and platform_name == "qa"
            return "本群", {"name": "本群", "prompt": "简短回答"}, False

        async def get_using_provider_async(self, umo):
            assert umo == current
            return self.qa_provider

        async def get_using_tts_provider_async(self, *args, **kwargs):
            return None

        async def get_curr_conversation_id(self, umo):
            assert umo == current
            return "qa-cid"

        async def get_conversation(self, umo, cid):
            return SimpleNamespace(platform_id="qa-instance", user_id=umo, cid=cid)

        async def add_message_pair(self, **kwargs):
            pairs.append(kwargs)
            await self.real_conversations.add_message_pair(**kwargs)

        async def simulate(self, **kwargs):
            assert kwargs["prompt"] is None and kwargs["max_tokens"] == 2048
            assert "简短回答" in kwargs["system_prompt"]
            items = kwargs["func_tool"].tools
            assert all(isinstance(t, FunctionTool) for t in items)
            names = [t.name for t in items]
            calls.append(names)
            if len(calls) > 4:
                n, part = divmod(len(calls) - 5, 3)
                current_id = n + 6
                data = json.loads(kwargs["contexts"][0].content[0].text)
                assert len(data["本轮可选消息"]) == 1
                assert f"连续问题{current_id}" in str(data)
                assert f"连续问题{current_id + 1}" not in str(data)
                assert len(pairs) == n + 1
                if n:
                    assert data["往轮已公开回复大块"][-1]["助手"]["公开回复"] == f"前缀 答{current_id - 1}"
                if part == 1:
                    return response(("send_text", {"message_no": 1, "text": f"答{current_id}"}))
                return response()
            if len(calls) == 1:
                assert names == ["adjust_weight", "set_advice"]
                return response(
                    ("adjust_weight", {"message_no": 1, "weight": 95}),
                    ("set_advice", {"message_no": 1, "suggestion": "按第三条计算时间"}),
                )
            if len(calls) == 2:
                assert [m.role for m in kwargs["contexts"]] == ["user", "assistant", "tool", "tool"]
                return response()
            if len(calls) == 3:
                assert names == ["send_text"]
                return response(("send_text", {"message_no": 1, "text": "两点半到。"}))
            return response()

    class Default:
        async def process(self, event):
            host.append(event.message_obj.message_id)
            if False:
                yield

    class Late:
        async def observe_response(self, event, response):
            hooks.append((event.message_obj.message_id, response.completion_text))

        async def handle(self, event):
            inputs.append(event.message_obj.message_id)

    ctx = Context()
    builtin = object.__new__(Builtin)
    builtin.context = ctx
    builtin_md = star_map[Builtin.__module__]
    builtin_md.name, builtin_md.author = "astrbot", "AstrBot"
    builtin_md.reserved = builtin_md.activated = True
    for entry in star_handlers_registry._handlers:
        if entry.handler_module_path == Builtin.__module__:
            if entry.handler_name in ("persist_group_message", "persist_llm_response"):
                entry.handler = getattr(builtin, entry.handler_name)
            else:
                entry.enabled = False
    schema = json.loads((Path(__file__).parents[1] / "_conf_schema.json").read_text(encoding="utf-8"))
    path = str(root / "test_config.json")
    settings = AstrBotConfig(config_path=path, schema=schema)
    assert not settings["group_chat"]["takeover"]["enabled"]
    assert not settings["private_chat"]["reply"]["enabled"]
    settings["group_chat"]["takeover"].update(enabled=True, groups=["123"])
    settings["group_chat"]["reply"]["enabled"] = True
    settings["private_chat"]["ai_history"]["default_rounds"] = 0
    settings.save_config()
    plugin = ChatPlusPlugin(ctx, AstrBotConfig(config_path=path, schema=schema))
    assert plugin.plugin_config.private_chat.ai_history.default_rounds == 0
    assert plugin.plugin_config.group_chat.ai_history.default_rounds == 2
    module = ChatPlusPlugin.__module__
    md = star_map[module]
    md.name, md.author, md.activated = "chatplus_qa", "local", True
    for entry in star_handlers_registry._handlers:
        if entry.handler_module_path == module:
            entry.handler = getattr(plugin, entry.handler_name)
    handlers = [
        item
        for item in star_handlers_registry.get_handlers_by_event_type(EventType.AdapterMessageEvent)
        if item.handler_module_path == module
    ]
    assert len(handlers) == 3, handlers
    assert [item.handler_name for item in handlers] == [
        "command_filter_handler",
        "collect_group_history",
        "on_group_message",
    ]
    from copy import copy

    probe = copy(handlers[-1])
    probe.handler_name, probe.handler = "observe", Late().handle
    registry = star_handlers_registry._handlers
    registry.insert(registry.index(handlers[-1]), probe)
    watcher = copy(probe)
    watcher.handler_name, watcher.handler = "observe_response", Late().observe_response
    watcher.event_type = EventType.OnLLMResponseEvent
    star_handlers_registry._handlers.append(watcher)
    pipeline = SimpleNamespace(
        astrbot_config=cfg,
        plugin_manager=SimpleNamespace(context=ctx),
        db_helper=Database(),
        astrbot_config_id="qa",
    )
    waking = WakingCheckStage()
    await waking.initialize(pipeline)
    # 跳过与回复无关的会话昵称后台刷新，所有过滤器和处理器排序使用框架本身。
    waking._umo_auto_name_recorder = SimpleNamespace(schedule=lambda event: None)
    process = ProcessStage()
    process.ctx = pipeline
    process.star_request_sub_stage = StarRequestSubStage()
    await process.star_request_sub_stage.initialize(pipeline)
    process.agent_sub_stage = Default()
    decorate, respond = ResultDecorateStage(), RespondStage()
    await decorate.initialize(pipeline)
    await respond.initialize(pipeline)
    scheduler = object.__new__(PipelineScheduler)
    scheduler.ctx = pipeline
    scheduler.stages = [waking, process, decorate, respond]
    try:
        events = [sample(i) for i in range(1, 6)]
        await asyncio.gather(*(scheduler._process_stages(event) for event in events))
        src = MemorySource("group", current, "888", "123")
        receiver = plugin.group_receiver
        assert receiver._repository.path_for("group", current).resolve().is_relative_to(root)
        assert receiver._repository.count("group", current) == 5
        assert inputs == ["3"] and not host, (inputs, host, calls)
        assert hooks == [("3", "两点半到。")], hooks
        assert replies == [("3", "前缀 两点半到。")], (replies, calls)
        assert len(calls) == 4 and len(pairs) == 1, (calls, pairs)
        assert pairs[0]["assistant_message"].content[0].text == replies[0][1]
        assert [r.content["type"] for r in history] == ["user", "bot"], history
        assert history[1].content["message"][0]["text"] == "两点半到。"
        assert [r["role"] for r in saved] == ["user", "assistant"], saved
        assert "前缀 两点半到。" in str(saved[-1])
        assert len(receiver._archive.recent(src, 2)) == 1
        assert ctx.provider_manager.get_provider_by_id.await_count == 4
        await scheduler._process_stages(sample(3))
        assert len(replies) == len(pairs) == len(inputs) == 1 and len(calls) == 4 and not host
        assert len(hooks) == 1 and len(saved) == len(history) == 2
        await exercise_tools(ctx, sample(9))
        followups = [sample(i) for i in range(6, 9)]
        runs = asyncio.gather(*(scheduler._process_stages(event) for event in followups))
        try:
            async with asyncio.timeout(5):
                await first_sending.wait()
                while receiver._repository.count("group", current) < 8:
                    await asyncio.sleep(0.01)
            assert len(calls) == 7 and inputs == ["3", "6"], (calls, inputs)
        finally:
            allow_send.set()
            await runs
        assert inputs == ["3", "6", "7", "8"] and not host
        assert len(calls) == 13 and len(hooks) == 4 and len(pairs) == 4
        assert [r.content["type"] for r in history] == ["user", "bot"] * 4
        assert [item["role"] for item in saved] == ["user", "assistant"] * 4
        assert replies[1:] == [(str(n), f"前缀 答{n}") for n in (6, 7, 8)], replies
        print(f"AstrBot {__version__} FIFO PASS | 3 consecutive questions | pending send barrier | fresh history")
        print(
            f"AstrBot {__version__} PASS | config + waking | 5 inputs | center 3 | 4 model requests | "
            "0 default | 1 delivery | 1 pair | replay 0"
        )
    finally:
        await plugin.terminate()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="chat-plus-qa-") as directory:
        os.environ["ASTRBOT_ROOT"] = directory
        asyncio.run(exercise(Path(directory).resolve()))
