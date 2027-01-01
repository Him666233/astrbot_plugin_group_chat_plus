"""历史中的来源、时间与身份转换。只用记录标识判重，正文不参与比较。"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from tempfile import NamedTemporaryFile
from weakref import WeakValueDictionary

from astrbot.api.all import AstrBotMessage, MessageMember, MessageType

from .session_scope import raw_id

# 旧版 MessageProcessor 写入的时间/身份前缀。只在展示时避免再次补前缀，
# 绝不把用户正文中的 ID 当作平台提供的身份或权限依据。
_TIME_PREFIX = re.compile(
    r"^\s*\[\d{4}-\d{2}-\d{2} (?:周[一二三四五六日] )?\d{2}:\d{2}:\d{2}\]"
)
_SENDER_PREFIX = re.compile(
    r"^\s*[^\r\n]{1,160}?\(ID:\s*([^()\r\n]{1,128})\)(?=[:：\s]|$)"
)


# 平台按 UMO 选择对话，同一实例的多机器人可能共用一个 UMO。
# 此处只隔离插件读写，既不改变 UMO，也不声称能识别未标明接收账号的旧记录。
_receivers: dict[str, str | None] = {}
_save_locks = WeakValueDictionary()


def note_receiver(origin: str, bot_id: str) -> None:
    if not origin or not bot_id:
        return
    receiver = str(bot_id)
    if _receivers.setdefault(origin, receiver) != receiver:
        _receivers[origin] = None


def shared_origin(origin: str) -> bool:
    return origin in _receivers and _receivers[origin] is None


def own_records(history: list[dict], origin: str, bot_id: str) -> list[dict]:
    """多号共用同一个 UMO 时，不能把无归属的原生或旧记录指派给任一账号。"""
    note_receiver(origin, bot_id)
    for row in history:
        note_receiver(origin, row.get("_chatplus_self_id"))
    if not shared_origin(origin) and bot_id:
        return history
    return [
        row for row in history if row.get("_chatplus_self_id", "") == str(bot_id or "")
    ]


def limit_records(
    history: list[dict], limit: int, origin: str, bot_id: str
) -> list[dict]:
    """多号共用会话时只裁剪自己写入的记录，不能淘汰另一账号的存档。"""
    own = own_records(history, origin, bot_id)
    if own is history:
        return history[-limit:]
    discard = {id(item) for item in own[:-limit]}
    return [row for row in history if id(row) not in discard]


def serialize_save(method):
    """串行执行插件内同一 UMO 的读改写，和平台的版本冲突校验配合。"""
    signature = inspect.signature(method)

    @wraps(method)
    async def save(*args, **kwargs):
        arguments = signature.bind(*args, **kwargs).arguments
        event = arguments.get("event")
        origin = arguments.get("unified_msg_origin") or getattr(
            event, "unified_msg_origin", ""
        )
        if not origin:
            return False
        lock = _save_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            return await method(*args, **kwargs)

    return save


@contextmanager
def replace_text_file(path: Path):
    """同目录独占临时文件，完整写入并关闭后再替换，失败保留原文件。"""
    stream = NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    )
    temporary = Path(stream.name)
    try:
        with stream:
            yield stream
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def existing_prefixes(text: str, sender_id: str = "") -> tuple[bool, bool]:
    stamp = _TIME_PREFIX.match(text)
    body = text[stamp.end() :] if stamp else text
    sender = _SENDER_PREFIX.match(body)
    # 正文里出现其他人的 ID，不能据此隐藏真实发言人的身份。
    known = sender_id and sender_id != "unknown"
    return bool(stamp), bool(
        sender and (not known or sender[1].strip() == str(sender_id))
    )


def epoch(value) -> float:
    """读取平台时间或插件存档秒值。无时区的数据库日期使用 UTC，未知值为 0。"""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.timestamp()
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(result) or result <= 0:
        return 0.0
    return result / 1000 if result >= 1e12 else result


def read_history(conversation, origin: str) -> list[dict]:
    """只接受当前会话的完整数组。读取失败时禁止用空历史覆盖已有会话。"""
    if conversation is None:
        raise ValueError("所选对话不存在")
    owner = getattr(conversation, "user_id", None)
    if owner and owner != origin:
        raise ValueError("所选对话与当前会话不匹配")
    history = getattr(conversation, "history", None)
    if history is None:
        history = getattr(conversation, "content", None)
    if isinstance(history, str):
        history = json.loads(history)
    if not isinstance(history, list) or not all(
        isinstance(item, dict) for item in history
    ):
        raise ValueError("对话存档格式无效")
    return list(history)


def record_id(item: dict) -> str:
    """保留平台/插件的来源标识。对没有标识的旧记录不作猜测。"""
    return str(item.get("source_event_id") or item.get("message_id") or "")


def unseen_cache(history: list[dict], cached: list[dict]) -> list[dict]:
    seen = {record_id(row) for row in history}
    result = []
    for row in cached or ():
        if not isinstance(row, dict) or not row.get("content"):
            continue
        key = record_id(row)
        if key and key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def entry(
    role, content, timestamp, *, message_id="", sender_id="", sender_name="", self_id=""
) -> dict:
    """保持 role/content 不变，同时让下一次读取具有可核对的来源信息。"""
    result = {"role": role, "content": content}
    if self_id:
        result["_chatplus_self_id"] = str(self_id)
    if stamp := epoch(timestamp):
        result["timestamp"] = stamp
    if message_id:
        result["message_id"] = str(message_id)
    if sender_id or sender_name:
        result["sender"] = {
            "user_id": str(sender_id or ""),
            "nickname": str(sender_name or ""),
        }
    return result


def cache_entry(item: dict, content, *, self_id="") -> dict:
    return entry(
        "assistant" if item.get("role") == "assistant" else "user",
        content,
        item.get("message_timestamp") or item.get("timestamp"),
        message_id=record_id(item),
        sender_id=item.get("sender_id"),
        sender_name=item.get("sender_name"),
        self_id=self_id,
    )


def to_message(
    item, to_text, platform_name: str, is_private: bool, chat_id: str, bot_id: str
) -> AstrBotMessage | None:
    """新旧 conversations 共用读取逻辑。工具调用、系统提示和空记录不进入群聊正文。"""
    role = item.get("role")
    if role not in ("user", "assistant") or item.get("tool_calls"):
        return None
    text = to_text(item.get("content"))
    if not text:
        return None
    msg = AstrBotMessage()
    msg.message_str = text
    msg.timestamp = epoch(item.get("timestamp") or item.get("ts") or item.get("time"))
    msg.platform_name = platform_name
    msg.type = MessageType.FRIEND_MESSAGE if is_private else MessageType.GROUP_MESSAGE
    if not is_private:
        msg.group_id = raw_id(chat_id)
    msg.session_id = raw_id(chat_id)
    msg.self_id = bot_id
    msg.message_id = record_id(item) or str(item.get("id") or item.get("mid") or "")
    sender = item.get("sender")
    sender = sender if isinstance(sender, dict) else {}
    if role == "assistant":
        msg.sender = MessageMember(user_id=str(bot_id), nickname="AI")
    else:
        uid = next(
            (sender[k] for k in ("user_id", "id", "uid", "qq", "uin") if sender.get(k)),
            None,
        )
        name = sender.get("nickname") or sender.get("name") or item.get("sender_name")
        msg.sender = MessageMember(
            user_id=str(uid or item.get("sender_id") or ""),
            nickname=str(name or ""),
        )
    return msg


def delivery_keys(item) -> set[str]:
    """同一次消息既可能在本地缓存，也可能已经由平台写入数据库。"""
    if isinstance(item, dict):
        source = record_id(item)
        row = item.get("platform_history_id")
    else:
        source = getattr(item, "message_id", None)
        row = getattr(item, "platform_history_id", None)
    keys = set()
    if source:
        keys.add(str(source))
    if row:
        keys.add(f"official_{row}")
    return keys


def combine(history: list, cached: list) -> tuple[list, int]:
    """同一标识仅取一次。缺标识、同秒同文和不同原生 ID 都保留。"""
    result = list(history)
    seen = set()
    native_positions = {}
    for index, item in enumerate(history):
        seen.update(delivery_keys(item))
        row = getattr(item, "platform_history_id", None)
        if row and getattr(item, "message_id", None) == f"official_{row}":
            native_positions[row] = index
    skipped = 0
    for item in cached:
        keys = delivery_keys(item)
        if seen.intersection(keys):
            # 原生群历史只保留图片占位符。已确认是同一行时，使用插件处理后的
            # 图文和引用，同时保留平台行标识，避免下一次拼接再出现一份。
            row = getattr(item, "platform_history_id", None)
            if row in native_positions and getattr(item, "_chatplus_pending", False):
                result[native_positions.pop(row)] = item
                seen.update(keys)
            skipped += 1
            continue
        seen.update(keys)
        result.append(item)
    if cached:
        result.sort(key=lambda msg: epoch(getattr(msg, "timestamp", 0)))
    return result, skipped
