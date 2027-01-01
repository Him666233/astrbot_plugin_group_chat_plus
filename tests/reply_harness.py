"""隔离群聊回调和标准工具协议。本地测试只写临时目录，不加载真实模型和适配器。"""

import asyncio
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from ..common.models.memory_message import MemorySource
from ..common.storage.ai_history import AIHistory
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.config_reader import load_plugin_config
from ..common.utils.logging import configure_logging
from ..group_chat.entry import GroupChatReceiver
from .test_group_chat_cache_wiring import _UMO, _Event


class Item(SimpleNamespace):
    """模拟 Pydantic 消息的导出，不让开发环境要求安装整个 AstrBot。"""

    def model_dump(self):
        return json.loads(json.dumps(vars(self), default=vars))


class Response(Item):
    def to_openai_tool_calls_model(self):
        return [
            Item(id=key, function=Item(name=name, arguments=json.dumps(args)))
            for key, name, args in zip(self.tools_call_ids, self.tools_call_name, self.tools_call_args)
        ]


def answer(*actions, text="", think="", token="act"):
    return Response(
        role="assistant",
        tools_call_args=[p[1] for p in actions],
        tools_call_name=[p[0] for p in actions],
        tools_call_ids=[f"{token}-{i}" for i in range(len(actions))],
        completion_text=text,
        reasoning_content=think,
        reasoning_signature="sig" if think else None,
        result_chain=None,
        is_chunk=False,
    )


def send(public="答复", **kw):
    return answer(("send_text", {"message_no": 1, "text": public}), **kw)


def sdk_modules():
    agents = ModuleType("astrbot.api.agents")
    for name in ("TextPart", "ThinkPart", "FunctionTool", "ToolSet", "ContextWrapper", "AstrAgentContext"):
        setattr(agents, name, Item)
    agents.UserMessageSegment = lambda **kw: Item(role="user", **kw)
    agents.ToolCallMessageSegment = lambda **kw: Item(role="tool", **kw)
    agents.AssistantMessageSegment = lambda **kw: Item(role="assistant", **kw)
    event_api = ModuleType("astrbot.api.event")
    event_api.ResultContentType = Item(LLM_RESULT="LLM_RESULT")
    event_api.MessageChain = Chain
    api = ModuleType("astrbot.api")
    api.util = Item(get_astrbot_version=lambda: "4.30.5")
    return {
        "astrbot": ModuleType("astrbot"),
        "astrbot.api": api,
        agents.__name__: agents,
        event_api.__name__: event_api,
    }


class Chain:
    def message(self, text):
        self.chain = [Item(type="Plain", text=text)]
        return self

    def set_result_content_type(self, kind):
        self.kind = kind
        return self

    def use_t2i(self, setting):
        self.use_t2i_ = setting
        return self

    def is_llm_result(self):
        return self.kind == "LLM_RESULT"


class Event(_Event):
    def __init__(self, text="测试正文", *, at=True, **kwargs):
        super().__init__(text, **kwargs)
        self.call_llm = False
        self.result = None
        self.stopped = False
        self.plugins_name = None
        if at:
            self.message_obj.message.insert(0, {"type": "at", "data": {"qq": self.get_self_id()}})

    def get_platform_id(self):
        return self.unified_msg_origin.split(":", 1)[0]

    def get_extra(self, key, default=None):
        return self.extras.get(key, default)

    def is_stopped(self):
        return self.stopped

    def stop_event(self):
        self.stopped = True

    def get_result(self):
        return self.result

    def should_call_llm(self, value):
        self.call_llm = value

    def plain_result(self, text):
        return Chain().message(text)


class Context:
    def __init__(self):
        self.persona_manager = self.conversations = self
        self.current = "本群"
        self.personas = {name: {"name": name, "prompt": "使用" + name} for name in ("本群", "另一人格")}
        self.provider = "主模型"
        self.calls, self.pairs, self.lookups, self.registered, self.stars = [], [], [], [], []
        self.current_cid = "对话"
        self.config = {}
        self.plan = []
        self.created = []

    def get_config(self, umo):
        return self.config

    def get_llm_tool_manager(self):
        return self

    def get_registered_tools(self):
        return self.registered

    def get_all_stars(self):
        return self.stars

    async def get_curr_conversation_id(self, umo):
        return self.current_cid

    async def new_conversation(self, umo):
        self.current_cid = "新建"
        self.created.append(umo)
        return self.current_cid

    async def get_conversation(self, umo, cid):
        return Item(user_id=umo, cid=cid, platform_id=umo.split(":", 1)[0])

    async def add_message_pair(self, **kw):
        self.pairs.append(kw)

    async def resolve_selected_persona(self, *, umo, platform_name):
        self.lookups.append(("人格", umo))
        return self.current, self.personas.get(self.current), False

    def get_persona_v3_by_id(self, name):
        return self.personas.get(name)

    async def get_current_chat_provider_id(self, *, umo):
        self.lookups.append(("模型", umo))
        return self.provider

    async def llm_generate(self, **kw):
        self.calls.append(kw)
        if self.plan:
            value = self.plan.pop(0)
            if isinstance(value, BaseException):
                raise value
            return await value(kw) if callable(value) else value
        return answer(text="普通模型输出不能发送")


def payload(call):
    return json.loads(call["contexts"][0].content[0].text)


def names(call):
    return [item.name for item in call["tools"].tools]


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.005)


class ReplyCase(unittest.IsolatedAsyncioTestCase):
    """接收、释放和观察按宿主阶段分开，便于插入配置变化和竞争事件。"""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(sys.modules, sdk_modules()))
        self.addCleanup(configure_logging, detail_enabled=False, logger=None)
        self.repo = CacheMessageRepository(root=root / "incoming")
        self.archive = AIHistory(root / "answers")
        self.source = MemorySource("group", _UMO, "bot1", "123")
        self.ctx = Context()
        self.logger = logging.getLogger("chatplus-replies")
        self.logger.propagate = False
        if not self.logger.handlers:
            self.logger.addHandler(logging.NullHandler())
        self.receiver = GroupChatReceiver(
            self.settings(), self.logger, self.repo, context=self.ctx, archive=self.archive
        )
        self.addAsyncCleanup(self.receiver.close)

    def settings(self, *, detail=False, **options):
        cfg = dict(
            takeover={"enabled": True, "groups": ["123"]},
            reply={"enabled": True},
            ai1={"enabled": False},
            messages_per_group=2,
            compatibility={"notify_llm_response": False},
        )
        cfg.update(options)
        return load_plugin_config({"runtime": {"debug_log": detail}, "group_chat": cfg})

    def configure(self, **options):
        self.receiver.update_config(self.settings(**options))

    async def start(self, event):
        await self.receiver.receive_first(event)
        return self.receiver._handoff.state_for(event).pending

    async def deliver(self, event, prefix=""):
        if event.is_stopped():
            return None
        await self.receiver.collect_history(event)
        async with self.receiver.platform_dispatch(event) as result:
            if result:
                event.result = result
                result.chain[0].text = prefix + result.chain[0].text
                event._has_send_oper = True
                await self.receiver.after_delivery(event)
                return result.chain[0].text
        return None

    async def run_event(self, event, prefix=""):
        await self.start(event)
        return await self.deliver(event, prefix)

    def recent(self, limit=20):
        return self.archive.recent(self.source, limit)
