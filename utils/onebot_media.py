"""OneBot 附件补取。请求绑定当前机器人，跨会话或身份不明的返回值一律不用。"""

import asyncio
import re
from urllib.parse import urlsplit

from astrbot.api.message_components import Image, Plain, Reply

from .share_card import render_share_card


def _number(value: object, *, signed: bool = False) -> int | None:
    pattern = r"-?[0-9]{1,20}" if signed else r"[0-9]{1,20}"
    text = str(value or "").strip()
    return (int(text) or None) if re.fullmatch(pattern, text) else None


def image_from_segment(data: dict) -> Image | None:
    """原始返回值不是适配器已解析的组件，不能把 file/path 当作本地路径。"""
    for key in ("url", "file"):
        value = data.get(key)
        if (not isinstance(value, str) or len(value) > 8192
                or not value.startswith(("https://", "http://"))):
            continue
        if re.search(r"[\x00-\x20\\\x7f]", value):
            continue
        try:
            url = urlsplit(value)
            if (
                url.scheme not in {"https", "http"}
                or url.username is not None
                or url.port not in (None, 80, 443)
                or not url.hostname
                or not url.hostname.endswith((".qpic.cn", ".qlogo.cn", ".gtimg.cn", ".nt.qq.com.cn"))
            ):
                continue
            return Image.fromURL(value)
        except (ValueError, TypeError):
            continue
    return None


def _same_session(event, payload: dict, expected_id: int, account: int) -> bool:
    if _number(payload.get("message_id"), signed=True) != expected_id:
        return False
    if "self_id" in payload and _number(payload["self_id"]) != account:
        return False
    if event.is_private_chat():
        if payload.get("message_type") != "private" or payload.get("group_id"):
            return False
        peer = _number(event.get_sender_id())
        sender = _number(payload.get("user_id"))
        if not sender and isinstance(payload.get("sender"), dict):
            sender = _number(payload["sender"].get("user_id"))
        target = _number(payload.get("target_id"))
        if payload.get("target_id") is not None and target is None:
            return False
        return bool(peer and (
            (sender == peer and (target in (None, account)))
            or (sender == account and target == peer)
        ))
    group = _number(event.get_group_id())
    return bool(
        group
        and payload.get("message_type") == "group"
        and _number(payload.get("group_id")) == group
    )


def scoped_action(event):
    """复用事件上的 OneBot 客户端。禁止重试到未绑定账号的默认连接。"""
    try:
        if event.get_platform_name() != "aiocqhttp":
            return None
        account = _number(event.get_self_id())
        bot = getattr(event, "bot", None)
        call = getattr(bot, "call_action", None)
        if not callable(call):
            call = getattr(getattr(bot, "api", None), "call_action", None)
        if not account or not callable(call):
            return None
    except (AttributeError, TypeError, ValueError):
        return None

    async def invoke(action, **params):
        if action not in {"get_forward_msg", "get_msg"}:
            return None
        if action == "get_msg":
            mid = _number(params.get("message_id") or params.get("id"), signed=True)
            if mid is None:
                return None
        result = await call(action, self_id=account, **params)
        if not isinstance(result, dict):
            return result if action == "get_forward_msg" else None
        if "self_id" in result and _number(result["self_id"]) != account:
            return None
        if result.get("retcode", 0) not in (0, "0") or result.get("status", "ok") != "ok":
            return None
        if action == "get_msg":
            body = result.get("data") if isinstance(result.get("data"), dict) else result
            if not _same_session(event, body, mid, account):
                return None
            return body
        return result

    return invoke


def needs_reply_lookup(reply) -> bool:
    """只有适配器没有提供正文及消息段时才补取，完整的纯文本引用也不会额外查询。"""
    return bool(
        isinstance(reply, Reply)
        and not getattr(reply, "chain", None)
        and not (getattr(reply, "message_str", "") or getattr(reply, "text", ""))
        and _number(reply.id, signed=True) is not None
    )


def _restore_reply(reply: Reply, body: dict) -> Reply | None:
    sender = body.get("sender") if isinstance(body.get("sender"), dict) else {}
    sender_id = _number(sender.get("user_id") or body.get("user_id"))
    known = _number(getattr(reply, "sender_id", None))
    if known and sender_id != known:
        return None
    data = body.get("message")
    if not isinstance(data, list):
        return None

    pieces = []
    for item in data[:512]:
        if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
            continue
        kind, detail = item.get("type"), item["data"]
        if kind == "image":
            image = image_from_segment(detail)
            pieces.append(image or Plain(text="[图片（识别失败）]"))
        elif kind == "text" and isinstance(detail.get("text"), str):
            pieces.append(Plain(text=detail["text"]))
        elif kind == "json":
            pieces.append(Plain(text=render_share_card(detail)))
    if not pieces:
        return None
    nickname = sender.get("card") or sender.get("nickname")
    return Reply(
        id=reply.id,
        sender_id=sender_id or 0,
        sender_nickname=nickname if isinstance(nickname, str) else "",
        chain=pieces,
    )


async def recover_replies(event, chain: list, timeout: float) -> list:
    """对顶层仅 ID 引用做有限补取。每个 ID 最多一次，超时或失败不影响原消息。"""
    if not any(needs_reply_lookup(item) for item in chain):
        return chain
    call = scoped_action(event)
    if call is None:
        return chain

    # 整条消息共用预算。逐个查询，不保留跨事件缓存或脱离事件的后台任务。
    loop = asyncio.get_running_loop()
    deadline = loop.time() + min(max(float(timeout), 0.0), 5.0)
    known = {}
    result = list(chain)
    for index, item in enumerate(chain):
        if not needs_reply_lookup(item):
            continue
        mid = _number(item.id, signed=True)
        if mid not in known:
            remaining = deadline - loop.time()
            if len(known) >= 3 or remaining <= 0:
                continue
            try:
                known[mid] = await asyncio.wait_for(
                    call("get_msg", message_id=mid), timeout=remaining
                )
            except Exception:
                known[mid] = None
        if known[mid]:
            try:
                result[index] = _restore_reply(item, known[mid]) or item
            except (TypeError, ValueError):
                continue
    return result
