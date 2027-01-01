"""自管有限工具循环。没有工具调用即正常结束，模型的自由文本永远不能充当发言。"""

from ..platform.llm_client import assistant_turn, calls_of, exchange, generate
from ..platform.persona_reader import read_persona
from ..storage.ai_snapshot import compact
from ..utils.logging import log_always, log_detail
from .working_context import WorkGroup, WorkingContext, chars


def _reports(calls, outputs, remaining, used, limit):
    """调用结果按原 ID 返回。剩余预算提示只附在同批最后一条，不插入无配对的工具消息。"""

    if len(calls) != len(outputs):
        raise ValueError("工具结果未配对")
    tip = "信息足够请直接结束，避免重复调用。"
    if remaining <= 1 or used >= limit:
        tip = "预算即将耗尽，请完成必要决定并结束。"
    outputs[-1]["本轮提醒"] = {"剩余请求": remaining, "剩余工具": limit - used, "提示": tip}
    return [compact(output) for output in outputs]


async def verify_persona(context, view, platform, policy, expected):
    if expected != await read_persona(context, policy, view.source.unified_msg_origin, platform):
        raise ValueError("人格已变更，当前角色停止执行")


async def drive(context, view, platform, cfg, actions, persona, prompt, valid, logger):
    """每次都核验角色。角色不变才允许沿用工具上下文，遇到取消按原语义向上传播。"""

    role = actions.role
    policy = cfg.ai1 if role == "AI1" else cfg.ai2
    system, message = prompt
    work = WorkingContext(message)
    schemas = actions.schemas()
    schema_size = sum(len(compact([t.name, t.description, t.parameters])) for t in schemas.tools)
    limit = cfg.reply.max_context_chars - len(system) - chars(message) - schema_size
    seen = set()
    used = 0
    for step in range(1, policy.max_steps + 1):
        if not valid():
            raise ValueError("回合已停用")
        await work.compact_if_needed(
            context, view.source, cfg.compression, limit, logger, request_limit=cfg.reply.max_context_chars
        )
        messages = work.messages(actions.snapshot())
        if sum(chars(m) for m in messages[1:]) > limit:
            raise ValueError("必要上下文或完整工具批次超限")
        await verify_persona(context, view, platform, policy, persona)
        if not valid():
            raise ValueError("请求前发现回合失效")
        log_detail(
            logger, "[ChatPlus] %s 第 %d/%d 次模型请求，已使用工具=%d", role, step, policy.max_steps, used
        )
        response = await generate(context, view.source, policy, system, messages, schemas, role, logger)
        if response is None or not valid() or getattr(response, "role", None) == "err":
            raise ValueError("模型无可用结果或事件已失效")
        await verify_persona(context, view, platform, policy, persona)
        if not valid():
            raise ValueError("工具执行前事件已失效")
        calls = calls_of(response)
        if not calls:
            log_detail(
                logger,
                "[ChatPlus] %s 无新工具请求，正常结束，存在待交付动作=%s",
                role,
                bool(actions.pending),
            )
            return
        # Gemini 缺省以工具名作为 ID。跨轮可合法复用，批内仍须能唯一配对。
        if any(c.key != c.name and c.key in seen for c in calls) or used + len(calls) > policy.max_calls:
            raise ValueError("工具 ID 重复或超过累计上限")
        used += len(calls)
        seen.update(c.key for c in calls)
        log_detail(logger, "[ChatPlus] %s 校验通过，执行工具批次，数量=%d", role, len(calls))
        # 先确认所有原生调用都能完整回传，再允许触发实际操作。
        decision = assistant_turn(response, calls)
        outputs = await actions.perform(calls)
        reports = _reports(calls, outputs, policy.max_steps - step, used, policy.max_calls)
        paired = exchange(decision, calls, reports)
        work.groups.append(
            WorkGroup(
                paired,
                {
                    "请求": [{"名称": c.name, "参数": c.args, "调用号": c.key} for c in calls],
                    "结果": outputs,
                },
            )
        )
        log_detail(
            logger,
            "[ChatPlus] %s 回填工具结果=%d，已完成工作组=%d，拒绝=%d",
            role,
            len(reports),
            len(work.groups),
            sum("错误" in item for item in outputs),
        )
    # 设为 1 时也允许使用本次已经通过校验的工具决定，不自动发起额外请求。
    log_always(logger, "warning", "[ChatPlus] %s 达到请求次数限制，使用最后的有效工具状态结束", role)
