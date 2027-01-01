"""图片、语音、视频、文件原始信息解析器。

当前版本不做图片理解、语音识别或文件下载，只把媒体组件中已有的 URL、文件名、
路径、ID、摘要字段压成可读文本。这样做的目的有两个：
1. LLM 至少知道“这里有一个图片/语音/文件”，并能看到平台给出的引用信息。
2. 不在解析阶段引入下载、识别、外部模型等重操作，保持消息管线轻量。
"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .placeholders import (
    FILE_UNKNOWN,
    IMAGE_UNKNOWN,
    RECORD_UNKNOWN,
    VIDEO_UNKNOWN,
)
from .value_reader import compact_raw_data, first_non_empty, safe_ref_text


def parse_image_info(image: Any) -> str:
    """解析图片消息段的原始信息。

    参数:
        image: 图片组件、平台字典消息段，或已经归一化的数据字典。

    返回:
        图片来源、文件名、路径、ID、MD5 等可读摘要；缺失时返回图片占位文本。
    """

    data = _coerce_media_data(image)
    # data 是图片字段字典，可能来自完整消息段，也可能已经是纯 data dict。
    # 图片额外判断是否像表情包/贴纸，用不同标签帮助后续模型区分普通图片和表情。
    return _format_media_info(
        "图片",
        data,
        ("url", "file", "path", "file_id", "image_id", "id", "md5"),
        IMAGE_UNKNOWN,
        prefix=_image_prefix(data),
    )


def parse_record_info(record: Any) -> str:
    """解析语音或音频消息段的原始信息。

    参数:
        record: 语音/音频组件、平台字典消息段，或归一化数据字典。

    返回:
        语音 URL、文件、路径、ID 或识别文本摘要；缺失时返回语音占位文本。
    """

    data = _coerce_media_data(record)
    # data 是语音/音频字段字典；如果平台带语音转文字，通常会出现在 text 字段。
    # 语音字段里有些平台会带 text，可能是平台侧识别结果，保留给提示词。
    return _format_media_info(
        "语音",
        data,
        ("url", "file", "path", "file_id", "audio_id", "record_id", "id", "text"),
        RECORD_UNKNOWN,
    )


def parse_video_info(video: Any) -> str:
    """解析视频消息段的原始信息。

    参数:
        video: 视频组件、平台字典消息段，或归一化数据字典。

    返回:
        视频 URL、文件、路径、封面或 ID 摘要；缺失时返回视频占位文本。
    """

    data = _coerce_media_data(video)
    # data 是视频字段字典，cover 字段如果存在会作为封面引用保留。
    return _format_media_info(
        "视频",
        data,
        ("url", "file", "path", "cover", "file_id", "video_id", "id"),
        VIDEO_UNKNOWN,
    )


def parse_file_info(file_segment: Any) -> str:
    """解析文件消息段的原始信息。

    参数:
        file_segment: 文件组件、平台字典消息段，或归一化数据字典。

    返回:
        文件名、URL、路径、ID 等摘要；字段全缺失时返回文件占位文本。
    """

    data = _coerce_media_data(file_segment)
    # 文件优先展示用户能识别的名称，再展示 URL/path/id 等引用字段。
    key_values = _format_key_values(
        data,
        ("name", "file_name", "filename", "display", "title", "url", "file", "file_", "path", "id"),
    )
    if key_values:
        # key_values 是按候选字段顺序拼出的可读文件信息，优先于 raw JSON 摘要。
        return f"[文件: {key_values}]"

    raw_info = compact_raw_data(data)
    if raw_info:
        # 候选字段没有命中时，用压缩原始数据兜底，避免新平台字段完全丢失。
        return f"[文件: {raw_info}]"
    return FILE_UNKNOWN


def parse_media_segment(segment: Any, *, segment_type: str = "") -> str:
    """根据消息段类型分发到具体媒体解析器。

    参数:
        segment: 媒体组件、平台字典消息段，或媒体数据字典。
        segment_type: 已知媒体类型；为空时会调用 normalize_segment 自动判断。

    返回:
        对应媒体的原始信息摘要。未知媒体类型会按通用媒体格式兜底。
    """

    seg_type = segment_type.lower().strip()
    # seg_type 是调用方传入的媒体类型。strip 后为空表示调用方没有提供有效类型。
    if not seg_type:
        # 如果调用方没有告诉我们类型，就用 normalize_segment 再判断一次。
        # 这里不直接返回未知媒体，是因为 segment 本身可能是完整 dict/AstrBot 组件，
        # normalize_segment 仍能从对象里读出 image/record/video/file 类型。
        seg_type, _ = normalize_segment(segment)

    if seg_type == "image":
        return parse_image_info(segment)
    if seg_type in {"record", "audio", "voice"}:
        return parse_record_info(segment)
    if seg_type == "video":
        return parse_video_info(segment)
    if seg_type == "file":
        return parse_file_info(segment)
    # 走到这里表示类型不是当前明确支持的四类，但它仍可能带 url/file/path/id。
    # 用“媒体”泛化标签兜底，避免新平台媒体类型完全丢失。
    return _format_media_info("媒体", _coerce_media_data(segment), ("url", "file", "path", "id"), "[媒体: 未知来源]")


def _coerce_media_data(value: Any) -> dict[str, Any]:
    """把媒体输入统一转换成数据字典。

    参数:
        value: 媒体组件、完整消息段或已经是数据字典的对象。

    返回:
        可供媒体解析器读取的浅拷贝字典。
    """

    if isinstance(value, dict) and "type" not in value:
        # 已经是纯 data dict 时直接浅拷贝，避免修改调用方传入的字典。
        return dict(value)
    # 完整消息段或 AstrBot 组件走 normalize_segment。返回的 data 是后续媒体字段读取来源。
    _, data = normalize_segment(value)
    return data


def _format_media_info(
    label: str,
    data: dict[str, Any],
    keys: tuple[str, ...],
    fallback: str,
    *,
    prefix: str = "",
) -> str:
    """按标签和候选字段格式化媒体摘要。

    参数:
        label: 媒体类型名称。
        data: 归一化后的媒体数据。
        keys: 需要按顺序展示的字段名。
        fallback: 没有任何可读字段时返回的占位文本。
        prefix: 可选展示标签，常用于把图片标成表情包图片。

    返回:
        形如 “[图片: url=...]” 的文本。
    """

    key_values = _format_key_values(data, keys)
    # key_values 是明确候选字段的展示文本，比如 url=xxx, file=yyy。
    resolved_label = prefix or label
    # resolved_label 是最终显示的媒体标签。prefix 可把“图片”改成“表情包图片”。
    if key_values:
        # 命中明确候选字段时优先展示 key=value，信息最稳定，方便维护者排查平台字段。
        return f"[{resolved_label}: {key_values}]"

    # 如果候选字段都没有，仍尝试压缩原始数据。这样新平台字段不会完全丢失。
    raw_info = compact_raw_data(data)
    if raw_info:
        # raw_info 是压缩后的未知字段摘要。它是第二级兜底，优先级低于明确字段。
        return f"[{resolved_label}: {raw_info}]"
    # fallback 是最后兜底占位，例如 [图片: 未知来源]。
    # 返回占位而不是空字符串，是为了保留“用户发过媒体”的事实。
    return fallback


def _format_key_values(data: dict[str, Any], keys: tuple[str, ...]) -> str:
    """按字段顺序格式化媒体数据里的键值。

    参数:
        data: 媒体数据字典。
        keys: 要展示的字段名列表。

    返回:
        逗号分隔的 key=value 文本；没有可读字段时返回空字符串。
    """

    parts: list[str] = []
    # parts 保存每个 key=value 片段，最后用逗号拼接。
    for key in keys:
        value = first_non_empty(data, (key,))
        if value == "":
            # 当前字段没有可读值时跳过，不输出 key= 空值。
            # 注意这里显式比较 ""，是为了保留 0/False 这类可能有意义的平台字段。
            continue
        # safe_ref_text 会截断长 URL/base64，避免提示词被一个媒体字段撑爆。
        parts.append(f"{key}={safe_ref_text(value)}")
    # parts 为空时返回 ""，上层 _format_media_info 会继续尝试 raw_info 或 fallback。
    return ", ".join(parts)


def _image_prefix(data: dict[str, Any]) -> str:
    """判断图片是否需要使用特殊展示标签。

    参数:
        data: 图片数据字典。

    返回:
        表情包图片返回“表情包图片”；普通图片返回空字符串。
    """

    if not _is_emoji_image(data):
        # 负向判断：不像表情包/贴纸时不加特殊前缀，继续使用普通“图片”标签。
        return ""
    return "表情包图片"


def _is_emoji_image(data: dict[str, Any]) -> bool:
    """判断图片数据是否像表情包或贴纸。

    参数:
        data: 图片数据字典，可能包含 sub_type、summary 或 image_type 等字段。

    返回:
        命中表情包/贴纸特征时返回 True，否则返回 False。
    """

    # sub_type 是 OneBot 等平台常见的图片子类型。1 经常表示表情/贴纸。
    sub_type = data.get("sub_type")
    if sub_type is None:
        # 兼容驼峰字段名 subType。
        sub_type = data.get("subType")
    try:
        # OneBot 常见 sub_type=1 表示表情/贴纸类图片。
        if sub_type == 1 or int(sub_type) == 1:
            return True
    except (TypeError, ValueError):
        # sub_type 可能是无法转 int 的字符串或奇怪对象；这不是解析失败，
        # 只是当前判断路径不适用，继续尝试 summary/type 等其他线索。
        pass

    # summary 是平台可能提供的图片摘要，例如“[动画表情]”。
    summary = str(data.get("summary") or "").strip()
    summary_lower = summary.lower()
    if "表情" in summary or "emoji" in summary_lower or "sticker" in summary_lower:
        return True

    # 兜底读取多个可能的类型字段，兼容不同平台命名。
    image_type = (
        data.get("type")
        or data.get("_type")
        or data.get("imageType")
        or data.get("image_type")
    )
    # image_type 是多个类型字段的兜底合并结果。
    # 返回 False 的含义是“没有表情包特征”，调用方会继续使用普通图片标签。
    return str(image_type or "").strip().lower() in {"emoji", "sticker", "face", "meme"}
