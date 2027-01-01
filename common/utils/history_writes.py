"""跟踪已交给工作线程的历史事务。异步取消不能让后到的消息越过未完成的写入。"""

from __future__ import annotations

import asyncio
from functools import partial
from threading import Event
from typing import Callable, TypeVar

from ..models.cache_message import HistoryReceipt
from ..storage.history_revision import check_revision

_T = TypeVar("_T")


async def _wait_for_completion(work: asyncio.Future[_T]) -> _T:
    """等待真实工作完成后再传播外层取消，连续多次 cancel 也不能提前释放会话锁。"""

    cancelled = False
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            # 下方统一读取结果，避免已被取消的调用再吞掉工作线程的异常。
            break
    if cancelled:
        if not work.cancelled():
            work.exception()
        raise asyncio.CancelledError
    return work.result()


async def finish_write(operation: Callable[..., _T], *args) -> _T:
    """独立回复库也必须等线程实际退出，避免轮次取消后写入顺序颠倒。"""

    work = asyncio.get_running_loop().run_in_executor(None, partial(operation, *args))
    return await _wait_for_completion(work)


class HistoryWrites:
    """同一接收器的不同配置版本共用跟踪表。只在所属事件循环增删任务。"""

    def __init__(self) -> None:
        """版本标记也可由工作线程读取，配置更新无需等待磁盘操作。"""

        self.revision = Event()
        self._pending: set[asyncio.Future[HistoryReceipt]] = set()
        self.closed = False

    def refresh(self) -> None:
        """撤销旧策略，未提交的操作由事务检查标志后回滚。"""

        if not self.closed:
            self.revision.set()
            self.revision = Event()

    async def submit(
        self, operation: Callable[..., HistoryReceipt], revision: Event,
    ) -> HistoryReceipt:
        """仅在线程池提交之前登记有效版本，等待过程中不允许外部直接取消底层 Future。"""

        check_revision(revision)
        loop = asyncio.get_running_loop()
        work = loop.run_in_executor(None, partial(operation, revoked=revision))
        self._pending.add(work)
        try:
            return await _wait_for_completion(work)
        finally:
            self._pending.discard(work)

    async def close(self) -> None:
        """阻止旧实例继续提交，等所有已开始的事务完成提交或回滚后再允许重载。"""

        self.closed = True
        self.revision.set()
        if self._pending:
            await _wait_for_completion(asyncio.gather(*self._pending, return_exceptions=True))
