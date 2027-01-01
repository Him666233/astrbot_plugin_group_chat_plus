"""解析器安全取值与短文本格式化工具。

解析层面对的平台数据形态非常杂：dict、对象属性、JSON 字符串、数字 ID、空值、
超长 URL、base64 等都会出现。本模块集中处理“安全读取”和“安全展示”，让具体解析器
不必重复写空值判断、截断和 JSON 容错。
"""

from __future__ import annotations

import json
import unicodedata
from typing import Any

from ..utils.logging import log_detail


def clean_text(value: Any) -> str:
    """把任意值转成去除首尾空白的字符串。

    参数:
        value: 任意输入值。

    返回:
        清理后的字符串；None 返回空字符串。
    """

    if value is None:
        # None 是平台字段缺失的常见表示。这里返回空字符串，方便上层用 `if text:` 判断。
        return ""
    # 只做最基础的 str + strip，不做语义清洗，避免意外改变用户正文。
    text = str(value).strip()
    return text


def normalize_id(value: Any) -> str:
    """把平台 ID 归一化为字符串。

    参数:
        value: 平台 ID，可能是数字、字符串或 None。

    返回:
        清理后的字符串；None/null 文本返回空字符串。
    """

    text = clean_text(value)
    if text in {"None", "null"}:
        # 有些平台会把空 ID 序列化成字符串 "None"/"null"，这里统一视为空。
        return ""
    return text


def same_id(left: Any, right: Any) -> bool:
    """判断两个平台 ID 是否指向同一对象。

    参数:
        left/right: 两个待比较的平台 ID。

    返回:
        两边都非空且标准化后完全相同时返回 True。
    """

    left_id = normalize_id(left)
    right_id = normalize_id(right)
    # 两边都必须非空，避免空字符串和空字符串被误认为同一个有效 ID。
    return bool(left_id and right_id and left_id == right_id)


def first_non_empty(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """按顺序读取第一个非空字段。

    参数:
        data: 待读取字典。
        keys: 候选字段名，越靠前优先级越高。

    返回:
        第一个非空值；所有字段缺失或为空时返回空字符串。
    """

    for key in keys:
        if key not in data:
            # 当前候选字段不存在，就继续试下一个字段；不存在不等于解析失败。
            continue
        value = data.get(key)
        if isinstance(value, str):
            # 字符串字段要 strip 后非空才算可用，避免空格占位阻断后续候选字段。
            if value.strip():
                return value.strip()
            continue
        if value is not None and value != "":
            # 非字符串值只要不是 None/空字符串，就认为是有效值。
            # 例如 0 在某些平台里可能是合法时间戳/ID，所以不能简单用 truthy 判断。
            return value
    # 所有候选都不可用时返回空字符串，保持和 clean_text/normalize_id 的空值语义一致。
    return ""


def safe_int(value: Any, default: int = 0) -> int:
    """安全转换整数。

    参数:
        value: 待转换值。
        default: 转换失败时返回的默认值。

    返回:
        int(value)；类型或格式不合法时返回 default。
    """

    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        # default 是调用方定义的语义兜底。例如时间戳默认 0，深度默认 3。
        # 这里不自行决定默认值含义，只负责转换失败时返回它。
        return default


def safe_ref_text(value: Any, max_len: int = 500) -> str:
    """压缩 URL、路径、base64 等原始引用，避免日志和提示词过长。

    参数:
        value: 原始引用文本。
        max_len: 普通文本最大保留长度。

    返回:
        单行短文本。base64 会只保留长度信息，超长文本会截断。
    """

    text = clean_text(value).replace("\r", " ").replace("\n", " ")
    # text 是单行化后的引用文本。把换行替换为空格，是为了让媒体摘要保持一行，
    # 避免 URL/JSON 中的换行破坏最终消息布局。
    if text.startswith("base64://"):
        # base64 原文可能极长且不适合进入提示词，只保留 payload 长度辅助排查。
        payload_len = max(len(text) - len("base64://"), 0)
        # payload_len 是 base64 实际载荷长度，不包含 base64:// 前缀。
        # 用 max(..., 0) 防御极端短字符串，保证不会出现负长度。
        return f"base64://...(len={payload_len})"
    if len(text) > max_len:
        # URL、路径、JSON 片段都可能很长，统一截断，防止单个字段撑爆提示词。
        return text[:max_len] + "..."
    return text


def safe_metadata_atom(value: Any, max_len: int = 80) -> str:
    """清洗要嵌入系统元数据结构的单个外部字段。

    名称、ID、群身份和环境名称通常来自平台资料，仍可能由用户控制。它们可以作为一个
    元数据字段展示，但不能闭合 ``[]``/``()``、插入新的 ASCII 冒号或通过换行伪造另一条
    系统说明。本函数只清洗字段原子，不应用于包含可信固定标签的完整 notice/prefix。
    """

    text = safe_ref_text(value, max_len=max_len)
    if not text:
        return ""
    # 先把全角/兼容字符归一化并移除零宽格式控制符，防止攻击者绕过下面的结构字符替换。
    text = unicodedata.normalize("NFKC", text)
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    # split/join 把制表符和连续空白压成普通单空格；使用明显不同的非结构括号保留可读性，
    # 同时让外部字段失去闭合 Chat Plus 元数据结构或制造新系统分隔冒号的能力。
    return (
        " ".join(text.split())
        .replace("[", "⟦")
        .replace("]", "⟧")
        .replace("(", "⟮")
        .replace(")", "⟯")
        .replace(":", "：")
    )


def compact_raw_data(data: dict[str, Any], max_len: int = 300) -> str:
    """把未知结构压成一段短 JSON 文本。

    参数:
        data: 未知组件或平台返回数据。
        max_len: 最大输出长度。

    返回:
        压缩 JSON 字符串；输入为空或无法表达时返回空字符串。
    """

    if not isinstance(data, dict) or not data:
        # 只有 dict 才能压缩成 key/value JSON。空 dict 没信息量，直接返回空字符串。
        return ""
    try:
        # 先尽量转紧凑 JSON，这比直接 str(dict) 更稳定，也保留中文。
        raw = json.dumps(
            _compact_jsonable(data),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except Exception:
        try:
            raw = str(data)
        except Exception:
            # JSON 压缩与字符串兜底都失败时无法表达该结构；返回空串并省略原始信息。
            log_detail(None, "[ChatPlus] 未知组件压缩失败，已省略原始信息")
            return ""
    raw = raw.replace("\r", " ").replace("\n", " ").strip()
    # raw 是最终准备展示的紧凑单行 JSON。即使 json.dumps 失败退回 str(data)，
    # 也要单行化，避免未知组件把提示词结构撑乱。
    if len(raw) > max_len:
        return raw[:max_len] + "..."
    return raw


def safe_json_loads(raw: str) -> Any:
    """安全解析 JSON。

    参数:
        raw: JSON 字符串。

    返回:
        解析结果；解析失败时返回 None。
    """

    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        # JSON 解析失败时返回 None，而不是抛异常。
        # 上层会把 None 理解成“这不是可解析 JSON”，再按普通文本或未知结构处理。
        return None


def _compact_jsonable(value: Any, depth: int = 0) -> Any:
    """把复杂对象递归压缩成适合 JSON 输出的结构。

    参数:
        value: 任意 JSON-like 值。
        depth: 当前递归深度，超过限制后用省略号代替。

    返回:
        可 JSON 序列化的压缩结构；敏感大字段会被省略或截断。
    """

    if depth > 2:
        # 深层结构直接省略，避免未知平台字段递归太深导致提示词和日志难读。
        return "..."
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            # key_text 是统一转成字符串后的字段名，用来做大小写无关的敏感大字段判断。
            if key_text.lower() in {"base64", "bytes", "data_bytes"}:
                # 明确跳过二进制/大体积字段，只保留字段存在的信息。
                result[key_text] = "[omitted]"
            else:
                result[key_text] = _compact_jsonable(item, depth + 1)
        return result
    if isinstance(value, list):
        # 列表只保留前几个元素，未知结构里经常包含大量节点或大数组。
        return [_compact_jsonable(item, depth + 1) for item in value[:6]]
    if isinstance(value, str):
        # 字符串叶子节点也要截断，避免未知字段里藏超长 URL/base64。
        return safe_ref_text(value, max_len=160)
    if isinstance(value, (int, float, bool)) or value is None:
        # 数字、布尔和 None 可以安全放进 JSON 摘要，保留原值最有信息量。
        return value
    # 其他对象统一转短文本，避免 json.dumps 无法序列化。
    return safe_ref_text(value, max_len=160)
