"""Chat Plus 统一按平台的完整会话来源选择人格，不建立、切换或写回会话。"""

from inspect import signature


async def session_persona(context, umo, platform_name, *, web_default=True):
    """返回平台选中的人格 ID 和可用字段；显式关闭人格时不套用默认人格。"""
    manager = context.persona_manager
    resolver = getattr(manager, "resolve_selected_persona", None)
    if not callable(resolver):
        persona = await manager.get_default_persona_v3(umo) or {}
        return persona.get("name"), persona

    arguments = {"umo": umo, "platform_name": platform_name or ""}
    # 旧平台才依赖 conversation.persona_id。4.30 的生效配置已包含会话覆盖。
    if "conversation_persona_id" in signature(resolver).parameters:
        conversation = None
        conversations = getattr(context, "conversation_manager", None)
        if conversations:
            current = await conversations.get_curr_conversation_id(umo)
            if current:
                conversation = await conversations.get_conversation(umo, current)
        arguments["conversation_persona_id"] = getattr(conversation, "persona_id", None)

    selected = await resolver(**arguments)
    persona_id, persona = selected[:2]
    if persona is None and len(selected) == 3 and selected[2] and web_default:
        from astrbot.core.astr_agent_runtime.main_agent.persona import (
            CHATUI_SPECIAL_DEFAULT_PERSONA_PROMPT,
        )

        persona = {"name": persona_id, "prompt": CHATUI_SPECIAL_DEFAULT_PERSONA_PROMPT}
    return persona_id, persona or {}


def selected_tools(context, persona, event=None):
    """按来源筛选平台权限包装后的工具，再按人格去重，不修改全局注册表。"""
    from astrbot.core.agent.tool import ToolSet
    from astrbot.core.resource_settings import resolve_tools
    from astrbot.core.star.agent_capabilities import filter_tools

    manager = context.get_llm_tool_manager()
    candidates = ToolSet(tools=manager.get_registered_tools())
    if event is not None:
        candidates = filter_tools(event, candidates)
    return ToolSet(tools=resolve_tools(persona.get("tools"), candidates.tools))
