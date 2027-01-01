"""杂项消息段格式化。

这里处理不属于普通文本、@、媒体、引用、转发的结构化组件。它们通常不需要复杂 API，
但如果完全丢弃，会让 LLM 看不到用户发了表情、分享、位置或 JSON 卡片。
"""

from __future__ import annotations

import json
from typing import Any

from .placeholders import UNKNOWN_SEGMENT
from .value_reader import compact_raw_data, first_non_empty, safe_ref_text


def parse_face_segment(data: dict[str, Any]) -> str:
    """解析表情消息段。

    参数:
        data: 表情组件归一化后的数据字典。

    返回:
        “[表情:id]”；没有 ID 时返回 “[表情]”。
    """

    # face_id 是平台表情编号。不同平台字段名可能叫 id 或 face_id，所以按优先级读取。
    face_id = first_non_empty(data, ("id", "face_id"))
    # 表情缺 ID 时仍保留“这里有表情”的事实。
    return f"[表情:{face_id}]" if face_id else "[表情]"


def parse_json_segment(data: dict[str, Any]) -> str:
    """解析 JSON 消息段。

    参数:
        data: JSON 组件归一化后的数据字典。

    返回:
        如果 JSON 看起来是 QQ 合并转发摘要，返回摘要文本；否则返回压缩后的 JSON 标记。
    """

    # raw 是 JSON 组件的原始字符串主体。data 是最常见字段，content/text 是兼容兜底。
    raw = first_non_empty(data, ("data", "content", "text"))
    if raw:
        # QQ 合并转发摘要常藏在 JSON 卡片里，先尝试提取 news 文本。
        parsed_forward = try_parse_multimsg_json(str(raw))
        if parsed_forward:
            # parsed_forward 非空表示这个 JSON 其实是 QQ 合并转发摘要卡片。
            # 返回摘要正文，让 LLM 看到转发里的文字，而不是只看到一坨 JSON。
            return parsed_forward
        # raw 不是可识别的转发摘要时，仍保留一段压缩后的 JSON 引用。
        # safe_ref_text 会限制长度，避免小程序/卡片 JSON 把提示词撑得太长。
        return f"[JSON: {safe_ref_text(raw)}]"
    # raw 为空说明没有标准 JSON 主体，尝试把整个 data 压成短 JSON，保留其它字段。
    raw_info = compact_raw_data(data)
    # raw_info 也为空时，说明这个 JSON 段没有可展示字段，仍返回 [JSON] 表示用户发过卡片。
    return f"[JSON: {raw_info}]" if raw_info else "[JSON]"


def parse_named_structured_segment(seg_type: str, data: dict[str, Any]) -> str:
    """解析分享、音乐、联系人、位置等结构化消息段。

    参数:
        seg_type: share/music/contact/location 等结构化类型。
        data: 组件归一化后的数据字典。

    返回:
        形如 “[分享: 标题, URL]” 的文本；字段不足时使用可读字段或原始数据兜底。
    """

    label_map = {
        "share": "分享",
        "music": "音乐",
        "contact": "联系人",
        "location": "位置",
    }
    # label 是展示给 LLM 的中文类型名；未知结构化类型保留原 seg_type，便于维护者排查。
    label = label_map.get(seg_type, seg_type)
    # 结构化卡片优先展示标题 + 引用，其次展示单个可读字段，最后压缩原始数据。
    title = first_non_empty(data, ("title", "name", "content", "text"))
    ref = first_non_empty(data, ("url", "audio", "image", "id"))
    if title and ref:
        # 同时有标题和引用时信息最完整，格式写成 “标题, 引用”。
        return f"[{label}: {safe_ref_text(title)}, {safe_ref_text(ref)}]"
    if title:
        # 只有标题时也保留标题，因为标题通常比原始 data 更适合 LLM 理解。
        return f"[{label}: {safe_ref_text(title)}]"
    if ref:
        # 只有 URL/音频/图片/id 时保留引用，至少能表达用户分享了什么资源。
        return f"[{label}: {safe_ref_text(ref)}]"
    raw_info = compact_raw_data(data)
    # 所有常见字段都没有时，用压缩原始数据兜底；再没有数据就只保留类型标签。
    return f"[{label}: {raw_info}]" if raw_info else f"[{label}]"


def parse_unknown_segment(seg_type: str, data: dict[str, Any]) -> str:
    """解析未知消息段。

    参数:
        seg_type: 未识别组件类型。
        data: 组件归一化后的数据字典。

    返回:
        带类型名和压缩原始数据的文本；完全未知时返回统一未知消息段占位。
    """

    if not seg_type:
        # 负向判断：连类型名都没有时，不能构造 “[类型: ...]”。
        # 此时只能压缩 data；data 也空则返回统一 UNKNOWN_SEGMENT 占位。
        raw_info = compact_raw_data(data)
        return f"[未知消息段: {raw_info}]" if raw_info else UNKNOWN_SEGMENT
    # 未知类型仍保留类型名，方便后续根据日志/提示词补专门解析逻辑。
    raw_info = compact_raw_data(data)
    return f"[{seg_type}: {raw_info}]" if raw_info else f"[{seg_type}]"


def try_parse_multimsg_json(raw_json: str) -> str:
    """尝试解析 QQ 合并转发 JSON 摘要。

    参数:
        raw_json: JSON 组件里的原始字符串。

    返回:
        解析到 news 文本时返回多行摘要；不是合并转发 JSON 或解析失败时返回空字符串。
    """

    try:
        # 某些平台会把逗号 HTML 转义成 &#44;，先还原再 JSON 解析。
        parsed = json.loads(raw_json.replace("&#44;", ","))
    except (TypeError, ValueError):
        # 返回 "" 的语义是“这不是可解析的 QQ 转发摘要 JSON”，上层会继续按普通 JSON 显示。
        return ""
    if not isinstance(parsed, dict):
        # 合并转发卡片必须是 dict。列表/字符串 JSON 不进入 multimsg 解析。
        return ""
    if parsed.get("app") != "com.tencent.multimsg":
        # app 不匹配说明这是别的小程序/卡片，不能误当合并转发摘要。
        return ""
    config = parsed.get("config")
    if not isinstance(config, dict) or config.get("forward") != 1:
        # config.forward=1 是 QQ 合并转发摘要的关键标志；没有它就返回空让上层兜底。
        return ""
    meta = parsed.get("meta")
    detail = meta.get("detail") if isinstance(meta, dict) else None
    news_items = detail.get("news") if isinstance(detail, dict) else None
    if not isinstance(news_items, list):
        # news 才是摘要文本列表。缺失时无法提取可读摘要，返回空表示解析未命中。
        return ""

    texts = []
    for item in news_items:
        if not isinstance(item, dict):
            # 单条 news 不是 dict 时没有 text 字段可读，跳过这一条，不影响其它摘要。
            continue
        # 摘要里常带 “[图片]”，这里去掉纯图片占位，只保留有文字意义的摘要。
        text = str(item.get("text") or "").strip().replace("[图片]", "").strip()
        if text:
            texts.append(text)
    # texts 为空时 join 结果也是 ""，上层会把它视为“没有提取到摘要”。
    return "\n".join(texts).strip()
