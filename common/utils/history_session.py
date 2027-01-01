"""只用 AstrBot 的公开 UMO 标识会话，不把群号、用户 ID 或模型对话 ID 当作会话。"""

from __future__ import annotations

import asyncio
from typing import Any
from weakref import WeakValueDictionary

from ..models.cache_message import CACHE_SCOPE_GROUP, CACHE_SCOPE_PRIVATE


# 对应 AstrBot MessageType 的公开值。目录名只允许这两个内部常量。
_MESSAGE_TYPES = {
    CACHE_SCOPE_GROUP: "GroupMessage",
    CACHE_SCOPE_PRIVATE: "FriendMessage",
}


def validate_history_session(scope: str, conversation_id: str) -> None:
    """校验会话归属及 UMO 结构，拒绝空标识、错误归属和不完整的会话。"""

    if not isinstance(scope, str) or scope not in _MESSAGE_TYPES:
        raise ValueError("历史记录的会话类型无效")
    if not isinstance(conversation_id, str):
        raise ValueError("历史记录需要字符串形式的 AstrBot UMO")

    # 与 MessageSession.from_str 一样只分割前两个冒号。平台的会话段可含更多冒号，
    # 也可能随“隔离对话”变化，不能用原始群号覆盖它或自行拆解其中的成员信息。
    parts = conversation_id.split(":", 2)
    if len(parts) != 3 or not parts[0].strip() or not parts[2].strip():
        raise ValueError("历史记录的 AstrBot UMO 不完整")
    if parts[1] != _MESSAGE_TYPES[scope]:
        raise ValueError("历史记录的 AstrBot UMO 与会话类型不匹配")


def get_history_session(event: Any, scope: str) -> str:
    """返回事件原始 UMO，缺失、不可读或不匹配时跳过收集，不合并到默认会话。"""

    try:
        origin = event.unified_msg_origin
        validate_history_session(scope, origin)
    except Exception:
        # 动态属性本身也可能抛错。只跳过本次历史记录，不影响正常的消息管线。
        return ""
    return origin


# 弱引用避免闲置会话常驻。锁属于当前事件循环，不能把另一个循环上的等待者唤醒。
_ACTIVE_LOCKS: WeakValueDictionary[tuple[int, str, str], asyncio.Lock] = WeakValueDictionary()


def history_lock(scope: str, conversation_id: str) -> asyncio.Lock:
    """同一循环内按接收顺序串行解析、入库；不同会话的慢查询互不占锁。"""

    validate_history_session(scope, conversation_id)
    key = (id(asyncio.get_running_loop()), scope, conversation_id)
    return _ACTIVE_LOCKS.setdefault(key, asyncio.Lock())
