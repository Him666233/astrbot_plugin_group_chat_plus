"""在数据库写事务中检查收集策略是否已经被更新或撤销。"""

from threading import Event


class HistoryPolicyChanged(Exception):
    """旧策略失效。事务回滚后只允许仍处于启用状态的入口重新核验消息。"""


def check_revision(revoked: Event | None) -> None:
    """直接调用同步仓储时可以省略。工作线程只检查线程安全的失效标志。"""

    if revoked is not None and revoked.is_set():
        raise HistoryPolicyChanged("历史保留策略已失效")
