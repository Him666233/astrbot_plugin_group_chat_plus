"""插件状态按账号和会话隔离，平台收发始终使用原始 ID。"""

from __future__ import annotations

import hashlib
import json
import re
import secrets

_SCOPE = re.compile(r"(.+)!cp[0-9a-f]{20}\Z")
_PLAIN = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
_CHAT_KEY = re.compile(r"(.+?)_(group|private)_(.+)\Z")


def split_key(key: str) -> tuple[str | None, str | None, str]:
    """平台类型可能自带下划线，不能按第一个下划线拆分。"""
    match = _CHAT_KEY.fullmatch(key)
    return match.groups() if match else (None, None, key)


def _scope(event) -> tuple[str, ...]:
    return (
        str(event.get_platform_name() or ""),
        str(event.get_platform_id() or ""),
        str(event.get_self_id() or ""),
        str(event.unified_msg_origin or ""),
    )


def _fingerprint(parts: tuple[str, ...]) -> str:
    packed = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def state_id(event) -> str:
    """本地键只用于缓存、锁和文件。少数含路径字符的 ID 编码后再落盘。"""
    if event.is_private_chat():
        return str(event.get_sender_id() or "")
    group = str(event.get_group_id() or "")
    if not group:
        return ""
    segment = group
    if not _PLAIN.fullmatch(group) or ".." in group or "_group_" in group or "_private_" in group:
        segment = "!x" + group.encode("utf-8").hex()
    return f"{segment}!cp{_fingerprint(_scope(event))[:20]}"


def raw_id(chat_id: str) -> str:
    """从内部群聊键取出原始群号，旧数据或私信的普通 ID 保持原样。"""
    value = str(chat_id)
    match = _SCOPE.fullmatch(value)
    if not match:
        return value
    segment = match[1]
    if segment.startswith("!x"):
        try:
            return bytes.fromhex(segment[2:]).decode("utf-8")
        except (UnicodeError, ValueError):
            return ""
    return segment


def source_id(event) -> str:
    """只有同一来源的原生消息 ID 可以跨事件判重，不按正文和时间猜测。"""
    cached = getattr(event, "_plugin_source_event_id", None)
    if cached:
        return cached
    native = getattr(getattr(event, "message_obj", None), "message_id", None)
    native = str(native).strip() if native is not None else ""
    if native:
        result = "msg_" + _fingerprint((*_scope(event), native))
    else:
        result = "event_" + secrets.token_hex(16)
    event._plugin_source_event_id = result
    return result


def onebot_account(event) -> int:
    """同一 OneBot 客户端可能连接多个账号，缺少账号时不能回落到默认连接。"""
    value = str(event.get_self_id() or "").strip()
    if not value.isascii() or not value.isdigit() or int(value) <= 0:
        raise ValueError("无法确定当前 OneBot 账号")
    return int(value)
