"""只在验证过的宿主上通知模型响应钩子。不调用平台 Agent，不派发模拟工具动作。"""

from ..tools.send_text import proposal
from ..utils.logging import log_always, log_detail
from .host_version import supports_native_bridges


def _bridge():
    """已核验的两个版本都没有公开派发器。只在这里使用主 Agent 的响应委托。"""

    if not supports_native_bridges():
        return None
    from astrbot.api.agents import AstrAgentContext, ContextWrapper
    from astrbot.api.event import MessageChain
    from astrbot.api.provider import LLMResponse
    from astrbot.core.astr_agent_runtime.hooks import MainAgentHooks

    hooks = MainAgentHooks()
    if not callable(getattr(hooks, "on_llm_response", None)):
        raise RuntimeError("宿主缺少最终响应委托")
    return hooks, ContextWrapper, AstrAgentContext, LLMResponse, MessageChain


async def notify_response(context, event, delivery, policy, logger):
    """只给最终文字发一次通知。派发开始后禁止重试，避免已执行的插件再次写入或动作。"""

    intent = delivery.proposal
    if not policy.compatibility.notify_llm_response:
        return intent.text
    try:
        bridge = _bridge()
        if bridge is None:
            log_detail(logger, "[ChatPlus] 当前版本未验证响应钩子，使用标准回复出口")
            return intent.text
        hooks, wrapper, agent, response_type, chain_type = bridge
        run = wrapper(context=agent(context=context, event=event, send_to_user=False))
        response = response_type(role="assistant", result_chain=chain_type().message(intent.text))
    except Exception as exc:
        log_always(
            logger, "warning", "[ChatPlus] 响应适配不可用，使用标准回复出口，原因=%s", type(exc).__name__
        )
        return intent.text

    # 此时才交给宿主。内置群历史等插件可能已经保存，后续不得再手工补记同一行。
    delivery.notified = True
    await hooks.on_llm_response(run, response)
    log_detail(logger, "[ChatPlus] 已通知平台最终模型响应钩子")
    if (
        event.is_stopped()
        or response.role != "assistant"
        or response.tools_call_name
        or response.reasoning_content
        or response.is_chunk
    ):
        return None
    chain = response.result_chain
    if chain is not None and any(
        str(getattr(c.type, "value", c.type)).lower() not in ("plain", "text") for c in chain.chain
    ):
        return None
    checked = proposal(
        {"message_no": intent.number, "text": response.completion_text},
        len(delivery.view.candidates),
        policy.reply.max_reply_length,
    )
    return checked.text if checked else None
