"""消息组件槽位失败时的公共恢复与语义占位工具。

普通消息链和转发节点链最终都会调用同一个单槽位解析器。平台组件可能是动态代理，
也可能是覆写了 ``dict.get`` 的字典子类；这类局部异常不能让整条消息停止，更不能让
renderer 把仍未文本化的组件静默丢掉。本模块只负责两件原子职责：

1. 在完整归一化失败时，绕过字典子类覆写的方法，恢复仍可信的底层 ``type/data``。
2. 恢复仍失败或具体解析器抛错时，按组件类型把当前槽位替换为固定文本占位。

这里不调用平台 API，也不判断 Poke/notice 的真实性。它只保留“该位置存在某类组件”
这一最低语义，因此可以被普通链、Reply 内部链和 Forward 节点链共同复用。
"""

from __future__ import annotations

from typing import Any

from .placeholders import (
    FILE_UNKNOWN,
    FORWARD_UNKNOWN,
    IMAGE_UNKNOWN,
    RECORD_UNKNOWN,
    REPLY_UNKNOWN,
    UNKNOWN_SEGMENT,
    VIDEO_UNKNOWN,
)
from .replacement_text import block_text, bounded_inline_text, media_text
from .safe_component_type import safe_component_type_name
from .text_segment import make_text_segment


def recover_mapping_segment(segment: Any) -> dict[str, Any] | None:
    """从异常字典子类恢复普通 ``type/data`` 消息段。

    参数:
        segment: 完整 ``normalize_segment`` 已经读取失败的原槽位。

    返回:
        可重新交给解析器的普通 ``dict``；底层存储也不可读时返回 ``None``。

    安全边界:
        只对真正的 ``dict`` 子类生效，并显式调用内建 ``dict.get/items``，不会执行实例
        覆写的同名方法。恢复只复制顶层结构和 data 字段，不修改原组件对象。
    """

    try:
        is_mapping = issubclass(type(segment), dict)
    except Exception:
        # 极端动态代理连类型判断都失败时，没有可安全恢复的字典事实。
        is_mapping = False
    if not is_mapping:
        return None

    try:
        # 直接调用内建实现，绕过 ``BrokenDict.get`` 一类不可靠覆写。
        seg_type = dict.get(segment, "type", "")
        raw_data = dict.get(segment, "data")
    except Exception:
        return None

    try:
        if isinstance(raw_data, dict):
            # data 本身也可能是覆写了 get/items 的字典子类。通过内建 items 复制为普通
            # dict 后，后续媒体、Reply、Forward 等解析器就不会再次命中异常覆写。
            raw_data = {key: value for key, value in dict.items(raw_data)}
    except Exception:
        return None

    return {"type": seg_type, "data": raw_data}


def replace_failed_component_slot(
    chain: list[Any],
    index: int,
    *,
    segment: Any = None,
    seg_type: Any = "",
) -> str:
    """按组件语义替换一个失败槽位，并返回最终识别出的类型名。

    参数:
        chain/index: 要原位写回的工作链和槽位索引。
        segment: 失败前保存的原组件，用于完整归一化失败后的安全类型识别。
        seg_type: 调用方已经成功得到的类型；非空时优先使用，避免重复反射组件。

    返回:
        用于选择占位的规范小写类型名；无法确认时为空字符串。

    副作用:
        只替换 ``chain[index]``。越界时不写入，仍返回类型，方便调用方记录 notice。
    """

    resolved_type = ""
    try:
        resolved_type = _normalize_known_type(seg_type)
        if not resolved_type:
            # ``safe_component_type_name`` 只读取低风险类型线索，不读取 ID、正文或 URL。
            resolved_type = safe_component_type_name(segment)
        replacement = make_text_segment(_fallback_text_for_type(resolved_type))
    except Exception:
        # 当前链与 Forward 链共用本函数；备用类型识别或格式化失效也只损失当前槽位。
        replacement = {"type": "text", "data": {"text": UNKNOWN_SEGMENT}}
    if 0 <= index < len(chain):
        # 所有失败占位同样收敛成标准 text 段，renderer 不需要特殊失败分支。
        chain[index] = replacement
    return resolved_type


def _fallback_text_for_type(seg_type: str) -> str:
    """为已确认的组件类型生成带正确边界的固定占位。"""

    if seg_type == "at":
        return bounded_inline_text("[At:未知ID|未知用户]")
    if seg_type == "poke":
        # 当前顶层 Poke 的真假由专用展开器判断；通用/嵌套槽位失败时只保留组件事实。
        return bounded_inline_text("[ComponentType.Poke]")
    if seg_type == "reply":
        return block_text(REPLY_UNKNOWN.strip())
    if seg_type in {"forward", "forward_msg", "nodes", "node"}:
        return block_text(FORWARD_UNKNOWN)
    if seg_type == "image":
        return media_text(IMAGE_UNKNOWN)
    if seg_type in {"record", "audio", "voice"}:
        return media_text(RECORD_UNKNOWN)
    if seg_type == "video":
        return media_text(VIDEO_UNKNOWN)
    if seg_type == "file":
        return media_text(FILE_UNKNOWN)
    if seg_type in {"notice", "group_increase"}:
        # 普通链没有可信事件绑定，不能把不可读 notice 升级成真实系统事件。
        return bounded_inline_text("[ComponentType.Notice]")
    return bounded_inline_text(UNKNOWN_SEGMENT)


def _normalize_known_type(value: Any) -> str:
    """清理调用方已知类型；异常值按未知类型处理。"""

    try:
        text = str(value or "").strip().lower()
    except Exception:
        return ""
    if "." in text:
        text = text.rsplit(".", 1)[-1].strip()
    aliases = {
        "atall": "at",
        "at_all": "at",
        "forwardmsg": "forward",
    }
    return aliases.get(text, text)
