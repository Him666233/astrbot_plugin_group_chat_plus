"""仅在同一个平台事件的多个回调之间复用结果。事件释放时同时释放状态。"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import wraps
from typing import Any
from weakref import ref

from ..common.utils.log_context import EventLog, event_log
from ..common.models.reply_round import Delivery
from .history_handoff import CollectedMessage
from .history_origin import GroupHistorySource


@dataclass(slots=True)
class EventState:
    """保存指令判定和解析出口，不持有 event、组件链或历史消息。"""

    command: bool = False
    claimed: bool = False
    pending: Delivery | None = None
    collected: bool = False
    source: GroupHistorySource | None = None
    collection: CollectedMessage | None = None
    trace: EventLog = field(default_factory=EventLog)


def trace_event(handler):
    """给接收器的回调设置同一事件的匿名编号。不能弱引用时只关联本次调用。"""

    @wraps(handler)
    async def traced(receiver, event):
        state = receiver._handoff.state_for(event)
        with event_log(state.trace if state is not None else EventLog()):
            return await handler(receiver, event)

    return traced


class EventHandoff:
    """按对象身份隔离，避免平台复用消息 ID 或事件自定义相等判断导致串线。"""

    def __init__(self) -> None:
        """弱引用让被其他处理器提前结束传播的事件也能自动回收。"""

        self._entries: dict[int, tuple[ref, EventState]] = {}

    def existing(self, event: Any) -> EventState | None:
        """全局发送后钩子只允许查找，不给私聊或其他插件的事件创建状态。"""

        entry = self._entries.get(id(event))
        return entry[1] if entry and entry[0]() is event else None

    def state_for(self, event: Any) -> EventState | None:
        """仅对仍存活的同一对象复用。无法弱引用的旧代理由低优先级入口单次收集。"""

        key = id(event)
        previous = self.existing(event)
        if previous is not None:
            return previous

        def release(reference: ref) -> None:
            """对象 ID 再利用时不清理新事件。"""

            current = self._entries.get(key)
            if current and current[0] is reference:
                self._entries.pop(key, None)

        try:
            reference = ref(event, release)
        except TypeError:
            return None
        state = EventState()
        self._entries[key] = (reference, state)
        return state
