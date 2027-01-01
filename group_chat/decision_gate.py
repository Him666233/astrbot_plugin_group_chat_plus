"""每条消息只做一次本地放行判断。弱消息不叠加，不合并排队事件。"""

from .message_scorer import grade


def rank_window(batch, state, cfg, clock):
    """调用方已经核对全部依赖。只记录本轮新输入，重投和往轮不会增加统计。"""

    cooling = bool(state.last_delivery and clock - state.last_delivery < cfg.reply.cooldown_seconds)
    return tuple(grade(c, cfg.scoring, state.observe(c.message), cooling) for c in batch)


def allow_analysis(grades, cfg):
    return bool(grades and max(item.score for item in grades) >= cfg.scoring.threshold)
