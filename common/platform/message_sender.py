"""单个原始活跃回调提交唯一的标准模型回复。平台发送结果和提交动作分开结算。"""

import asyncio

from ..agents.tool_loop import verify_persona
from ..utils.history_writes import finish_write
from ..utils.logging import log_always, log_detail
from .conversation_adapter import synchronize
from .event_control import uncontested
from .response_bridge import notify_response


def _public_text(result):
    """只认可平台实际处理的公开文字。自动引用和点名不重放为新指令。"""

    if result is None or not result.is_llm_result():
        raise ValueError("平台响应类型不一致")
    parts = []
    for segment in result.chain:
        kind = getattr(segment.type, "value", segment.type)
        if str(kind).lower() in ("plain", "text"):
            parts.append(segment.text)
        elif str(kind).lower() not in ("at", "reply"):
            raise ValueError("消息被转换为非文字结果")
    text = "".join(parts)
    if not text.strip():
        raise ValueError("没有可核实的公开文字")
    return text


async def _same_persona(context, event, delivery, policy, logger):
    """上次决策后若有插件切换人格或平台读取失败，结束本条且不泄露角色内容。"""

    try:
        await verify_persona(
            context, delivery.view, event.get_platform_name(), policy.ai2, delivery.persona
        )
        return True
    except Exception as exc:
        log_always(
            logger, "warning", "[ChatPlus] 交付时无法确认原人格，放弃旧回复，原因=%s", type(exc).__name__
        )
        return False


async def submit(context, event, delivery, archive, policy, valid, logger):
    """只返回标准结果，不直接 event.send。最后一道授权检查不跨任何等待点。"""

    from astrbot.api.event import ResultContentType

    if delivery.closed or delivery.submitted or not valid() or not uncontested(event):
        return None
    if not await _same_persona(context, event, delivery, policy, logger) or not valid():
        return None
    await finish_write(archive.transition, delivery.view, "submitted", delivery.proposal.number)
    delivery.submitted = True
    if delivery.closed or not valid() or not uncontested(event):
        return None
    text = await notify_response(context, event, delivery, policy, logger)
    if text and delivery.notified and valid():
        # 钩子可能异步切换人格。此时只能放弃旧决定，不能重跑通知或改投其他模型。
        if not await _same_persona(context, event, delivery, policy, logger):
            return None
    if not text or not valid() or not uncontested(event):
        log_detail(logger, "[ChatPlus] 交付前被阻止、已有响应或文字不合规，放弃输出")
        return None
    result = event.plain_result(text).set_result_content_type(ResultContentType.LLM_RESULT)
    result.use_t2i(False)  # 单条文字出口，禁止受全局长文转图配置影响。
    delivery.result = result
    log_detail(logger, "[ChatPlus] 已登记文字动作，交回原事件的标准模型回复管线")
    return result


async def observe(context, event, delivery, archive, policy, logger):
    """仅发送后钩子可调用。用同一结果对象排除其他处理器的交付，不推断用户已读。"""

    if (
        delivery.closed
        or not delivery.submitted
        or delivery.result is None
        or event.get_result() is not delivery.result
    ):
        return
    delivery.closed = True
    confirmed = False
    try:
        public = _public_text(delivery.result)
        if not await finish_write(
            archive.confirm, delivery.view, delivery.proposal.number, public, policy.ai_history
        ):
            return
        confirmed = True
        log_detail(logger, "[ChatPlus] 发送调用已返回，独立大块已确认，公开字符数=%d", len(public))
        async with asyncio.timeout(10):
            outcome = await synchronize(context, event, delivery, public, policy.compatibility, logger)
        await finish_write(archive.record_sync, delivery.view, outcome)
    except Exception as exc:
        log_always(logger, "error", "[ChatPlus] 发送后记录异常，禁止补发，原因=%s", type(exc).__name__)
        if not confirmed:
            await finish_write(archive.transition, delivery.view, "unknown")
    finally:
        if not delivery.completed.done():
            delivery.completed.set_result(confirmed)
