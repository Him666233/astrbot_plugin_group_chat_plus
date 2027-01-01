"""普通群回复的到达顺序。只约束同一账号同一会话，不介入窗口收集和 Smart 合批。"""

import asyncio
from dataclasses import dataclass, field


@dataclass
class _Turn:
    contended: bool
    ready: asyncio.Event = field(default_factory=asyncio.Event)


class ReplyOrder:
    """同一事件循环内同步登记和释放，超时或取消的中间项不会提前唤醒下一项。"""

    def __init__(self):
        self._queues: dict[str, dict[str, _Turn]] = {}
        self._closed = False

    def close(self):
        """旧实例热重载时唤醒全部等候者，按取消处理。"""
        self._closed = True
        for queue in self._queues.values():
            for turn in queue.values():
                turn.ready.set()
        self._queues.clear()

    def arrive(self, chat_id: str, message_id: str):
        if self._closed:
            return
        queue = self._queues.setdefault(chat_id, {})
        if message_id not in queue:
            turn = _Turn(bool(queue))
            queue[message_id] = turn
            if not turn.contended:
                turn.ready.set()

    async def wait(self, chat_id: str, message_id: str, timeout: float) -> tuple[bool, bool]:
        """返回能否继续以及是否需要刷新历史。"""
        turn = self._queues.get(chat_id, {}).get(message_id)
        if turn is None:
            return False, False
        if not turn.ready.is_set():
            try:
                await asyncio.wait_for(turn.ready.wait(), max(0.0, timeout))
            except asyncio.TimeoutError:
                return False, True
        return not self._closed, turn.contended

    def leave(self, chat_id: str, message_id: str):
        queue = self._queues.get(chat_id)
        if not queue:
            return
        head = next(iter(queue))
        queue.pop(message_id, None)
        if not queue:
            del self._queues[chat_id]
        elif head == message_id:
            next(iter(queue.values())).ready.set()
