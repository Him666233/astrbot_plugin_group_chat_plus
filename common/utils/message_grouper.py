"""通用内存分组工具，供需要按条数一次性交出整组的调用方使用。

历史已改为数据库内逐条定位和提交，绝不通过此缓冲等待凑满或触发回复。
"""

from __future__ import annotations

from typing import Any


class MessageGrouper:
    """按固定条数累积消息，并在凑满一组时交出该组。

    调用方每收到一条消息就调用一次 ``add_message``：返回 None 表示还没凑满，缓冲继续持有；
    返回一组消息表示这一组已经完整，缓冲同时被清空，下一组从下一条消息重新开始计数。

    实例不保证线程安全：它服务于单条消息处理链，群聊与私聊应各自持有独立实例。
    """

    def __init__(self, messages_per_group: int) -> None:
        """创建分组缓冲。

        参数:
            messages_per_group: 每组消息条数。非整数或小于 1 的取值一律按 1 处理，即退化为
                "每条消息自成一组的模式"，避免出现永远凑不满一组的分组。群聊与私聊传入的
                值来自各自的配置读取结果，本类不再二次读取配置。
        """

        # 条数在这里收敛成不小于 1 的整数：配置层已经夹紧到 1..200，这里只做最后一道防御，
        # 保证这个对象即使被直接构造，也不会出现"永远返回 None"的分类。
        self._messages_per_group = _normalize_messages_per_group(messages_per_group)
        # _pending 保存尚未凑满一组的消息，元素顺序就是消息到达顺序（竖排自上而下）。
        self._pending: list[Any] = []

    @property
    def messages_per_group(self) -> int:
        """当前生效的每组条数，已收敛为不小于 1 的整数。"""

        return self._messages_per_group

    @property
    def pending_count(self) -> int:
        """尚未凑满一组的待处理消息条数，用于观测"当前读到第几条"。"""

        return len(self._pending)

    def next_index(self) -> int:
        """返回下一条消息在组内的序号（从 1 开始）。

        调用方用它给消息分配"块内唯一 ID"，而不是自己去读 ``pending_count``：
        序号语义属于分组工具本身，将来即使内部缓冲结构变化，调用方也不会算错。
        本方法只报告"下一条会是第几条"，不改变缓冲。
        """

        return len(self._pending) + 1

    def add_message(self, message: Any) -> tuple[Any, ...] | None:
        """加入一条消息，并在凑满一组时把该组交出去。

        参数:
            message: 本次到达的消息对象；本方法原样保存，不做转换、解析或改写。

        返回:
            凑满一组时返回按到达顺序排列的不可变 tuple，同时清空待处理缓冲；
            尚未凑满时返回 None，表示调用方应继续等待下一条消息。
        """

        self._pending.append(message)
        if len(self._pending) < self._messages_per_group:
            # 还没到配置条数：本方法不交出任何东西，让调用方继续累积。
            return None

        # 凑满一组：先把当前缓冲整体交给调用方，再换一个新的空列表。
        # 这里换成新列表而不是原地 clear，是为了让已经交出去的这一组不被后续消息影响。
        group = tuple(self._pending)
        self._pending = []
        return group

    def clear(self) -> None:
        """丢弃尚未凑满一组的待处理消息，让下一组重新计数。

        用于调用方明确要放弃当前半组的场景，例如会话被重置。已经交出去的组不受影响。
        """

        self._pending.clear()


def _normalize_messages_per_group(value: Any) -> int:
    """把传入的每组条数收敛成不小于 1 的整数。

    非法输入（None、无法转成整数的字符串、列表等）和小于 1 的取值都按 1 处理，语义是
    "每条消息自成一组的模式"，而不是静默套用某个业务默认值；真正的范围限制在配置读取层。
    """

    try:
        normalized = int(value)
    except (TypeError, ValueError):
        # 类型或格式错误时退化为每组 1 条：分组仍然照常返回，不会卡住调用方。
        return 1
    if normalized < 1:
        # 0 和负数无法构成有效分组，按最小可用的每组 1 条处理。
        return 1
    return normalized
