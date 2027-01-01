"""按 aiocqhttp 的转换规则生成用于比对的 OneBot 槽位。

只描述原始段经过适配器后应该占据的位置。是否允许补回 At/File 由
onebot_message_reconciler 统一判断，空消息守卫和正文解析共用该入口。
"""

from __future__ import annotations

from itertools import groupby
from typing import Any

from .component_normalizer import normalize_segment


def build_onebot_alignment_slots(
    segments: list[Any],
    *,
    wrapped_types: set[str],
) -> list[tuple[str, dict[str, Any]]]:
    """按原始连续段分组，返回与 AstrBot 4.30.4 和 4.30.5 包装链可逐项比较的槽位。

    调用方已检查原始段数。先分组再忽略表情和键盘，否则分隔在它们两侧的
    两段 text 会错误合并。未知类型仍占位，不能把任意缺失段作为可跳过的段。
    """

    normalized = (normalize_segment(segment) for segment in segments)
    slots: list[tuple[str, dict[str, Any]]] = []
    for kind, group in groupby(normalized, key=lambda item: item[0]):
        # 兼容已经显式保留原类型的链。按类型选择一次规则，匹配失败后不换规则重试。
        if kind in {"mface", "inline_keyboard"}:
            if kind in wrapped_types:
                slots.extend(group)
        elif kind == "text":
            text = "".join(data["text"] for _, data in group).strip()
            if text:
                slots.append(("text", {"text": text}))
        elif kind == "plain" or (kind == "markdown" and kind not in wrapped_types):
            # plain 走组件构造分支，markdown 有专用转换分支。两者都逐段生成 Plain，
            # 保留前后空白。空串也占一个槽，不能绕过正文校验。
            for _, data in group:
                slots.append(("text", {"text": _single_plain_text(kind, data)}))
        else:
            slots.extend(group)
    return slots


def _single_plain_text(kind: str, data: dict[str, Any]) -> str:
    """与适配器按相同顺序选取原文，不把异常载荷强转成可匹配的字符串。"""

    if kind == "markdown":
        text = data.get("markdown") or data.get("content", "")
    else:
        text = data.get("text")
    if not isinstance(text, str):
        # 交给补槽入口统一降级，整条消息保留已有包装链。
        raise ValueError(f"OneBot {kind} 正文不是字符串")
    return text
