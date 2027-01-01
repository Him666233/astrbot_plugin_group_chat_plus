"""群聊历史的来源核验。只验证事件携带的 UMO，不改写会话，也不查询平台。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..common.models.cache_message import CACHE_SCOPE_GROUP
from ..common.utils.history_session import get_history_session
from ..common.utils.log_alerts import log_degradation, log_recovery
from ..common.utils.log_context import current_event_log
from ..common.utils.logging import log_detail


_ONEBOT_PLATFORMS = {"aiocqhttp", "onebot", "onebot_v11", "onebot-v11", "onebotv11"}


@dataclass(frozen=True, slots=True)
class GroupHistorySource:
    """一次校验后同时保留官方 UMO 和独立群号，排队及解析结束时重新核对两者。"""

    umo: str
    group_id: str
    # 仅 OneBot 有交叉核验过的包装和 raw 字段。跨等待点也要比较 getter 缺失时的证据。
    verified_sender: str = ""
    verified_bot: str = ""


class _OriginConflict(ValueError):
    """只携带固定原因，避免将事件、原文、账号或异常详情写入警告日志。"""


def _field(source: Any, name: str) -> Any:
    """兼容 AstrBot 消息对象和 OneBot 原始字典，字段访问异常由总入口拒绝。"""

    if isinstance(source, dict):
        # 与公共消息读取器一致，直接读取原始字典，避免代理重写 get 后隐藏冲突字段。
        return dict.get(source, name)
    if isinstance(source, Mapping):
        return source.get(name)
    return getattr(source, name, None)


def _getter(event: Any, name: str) -> Any:
    """只调用事件的公开同步 getter。旧适配器缺少某个方法时仍可用其他独立字段。"""

    method = getattr(event, name, None)
    return method() if callable(method) else None


def _consistent_id(label: str, *values: Any) -> str:
    """比较同一标识的不同来源。数字和对应字符串视为相同，绝不忽略明确冲突。"""

    result = ""
    for value in values:
        if value is None or value == "":
            continue
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise _OriginConflict(f"{label}格式无效")
        current = str(value)
        if not current.strip() or (result and result != current):
            raise _OriginConflict(f"{label}不一致")
        result = current
    return result


def _check_message_type(event: Any, message: Any) -> None:
    """UMO 可被上游重新赋值，群聊类型还需与实际消息相符。"""

    if _getter(event, "is_private_chat"):
        raise _OriginConflict("事件属于私聊")
    for kind in (_getter(event, "get_message_type"), _field(message, "type")):
        if getattr(kind, "value", kind) in ("FriendMessage", "OtherMessage", "private"):
            raise _OriginConflict("消息类型与群聊不符")


def _check_onebot_session(
    event: Any, message: Any, group: str, session: str,
) -> tuple[str, str, str]:
    """核对 aiocqhttp 的普通群号和开启隔离后的「发送者ID_群号」。"""

    # 只读外层原始事件。群成员加入通知的 user_id 是成员，operator_id 不能作为发送者。
    raw = _field(message, "raw_message")
    if _field(raw, "message_type") == "private":
        raise _OriginConflict("OneBot 原始消息属于私聊")
    group = _consistent_id("群号", group, _field(raw, "group_id"))
    if not group:
        raise _OriginConflict("缺少可独立核对的群号")
    bot = _consistent_id(
        "机器人账号", _getter(event, "get_self_id"), _field(message, "self_id"), _field(raw, "self_id")
    )
    sender = _consistent_id(
        "发送者", _getter(event, "get_sender_id"), _field(_field(message, "sender"), "user_id"),
        _field(raw, "user_id"), _field(_field(raw, "sender"), "user_id"),
    )
    if session != group and (not sender or session != f"{sender}_{group}"):
        raise _OriginConflict("OneBot 会话与群号或隔离成员不符")
    # 4.30.4 隔离时只改 event.session，原始包装对象的 session_id 仍可能是裸群号。
    original = _consistent_id("原始会话", _field(message, "session_id"))
    if original and original not in (group, session):
        raise _OriginConflict("原始会话与群号不符")
    return group, sender, bot


def _check_origin(event: Any, origin: str) -> GroupHistorySource:
    """交叉核对平台实例、事件会话及群号，不把非 OneBot 自定义会话拆成 QQ 标识。"""

    platform, _, session = origin.split(":", 2)
    _consistent_id("平台实例", platform, _getter(event, "get_platform_id"))
    # get_session_id 与 UMO 可能来自同一对象，不能只凭两者相等就认定群号正确。
    declared = _getter(event, "get_session_id")
    _consistent_id("事件会话", session, declared)
    message = _field(event, "message_obj")
    _check_message_type(event, message)
    group = _consistent_id(
        "群号", _getter(event, "get_group_id"), _field(message, "group_id"),
        _field(_field(message, "group"), "group_id"),
    )
    name = _consistent_id("平台名称", _getter(event, "get_platform_name")).strip().casefold()
    if name in _ONEBOT_PLATFORMS:
        return GroupHistorySource(origin, *_check_onebot_session(event, message, group, session))
    if not group:
        raise _OriginConflict("缺少可核对的群聊来源")
    if not declared:
        # 旧事件缺少正式会话 getter 时，只能核对明确的数字群号。保留其他平台复合会话原样。
        if group.isdecimal() and session.isdecimal() and group != session:
            raise _OriginConflict("数字群号与会话不符")
    return GroupHistorySource(origin, group)


def resolve_history_source(event: Any, logger: Any = None) -> GroupHistorySource | None:
    """核实会话与来源。失败时跳过历史写入与清理，不阻断群聊回复。"""

    origin = get_history_session(event, CACHE_SCOPE_GROUP)
    if not origin:
        log_detail(logger, "[ChatPlus] 缺少有效群聊 UMO，跳过历史写入与清理")
        return None
    # 同一会话的多次回调可合并告警，独立核验没有接收器上下文，逐次提供诊断。
    scope = origin if current_event_log() is not None else None
    try:
        source = _check_origin(event, origin)
    except _OriginConflict as exc:
        # 本模块的冲突原因仅含固定字段名，不含平台传来的值。
        log_degradation(logger, "群聊来源核验", scope, "%s，已跳过群聊历史写入与清理", str(exc))
        return None
    except Exception as exc:
        log_degradation(logger, "群聊来源核验", scope, "来源不可读，跳过历史写入与清理: %s", exc)
        return None
    log_recovery(logger, "群聊来源核验", scope)
    return source


def get_group_history_origin(event: Any, logger: Any = None) -> str:
    """回复输入只携带已交叉核对过的官方会话标识。"""

    source = resolve_history_source(event, logger)
    return source.umo if source else ""
