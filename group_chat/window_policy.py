"""单条轮次的时间边界。当前不启用消息合并窗口。"""


def queue_deadline(ticket, policy):
    """用单调时钟固定等待截止点，后来消息不会重置先到者的时限。"""

    return ticket.entered + policy.wait_timeout_seconds
