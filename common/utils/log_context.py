"""只给异步回调携带日志关联号，不读取用户正文和平台 ID。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from itertools import count
from typing import Iterator


_numbers = count(1)


@dataclass(slots=True)
class EventLog:
    """同一事件的多个回调共享编号和已提醒项，业务状态不依赖它们。"""

    number: int = field(default_factory=_numbers.__next__)
    warned: set[tuple] = field(default_factory=set)


_active: ContextVar[EventLog | None] = ContextVar("chat_plus_event_log", default=None)


@contextmanager
def event_log(trace: EventLog) -> Iterator[None]:
    """异常、取消和嵌套回调都恢复原上下文。"""

    token = _active.set(trace)
    try:
        yield
    finally:
        _active.reset(token)


def current_event_log() -> EventLog | None:
    """非事件任务（如启动、配置校验）不分配事件编号。"""

    return _active.get()
