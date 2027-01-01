"""按可复核事实逐条评分。分数用于排序，不是概率。"""

from ..common.models.reply_round import Grade


def grade(candidate, policy, continued, cooling):
    text = candidate.plain
    signals = (
        ("基础", policy.base, True),
        ("点名", policy.mention, candidate.mentioned),
        ("引用", policy.quoted, candidate.quoted),
        ("称呼", policy.named, bool(policy.names) and text.startswith(policy.names)),
        (
            "提问",
            policy.question,
            any(token in text for token in ("？", "?", "请问", "怎么", "帮忙", "能否", "吗", "几点")),
        ),
        ("补充", policy.follow_up, continued),
        (
            "已解决",
            -policy.resolved,
            any(token in text for token in ("解决了", "不用了", "找到了", "不用回")),
        ),
        ("其他人", -policy.directed_elsewhere, candidate.other and not candidate.mentioned),
        ("冷却", -policy.cooldown, cooling and not candidate.mentioned),
    )
    active = [(label, value) for label, value, matched in signals if matched]
    return Grade(max(0, min(100, sum(v for _, v in active))), tuple(k for k, _ in active))
