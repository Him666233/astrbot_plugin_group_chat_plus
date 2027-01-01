"""AI1 只负责用函数调用调整权重和建议。失败时保留已核实部分，基础排序仍可用。"""

from ..common.agents.actions import Actions
from ..common.agents.tool_loop import drive
from ..common.platform.persona_reader import read_persona
from ..common.utils.log_alerts import log_degradation, log_recovery
from ..common.utils.logging import log_detail
from .focus_selector import local_advice
from .prompt_builder import build_prompt


async def analyze(context, view, cfg, platform, valid, logger):
    advice = local_advice(view.grades)
    if not cfg.ai1.enabled:
        log_detail(logger, "[ChatPlus] 未启用 AI1，使用本地排序")
        return advice
    source = view.source.unified_msg_origin
    try:
        persona = await read_persona(context, cfg.ai1, source, platform)
        actions = Actions("AI1", advice, cfg.reply.max_reply_length)
        prompt = build_prompt("AI1", cfg.ai1, persona, view, advice)
        await drive(context, view, platform, cfg, actions, persona, prompt, valid, logger)
        log_recovery(logger, "AI1", source)
    except Exception as exc:
        log_degradation(logger, "AI1", source, "保留已有合法修正或本地排序，原因=%s", type(exc).__name__)
    if not advice.suggestion:
        advice.focus = max(advice.scores, key=lambda i: (advice.scores[i], i))
    log_detail(
        logger, "[ChatPlus] 分析完成，建议候选=%d，存在建议=%s", advice.focus, bool(advice.suggestion)
    )
    return advice
