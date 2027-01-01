"""将常见分享卡片转成有限的可读字段，不拼接整个 JSON。"""

import json
import re
from urllib.parse import urlsplit, urlunsplit

_URL = re.compile(r"https?://[^\s<>\"']+", re.I)
_DATA = re.compile(r"(?:data:[^\s,]*;base64,|base64://)[^\s]+", re.I)


def _url(value: object) -> str:
    """分享卡片只显示常规网页地址，去掉查询、片段、用户信息和异常端口。"""
    if not isinstance(value, str) or len(value) > 4096:
        return ""
    value = value.strip()
    if re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return ""
    try:
        parts = urlsplit(value)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
            or parts.port not in (None, 80, 443)
        ):
            return ""
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))[:300]
    except ValueError:
        return ""


def _field(value: object) -> str:
    if not isinstance(value, str) or len(value) > 4096:
        return ""
    text = _DATA.sub("", value)
    text = _URL.sub(lambda match: _url(match.group()), text)
    text = " ".join(text.split())
    return "".join(ch for ch in text if ch.isprintable())[:180]


def _payload(value: object) -> dict:
    """旧适配器有时把真正的卡片嵌入 data 字符串。"""
    for _ in range(3):
        if isinstance(value, str) and len(value) <= 131072:
            try:
                value = json.loads(value.replace("&#44;", ","))
            except (ValueError, RecursionError):
                return {}
        if not isinstance(value, dict):
            return {}
        if "meta" in value or "data" not in value:
            return value
        value = value["data"]
    return {}


def render_share_card(data: object) -> str:
    card = _payload(data)
    meta = card.get("meta")
    if not isinstance(meta, dict):
        return "[分享卡片]"

    # 合并转发预览保留原有文本，不推测预览中的图片地址。
    if card.get("app") == "com.tencent.multimsg":
        detail = meta.get("detail")
        news = detail.get("news") if isinstance(detail, dict) else None
        if isinstance(news, list):
            lines = [
                _field(line.get("text")).replace("[图片]", "").strip()
                for line in news[:20]
                if isinstance(line, dict)
            ]
            preview = "\n".join(filter(None, lines))
            if preview:
                return "[转发消息预览]\n" + preview

    for key in ("detail_1", "news", "music", "video", "detail"):
        detail = meta.get(key)
        if not isinstance(detail, dict):
            continue
        fields = []
        for name in ("title", "desc", "summary", "tag"):
            value = _field(detail.get(name))
            if value and value not in fields:
                fields.append(value)
        for name in ("qqdocurl", "jumpUrl", "jump_url", "url"):
            url = _url(detail.get(name))
            if url:
                if url not in fields:
                    fields.append(url)
                break
        if fields:
            return "[分享卡片 · " + " · ".join(fields) + "]"
    return "[分享卡片]"
