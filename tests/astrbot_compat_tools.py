"""只由独立兼容试验调用。使用真实权限包装、工具目录、协议和插件身份。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


async def exercise_tools(ctx, event):
    from astrbot import __version__
    from astrbot.api.agents import FunctionTool
    from astrbot.core.provider import func_tool_manager as registry
    from astrbot.core.star.star import StarMetadata, star_map
    from astrbot.core.utils.plugin_scope import current_plugin_id, plugin_scope

    from ..common.agents.actions import Actions
    from ..common.models.reply_config import ToolConfig
    from ..common.models.reply_round import Advice
    from ..common.platform.llm_client import Call
    from ..common.platform.persona_reader import Persona
    from ..common.platform.tool_catalog import available
    from ..common.tools.external import ExternalTools

    manager = registry.FunctionToolManager()
    path = "data.plugins.qa_lookup.main"
    owner = StarMetadata()
    owner.name, owner.author = "qa_lookup", "platform_test"
    star_map[path] = owner
    received = []

    async def lookup(caller, *, value):
        received.append((current_plugin_id.get(), caller, value))
        return f"结果 {value}"

    policy = ToolConfig(
        enable_plugin_tools=True,
        enable_platform_tools=True,
        allowed_tools=("qa_query", "qa_admin", "qa_official", "qa_background"),
    )
    spec = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    for name in policy.allowed_tools:
        manager.func_list.append(
            FunctionTool(
                name=name,
                description="模拟查询",
                is_background_task=name == "qa_background",
                parameters=spec,
                handler=lookup,
                handler_module_path=(None if name == "qa_official" else path),
            )
        )
    settings = SimpleNamespace(get_async=AsyncMock(return_value={}))
    legacy = AsyncMock(return_value={"_default": {"qa_admin": "admin"}})
    try:
        with (
            patch.object(ctx, "get_llm_tool_manager", return_value=manager),
            patch.object(ctx, "get_all_stars", return_value=[owner]),
            patch.object(registry, "legacy_setting", legacy),
            patch.object(registry, "sp", settings),
            plugin_scope("qa/chat_plus"),
        ):
            entries = available(ctx, event, policy, Persona(), None)
            # 4.30.4 的权限包装器不镜像后台标记，4.30.5 已镜像。两边都不能暴露后台工具。
            assert set(entries) == set(policy.allowed_tools) - {"qa_background"}, entries
            group = ExternalTools(ctx, event, policy, Persona(), None, entries, 1, lambda: True)
            agent = Actions("AI2", Advice({1: 50}, 1), 1500, external=group)
            assert len(agent.schemas().tools) == 4
            outputs = await agent.perform(
                [
                    Call("a", "qa_query", {"value": 1}),
                    Call("b", "qa_official", {"value": 2}),
                    Call("c", "qa_admin", {"value": 3}),
                ]
            )
            assert [r.get("工具结果") for r in outputs] == ["结果 1", "结果 2", None], outputs
            assert "权限" in outputs[2]["错误"]
            assert received == [(owner.plugin_id, event, 1), ("qa/chat_plus", event, 2)], received
            assert current_plugin_id.get() == "qa/chat_plus"
            assert "错误" in (await agent.perform([Call("d", "qa_query", {"value": False})]))[0]
            owner.activated = False
            assert "错误" in (await agent.perform([Call("e", "qa_query", {"value": 4})]))[0]
            assert len(received) == 2
            print(f"AstrBot {__version__} tools PASS | plugin scope | native | denied admin/background | schema | disabled")
    finally:
        star_map.pop(path, None)
