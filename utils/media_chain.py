"""统一引用、卡片和已展开转发的媒体视图。只构造本插件使用的临时消息链。"""

import re
from uuid import uuid4

from astrbot.api.message_components import (
    At, AtAll, Face, File, Forward, Image, Json, Plain, Record, Reply, Video,
)

# 跟随平台 Plain 的 Pydantic 版本，附件只存在对象私有属性中。
if hasattr(Plain, "model_fields"):
    from pydantic import PrivateAttr
else:
    from pydantic.v1 import PrivateAttr

from .onebot_media import image_from_segment
from .share_card import render_share_card

_MAX_REPLY_DEPTH = 5
_MAX_NESTED_COMPONENTS = 512


class _UnavailableImage(Plain):
    """转发原图不可用时保留其位置，关闭识图时随其他图片一并过滤。"""


class _ForwardText(Plain):
    """对平台仍是一条 Plain，附件位置信息仅在本次插件处理时可见。"""

    _parts: tuple = PrivateAttr(default=())
    _original: str = PrivateAttr(default="")


class ForwardImages:
    """将异步展开的各级节点与原图按位置关联，用户输入的字面 [图片] 不参与匹配。"""

    def __init__(self):
        self._key = uuid4().hex
        self._images = []

    def mark(self, data: dict) -> str:
        image = image_from_segment(data)
        if len(self._images) >= _MAX_NESTED_COMPONENTS:
            return "[附件过多]"
        self._images.append(image or _UnavailableImage(text="[图片（识别失败）]"))
        return f"\x00{self._key}{len(self._images) - 1}\x00"

    def finish(self, text: str) -> Plain:
        if not self._images:
            return Plain(text=text)
        parts = []
        tokens = re.split(rf"\x00{self._key}([0-9]+)\x00", text)
        for index, token in enumerate(tokens):
            if index % 2:
                parts.append(self._images[int(token)])
            elif token:
                parts.append(Plain(text=token))
        visible = inline_text(parts)
        result = _ForwardText(text=visible)
        result._parts = tuple(parts)
        result._original = visible
        return result


def _reply_label(reply: Reply, self_id: str | None) -> str:
    sender_id = str(getattr(reply, "sender_id", None) or "")
    name = getattr(reply, "sender_nickname", "") or getattr(reply, "sender_name", "")
    if not name:
        name = getattr(getattr(reply, "sender", None), "nickname", "")
    if sender_id and str(name) == sender_id:
        name = ""
    if not name and not sender_id:
        return ""
    suffix = "(你)" if self_id and sender_id == str(self_id) else ""
    identity = f"(ID:{sender_id})" if sender_id else ""
    return f"{name or '未知用户'}{suffix}{identity}: "


def _quote_leaf(comp) -> str:
    """引用中不回显文件路径、下载参数、Base64 或原始卡片数据。"""
    if isinstance(comp, AtAll):
        return "[At:all]"
    if isinstance(comp, At):
        return f"[At:{comp.qq}]"
    if isinstance(comp, Face):
        return f"[表情:{comp.id}]"
    if isinstance(comp, File):
        name = str(getattr(comp, "name", "") or "").split("?", 1)[0].split("#", 1)[0]
        name = name.replace("\\", "/").rsplit("/", 1)[-1][:128]
        return f"[文件: {name}]" if name else "[文件]"
    if isinstance(comp, Video):
        return "[视频]"
    if isinstance(comp, Record):
        return "[语音]"
    if isinstance(comp, Forward):
        return "[转发消息]"
    return ""


def _expand(chain, self_id, depth, include_images, budget):
    for component in chain:
        if depth:
            if budget[0] <= 0:
                yield Plain(text="[引用内容过长]")
                return
            budget[0] -= 1
        if isinstance(component, Reply):
            if depth >= _MAX_REPLY_DEPTH:
                yield Plain(text="[引用消息]")
                continue
            children = getattr(component, "chain", None)
            inner = []
            if isinstance(children, (list, tuple)):
                inner = list(_expand(children, self_id, depth + 1, include_images, budget))
            if not inner:
                text = getattr(component, "message_str", "") or getattr(component, "text", "")
                if not include_images and children and text in ("[图片]", "[Image]"):
                    continue
                if isinstance(text, str) and text:
                    inner.append(Plain(text=text))
                elif not include_images and children:
                    continue
                else:
                    inner.append(Plain(text="(无法获取引用内容)"))
            label = _reply_label(component, self_id)
            yield Plain(text=f"[引用 >>> {label}")
            yield from inner
            yield Plain(text="]\n")
        elif isinstance(component, _ForwardText) and component.text == component._original:
            for item in component._parts:
                if include_images or not isinstance(item, (Image, _UnavailableImage)):
                    yield item
        elif isinstance(component, Json):
            yield Plain(text=render_share_card(component.data))
        elif isinstance(component, Image):
            if not depth or include_images:
                yield component
        elif depth and not isinstance(component, Plain):
            label = _quote_leaf(component)
            if label:
                yield Plain(text=label)
        else:
            yield component


def media_view(chain, self_id=None, *, include_images=True, max_nested_images=None) -> list:
    """有序展开嵌套组件。新增的嵌套直传受上限保护，原有直发图片不受影响。"""
    parts = []
    budget = [_MAX_NESTED_COMPONENTS]
    for component in chain or []:
        for item in _expand((component,), self_id, 0, include_images, budget):
            if max_nested_images is not None and isinstance(item, Image) and item is not component:
                if max_nested_images <= 0:
                    item = Plain(text="[图片（识别失败）]")
                else:
                    max_nested_images -= 1
            parts.append(item)
    return parts


def inline_text(parts) -> str:
    """只读文本视图，与视觉链共享位置，不在正文写出媒体引用。"""
    return "".join(
        "[图片]" if isinstance(item, Image)
        else (item.text or "") if isinstance(item, Plain)
        else _quote_leaf(item)
        for item in parts
    )


def format_reply(reply: Reply, self_id=None) -> str:
    return inline_text(media_view([reply], self_id))
