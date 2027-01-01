"""受限的会话队列。使用 asyncio.Lock 的公平等待次序，不轮询，也不合并消息。"""

import asyncio
from dataclasses import dataclass, field

from ..common.models.reply_round import Candidate
from .focus_selector import event_matches
from .user_state import SessionState


@dataclass(slots=True, repr=False)
class Ticket:
    """单条消息的活跃回调。回调退出或取消后，队列不能再次使用它。"""

    event: object
    candidate: Candidate
    entered: float
    result: asyncio.Future
    deadline: float = 0.0

    def valid(self, now, logger):
        return (
            not self.result.done()
            and now < self.deadline
            and event_matches(self.event, self.candidate, logger)
        )

    def finish(self, decision=None):
        if not self.result.done():
            self.result.set_result(decision)


@dataclass(slots=True, repr=False)
class Inbox:
    """会话独占到交付结算结束。人数含正在执行的一条，等待中的取消会自动出队。"""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    state: SessionState = field(default_factory=SessionState)
    occupants: int = 0
    outlet: asyncio.Event | None = None

    @property
    def delivering(self):
        """只保留宿主出口的结束信号。未完成时不能淘汰这个会话或提前启动新轮。"""

        return self.outlet is not None and not self.outlet.is_set()
