"""评分通过后才展开额外背景，在同一窗口内只选择一次。"""

import asyncio
from dataclasses import replace
from uuid import uuid4

from ..common.models.reply_round import RoundView, VisibleBlock, VisibleMessage
from ..common.storage.reply_history import read_visible_blocks, verify_candidates
from ..common.utils.logging import log_always, log_detail
from .prompt_builder import user_material


def _only_candidates(batch):
    """当可选背景不可用时，仅用再次核验过的本轮投递，原位保留缺口。"""

    result = {}
    for number, candidate in enumerate(batch, 1):
        msg = candidate.message
        receipt = msg.history_receipt
        result.setdefault(receipt.block_id, []).append(
            VisibleMessage(receipt.message_id, msg.text, msg.sender_id, msg.received_at, number)
        )
    return tuple(VisibleBlock(key, tuple(rows)) for key, rows in result.items())


def _fit(view, budget, logger):
    """优先去掉较早的往轮副本和旧块，最终仍超限就拒绝，不截断用户原话。"""

    while len(user_material(view)) > budget:
        if view.previous:
            view = replace(view, previous=view.previous[1:])
        elif not any(m.candidate for m in view.blocks[0].messages):
            view = replace(view, blocks=view.blocks[1:])
        elif any(not m.candidate for b in view.blocks for m in b.messages):
            view = replace(view, blocks=_only_candidates(view.candidates))
        else:
            raise ValueError("本轮必要消息超过上下文预算")
        log_detail(logger, "[ChatPlus] 上下文超出预留，按完整背景单元回退")
    return view


async def freeze(repository, archive, candidates, grades, cfg, logger):
    """AI 大块与普通小块独立取数，互不填补。授权失效的候选不能因降级重新进入。"""

    source = candidates[0].message.source
    deny = cfg.blacklist_user_ids if cfg.enable_user_blacklist else ()
    try:
        blocks = await asyncio.to_thread(
            read_visible_blocks, repository, candidates, cfg.default_history_blocks, deny
        )
    except Exception as exc:
        log_always(
            logger, "warning", "[ChatPlus] 旧块不可用，复核本轮后缩小范围，原因=%s", type(exc).__name__
        )
        verified = await asyncio.to_thread(verify_candidates, repository, candidates)
        if verified != candidates or any(c.message.sender_id in deny for c in verified):
            raise ValueError("候选复核失败")
        blocks = _only_candidates(candidates)
    try:
        previous = await asyncio.to_thread(archive.recent, source, cfg.ai_history.default_rounds)
        previous = tuple(
            r for r in previous if not any(m["发言人"] in deny for b in r["历史"] for m in b["消息"])
        )
    except Exception as exc:
        log_always(logger, "warning", "[ChatPlus] AI 往轮不可用，保留普通消息，原因=%s", type(exc).__name__)
        previous = ()
    view = RoundView(source, uuid4().hex, candidates, grades, blocks, previous)
    view = _fit(view, cfg.reply.max_context_chars * 3 // 4, logger)
    log_detail(
        logger,
        "[ChatPlus] 已冻结原块=%d，AI 大块=%d，候选=%d",
        len(view.blocks),
        len(view.previous),
        len(candidates),
    )
    return view
