"""群聊业务交接。仅明确接管的活跃回调能提交候选，其他解析链仍可独立使用。"""

from typing import get_args

from ..common.agents.actions import Actions
from ..common.agents.tool_loop import drive
from ..common.platform.persona_reader import read_persona
from ..common.platform.tool_catalog import available
from ..common.tools.external import ExternalTools
from ..common.utils.logging import log_detail
from .history_handoff import HistoryStatus
from .prompt_builder import build_prompt
from .reply_input import GroupChatReplyInput


async def run_group_chat_reply(reply_input: GroupChatReplyInput, *, config, logger=None, responder=None):
    """原始事件留在入口持有的临时回调中，未授权时只观察输入，不构造模型任务。"""

    status = reply_input.history_status
    if type(status) is not str or status not in get_args(HistoryStatus):
        status = "unknown"
    log_detail(
        logger,
        "[ChatPlus] 群聊回复路径已收到扁平化输入（history_status=%s，共 %d 字符）",
        status,
        len(reply_input.ai_visible_text),
    )
    if responder and config.takeover.enabled and config.reply.enabled and status == "written":
        await responder(reply_input)


async def decide(context, view, advice, cfg, platform, events, valid, logger):
    """AI2 可以直接放弃，只有最后经校验的 send_text 意向进入出口。"""

    persona = await read_persona(context, cfg.ai2, view.source.unified_msg_origin, platform)
    prompt = build_prompt("AI2", cfg.ai2, persona, view, advice)
    actions = Actions("AI2", advice, cfg.reply.max_reply_length)
    # 查询工具需要真实、单一的调用人。多人待选时无法证明请求归属，继续提供本地回复。
    if len({c.message.sender_id for c in view.candidates}) == 1:
        event = events[advice.focus - 1]
        entries = available(context, event, cfg.tools, persona, logger)
        if entries:
            actions.external = ExternalTools(
                context, event, cfg.tools, persona, logger, entries, advice.focus, valid
            )
    else:
        log_detail(logger, "[ChatPlus] 多人候选只开放文字发送，避免借用他人身份执行工具")
    await drive(context, view, platform, cfg, actions, persona, prompt, valid, logger)
    return actions.pending, persona
