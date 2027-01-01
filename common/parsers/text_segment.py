"""解析后文本消息段。

解析器内部统一用 {"type": "text", "data": {"text": ...}} 表示已解析文本。
这样无论原始组件是什么，renderer 都能按同一套逻辑读取文本。
"""

from __future__ import annotations

from typing import Any


def make_text_segment(text: Any) -> dict[str, dict[str, str]]:
    """构建统一的文本消息段。

    参数:
        text: 要写回工作链的文本内容。

    返回:
        {"type": "text", "data": {"text": ...}} 结构，供后续渲染器统一读取。
    """

    # normalized_text 是要写回工作链的最终文本。None 被视为空字符串，因为 text 段的
    # 语义是“当前位置有一段文本”；没有文本时仍保留结构，renderer 会自然跳过空内容。
    normalized_text = str(text or "")

    # 保持和常见平台 text 段一致的结构，后续 normalize_segment/extract_text_segment 都能识别。
    # 所有组件最终都变成这个形态，renderer 就不需要知道它原来是图片、@、引用还是转发。
    return {"type": "text", "data": {"text": normalized_text}}


def extract_text_segment(segment: Any) -> str:
    """从文本消息段读取文本。

    参数:
        segment: 字符串、text/plain 字典消息段，或带 text 属性的组件对象。

    返回:
        读取到的文本；不是文本段或没有内容时返回空字符串。
    """

    if isinstance(segment, str):
        # 某些测试或平台返回裸字符串，直接视为文本。
        return segment
    if isinstance(segment, dict):
        # seg_type 是平台消息段类型。缺失或为空时不能当文本，继续走对象兜底。
        try:
            seg_type = str(segment.get("type", "") or "").lower()
            data = segment.get("data")
        except Exception:
            # 字典子类可能覆写 get 并在读取动态字段时抛错；按“不可读文本”返回，
            # 由上层 renderer 的稳定占位边界接管。
            return ""
        if seg_type in {"text", "plain"}:
            # 标准 text/plain dict 优先从 data.text/data.content 读取，data 不是 dict 时原样转文本。
            if isinstance(data, dict):
                # text 是 Chat Plus 写回的标准字段，content 是部分平台的兼容字段。
                return str(data.get("text") or data.get("content") or "")
            # data 不是 dict 时通常是平台把纯文本直接塞进 data，保留下来比丢弃更有用。
            return str(data or "")
    # AstrBot Plain 组件等对象通常带 text 属性，作为最后对象兜底。
    try:
        text = getattr(segment, "text", None)
    except Exception:
        # 动态代理属性不可读时按“不是可读取的文本段”处理，不向上抛异常。
        text = None
    if text is not None:
        return str(text)
    # 空字符串表示“不是可读取的文本段”。调用方会继续尝试 normalize_segment 或直接跳过。
    return ""
