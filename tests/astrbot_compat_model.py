"""不创建真实客户端。用宿主的会话解析与聊天负载转换核实插件接口。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot import __version__


async def session_persona(umo):
    """旧事件快照、当前会话覆盖和全局默认三者必须可区分。"""

    from astrbot.core import persona_mgr
    from astrbot.core.astrbot_config_mgr import AstrBotConfigManager
    from astrbot.core.config.runtime import MessageConfig, current_message_config
    from astrbot.core.config.snapshot import AstrBotConfigSnapshot

    from ..common.models.reply_config import ModelConfig
    from ..common.platform.persona_reader import read_persona

    key = "agent.config.persona.persona_id"
    base = {"agent": {"runtime": "astrbot", "config": {"persona": {"persona_id": "全局"}}}}
    overrides = {key: "会话甲"}
    storage = Mock()
    storage.get.return_value = {"overrides": overrides, "profile_id": "default"}
    acm = AstrBotConfigManager(base, None, storage)
    acm.abconf_data = {}
    manager = persona_mgr.PersonaManager(None, acm)
    manager.personas_v3 = [dict(name=n, prompt=n) for n in ("全局", "入场时", "会话甲", "会话乙")]
    ctx = SimpleNamespace(persona_manager=manager, astrbot_config_mgr=acm)
    pipeline = SimpleNamespace(plugin_manager=SimpleNamespace(context=ctx))
    event_cfg = MessageConfig(umo, AstrBotConfigSnapshot(base, {key: "入场时"}), pipeline, frozenset({key}))
    token = current_message_config.set(event_cfg)
    try:
        with patch.object(persona_mgr, "get_overrides", AsyncMock(return_value=overrides)):
            assert (await manager.resolve_selected_persona(umo=umo, platform_name="qa"))[0] == "入场时"
            assert (await read_persona(ctx, ModelConfig(), umo, "qa")).name == "会话甲"
            overrides[key] = "会话乙"
            assert (await read_persona(ctx, ModelConfig(), umo, "qa")).name == "会话乙"
            overrides[key] = "[%None]"
            assert not (await read_persona(ctx, ModelConfig(), umo, "qa")).prompt
            named = ModelConfig(persona_mode="named", persona_name="会话甲")
            assert (await read_persona(ctx, named, umo, "qa")).name == "会话甲"
            assert current_message_config.get() is event_cfg
    finally:
        current_message_config.reset(token)
    print(f"AstrBot {__version__} persona PASS | live UMO override | stale snapshot isolated | none | named")


async def provider_protocol():
    """以框架自己的序列化器检查普通及带签名工具调用，不向任何网络端点提交。"""

    from astrbot.api.provider import LLMResponse
    from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial

    from ..common.platform.llm_client import assistant_turn, calls_of, exchange, tool_set, user_message
    from ..common.tools.analysis import schemas

    provider = object.__new__(ProviderOpenAIOfficial)
    provider.client = SimpleNamespace(base_url=SimpleNamespace(host="offline.invalid"))
    tools = tool_set(schemas(1))
    assert [item["function"]["name"] for item in tools.openai_schema()] == ["adjust_weight", "set_advice"]
    assert len(tools.anthropic_schema()) == 2
    assert tools.google_schema()
    for thinking in (True, False):
        metadata = {"google": {"thought_signature": "qa-signature"}}
        response = LLMResponse(
            role="assistant",
            tools_call_ids=["one", "two"],
            tools_call_extra_content={"two": metadata},
            tools_call_name=["adjust_weight", "set_advice"],
            tools_call_args=[{"message_no": 1, "weight": 78}, {"message_no": 1, "suggestion": "建议"}],
            reasoning_content="协议测试" if thinking else None,
            reasoning_signature="signed" if thinking else None,
        )
        calls = calls_of(response)
        pair = exchange(assistant_turn(response, calls), calls, ['{"成功":true}', '{"结束":true}'])
        messages = [user_message("本轮材料"), *pair]
        request, _ = await provider._prepare_chat_payload(
            None,
            contexts=messages,
            system_prompt="静态前缀",
            model="offline",
            max_tokens=2048,
        )
        provider._sanitize_assistant_messages(request)
        segments = request["messages"]
        assert [m["role"] for m in segments] == ["system", "user", "assistant", "tool", "tool"]
        assert [c["id"] for c in segments[2]["tool_calls"]] == ["one", "two"]
        assert "extra_content" not in segments[2]["tool_calls"][0]
        assert segments[2]["tool_calls"][1]["extra_content"] == metadata
        assert [c["tool_call_id"] for c in segments[3:]] == ["one", "two"]
        assert all(isinstance(json.loads(r["content"]), dict) for r in segments[3:])
        assert bool(segments[2].get("reasoning_content")) is thinking
        assert str(segments).count("本轮材料") == 1
    print(
        f"AstrBot {__version__} serialization PASS | system first | 2 tool pairs | per-call signature | thinking on/off | "
        "max_tokens forwarded by OpenAI payload:",
        "max_tokens" in request,
    )
