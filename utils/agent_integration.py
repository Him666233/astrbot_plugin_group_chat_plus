"""为自管历史的请求补齐 AstrBot 原生技能和主会话编排，不接管平台工具执行。"""

from astrbot.api import logger


async def apply_request_capabilities(context, event, req):
    """原生构建器已处理内置工具和安全指令。这里只补无 conversation 时跳过的技能。"""
    selection = event.get_extra("_gcp_persona_selection")
    event.set_extra("_gcp_persona_selection", None)
    if selection is None or req.conversation is not None:
        return "full"

    persona_id, allowed_skills = selection
    event.set_extra("_trace_persona_id", persona_id)
    config = context.get_config(umo=event.unified_msg_origin)
    runner = config.get("agent", {}).get("config", {})
    mode = runner.get("misc", {}).get("tool_schema_mode", "full")
    if runner.get("subagents", {}).get("enabled"):
        event.set_extra("_gcp_native_session", event.unified_msg_origin)

    try:
        from astrbot.core.astr_agent_runtime.main_agent.persona import apply_skills

        settings = dict(config.get("provider_settings", {}))
        settings["plugin_set"] = (
            event.plugins_name
            if event.plugins_name is not None
            else config.get("plugin_set", ["*"])
        )
        settings["disabled_plugins"] = config.get("disabled_plugins", [])
        await apply_skills(req, settings, context, event, allowed_skills=allowed_skills)
    except Exception as exc:
        logger.warning(f"跳过本次技能提示，平台技能服务不可用: {exc}")
    return mode


async def bind_delegation(context, event, run_context):
    """在运行时已确定主会话后才允许平台装配子代理。只读既有会话，不创建或切换。"""
    origin = event.unified_msg_origin
    if event.get_extra("_gcp_native_session") != origin:
        return
    owner = run_context.context
    if (
        getattr(owner, "event", None) is not event
        or getattr(owner, "context", None) is not context
        or getattr(owner, "is_subagent", False)
        or event.get_extra("_subagent_wakeup") is not None
    ):
        return
    event.set_extra("_gcp_native_session", None)
    runtime = getattr(owner, "_runtime", None)
    session = getattr(owner, "agent_session", None)
    if (
        not runtime
        or not session
        or session.runtime != "astrbot"
        or not session.session_id
    ):
        return

    from astrbot.core.agent.message import Message
    from astrbot.core.agent.tool import ToolSet
    from astrbot.core.astr_agent_runtime.main_agent import subagent
    from astrbot.core.astr_agent_runtime.subagents.context import SubAgentContext
    from astrbot.core.provider.entities import ProviderRequest

    tools = run_context.tools
    if tools is None or isinstance(owner, SubAgentContext):
        return
    manager = context.conversation_manager
    current = await manager.get_curr_conversation_id(origin)
    if current != session.session_id:
        return
    conversation = await manager.get_conversation(origin, current)
    if (
        not conversation
        or conversation.cid != current
        or conversation.user_id != origin
    ):
        return

    # 临时请求只交给平台装配器，绝不传给模型或历史写入器。
    staging = ProviderRequest(conversation=conversation, func_tool=ToolSet())
    if not await subagent.apply_subagents(staging, context, event, runtime=runtime):
        return
    if not staging.func_tool.tools:
        return
    await subagent.begin_main_agent(run_context, conversation_id=current, tools=tools)
    if not isinstance(run_context.context, SubAgentContext):
        return
    tools.merge(staging.func_tool)
    if staging.system_prompt:
        messages = run_context.messages
        if (
            messages
            and messages[0].role == "system"
            and isinstance(messages[0].content, str)
        ):
            messages[0].content += staging.system_prompt
        else:
            messages.insert(0, Message(role="system", content=staging.system_prompt))
