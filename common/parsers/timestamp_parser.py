"""消息时间戳解析器。

本模块只处理“消息自身携带的时间”。它故意不使用 datetime.now() 作为兜底，
因为解析发生的时间不等于用户发送消息的时间。拿不到时间时返回 0 或 UNKNOWN_TIME，
让后续文本明确表达“时间不可得”。

AstrBot 4.30.4 的 aiocqhttp 仍以转换时刻填写包装时间，因此从当前 event 隐式
取时间时使用 OneBot raw_message.time。调用方显式传入的 timestamp、data 或独立
message_obj 仍保留原有优先级；本模块不请求平台 API，历史 Reply 的时间核实另由
引用解析器通过共享缓存和预算完成。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .placeholders import UNKNOWN_TIME
from .value_reader import first_non_empty, safe_int


def format_timestamp(timestamp: Any) -> str:
    """把 Unix 时间戳格式化为可读时间。

    参数:
        timestamp: 秒级 Unix 时间戳，可为字符串或数字。

    返回:
        “YYYY-MM-DD 周X HH:MM:SS”；无效或小于等于 0 时返回空字符串。
    """

    unix_timestamp = safe_int(timestamp)
    # unix_timestamp 是转换后的秒级时间戳。转换失败时 safe_int 返回 0。
    if unix_timestamp <= 0:
        # 0、负数和无法转换的值都不是有效消息时间，返回空字符串表示不显示。
        return ""
    try:
        # 使用本地时区格式化，和运行 AstrBot 的环境保持一致。
        dt = datetime.fromtimestamp(unix_timestamp)
    except (OSError, OverflowError, ValueError):
        # 平台可能给出极大或负值时间戳；这些都是可预测的格式化失败，按未知时间处理。
        return ""
    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    weekday = weekday_names[dt.weekday()]
    # weekday 是中文星期标签，dt.weekday() 返回 0-6，对应周一到周日。
    return dt.strftime(f"%Y-%m-%d {weekday} %H:%M:%S")


def format_timestamp_or_unknown(timestamp: Any) -> str:
    """格式化时间戳；缺失时返回未知时间占位。

    参数:
        timestamp: 秒级 Unix 时间戳，可为字符串或数字。

    返回:
        格式化时间；无法格式化时返回 UNKNOWN_TIME。
    """

    formatted = format_timestamp(timestamp)
    # formatted 为空表示时间不可用，此时返回 UNKNOWN_TIME，明确告诉模型时间缺失。
    return formatted or UNKNOWN_TIME


def parse_message_timestamp(timestamp: Any) -> str:
    """解析消息发送时间为带标签文本。

    参数:
        timestamp: 这条消息自己的秒级 Unix 时间戳。

    返回:
        形如 “[发送时间: 2026-06-27 周六 12:00:00]” 的文本；缺失时写未知时间。
    """

    return f"[发送时间: {format_timestamp_or_unknown(timestamp)}]"


def resolve_message_timestamp(
    *,
    timestamp: Any = "",
    event: Any = None,
    message_obj: Any = None,
    data: dict[str, Any] | None = None,
    fallback: Any = 0,
) -> int:
    """从当前消息对象中读取消息自带时间戳，不使用实时当前时间兜底。

    参数:
        timestamp: 显式传入的时间戳，优先级最高。
        event: 当前事件，会尝试 event.message_obj 和事件方法。
        message_obj: 显式消息对象，优先于 event.message_obj。
        data: 平台字典数据，可能包含 message_timestamp/timestamp/time/date。
        fallback: 调用方明确给出的最后兜底值；默认 0。

    返回:
        按候选优先级找到的第一个有效正整数时间戳；包括 fallback 在内均无效时返回 0。

    普通来源依次为显式 timestamp、data 字段、消息对象、原始数据、事件属性/方法和
    fallback。当前 aiocqhttp 事件采用特殊顺序：显式 timestamp、data、raw_message.time、
    fallback；跳过已知仅表示接收时刻的包装字段。显式 message_obj 不适用此跳过规则。
    """

    for candidate in _iter_timestamp_candidates(
        timestamp=timestamp,
        event=event,
        message_obj=message_obj,
        data=data,
        fallback=fallback,
    ):
        # candidate 是按优先级收集到的一个时间戳候选，可能是字符串、数字、None 或无效对象。
        resolved = safe_int(candidate)
        # resolved 是 candidate 转成 int 后的结果；失败时为 0。
        if resolved > 0:
            # 第一个有效正整数即为结果，保持优先级顺序。
            return resolved
    return 0


def _iter_timestamp_candidates(
    *,
    timestamp: Any,
    event: Any,
    message_obj: Any,
    data: dict[str, Any] | None,
    fallback: Any,
) -> list[Any]:
    """按优先级收集可能的消息时间戳候选值。

    参数:
        timestamp/event/message_obj/data/fallback: resolve_message_timestamp 的原始输入。

    返回:
        候选值列表。调用方负责转换整数和过滤无效值。
    """

    candidates: list[Any] = [timestamp]
    # candidates 保存候选时间戳，顺序就是优先级。显式 timestamp 永远排第一。

    if isinstance(data, dict):
        # 平台字典字段优先级：显式 timestamp 后，先看数据体自身。
        candidates.append(first_non_empty(data, ("message_timestamp", "timestamp", "time", "date")))

    resolved_message_obj = message_obj
    if resolved_message_obj is None:
        try:
            resolved_message_obj = getattr(event, "message_obj", None)
        except Exception:
            resolved_message_obj = None
    # resolved_message_obj 优先使用调用方传入的 message_obj，否则使用 event.message_obj。
    # message_obj 是 AstrBot 里最常见的消息元数据承载位置。
    try:
        raw_message = getattr(resolved_message_obj, "raw_message", None)
    except Exception:
        # 代理属性不可读时按缺失处理，不能破坏主解析链。
        raw_message = None
    try:
        is_aiocqhttp = event.get_platform_name().strip().lower() == "aiocqhttp"
    except Exception:
        is_aiocqhttp = False
    if is_aiocqhttp and message_obj is None:
        # aiocqhttp 把接收时刻写入 message_obj.timestamp；只有 raw.time 才是原始
        # OneBot 事件时间。已放入 candidates 的显式 timestamp/data 仍优先，调用方
        # 显式 message_obj 则走下面的通用规则，避免覆盖历史节点或其他独立时间来源。
        # raw.time 缺失时只考虑显式 fallback，然后结束收集；不能再取包装 timestamp
        # 或事件取值方法，让“接收时间”经第二层备用重新冒充“发送时间”。
        if isinstance(raw_message, dict):
            candidates.append(dict.get(raw_message, "time"))
        candidates.append(fallback)
        return candidates

    candidates.extend(_read_timestamp_attrs(resolved_message_obj))
    if isinstance(raw_message, dict):
        # raw_message 保留平台原始字段，可能比 AstrBot 包装对象更完整。
        candidates.append(
            first_non_empty(raw_message, ("message_timestamp", "timestamp", "time", "date"))
        )

    # 最后再尝试 event 自身属性/方法和调用方 fallback。
    candidates.extend(_read_timestamp_attrs(event))
    candidates.extend(_call_timestamp_methods(event))
    candidates.append(fallback)
    return candidates


def _read_timestamp_attrs(source: Any) -> list[Any]:
    """从对象属性中读取常见时间戳字段。

    参数:
        source: 事件对象、消息对象或任意平台对象。

    返回:
        message_timestamp、timestamp、time、date 四个属性的候选值列表。
    """

    if source is None:
        # 没有对象来源时没有属性可读，返回空候选列表。
        return []
    values: list[Any] = []
    for attr_name in ("message_timestamp", "timestamp", "time", "date"):
        try:
            values.append(getattr(source, attr_name, None))
        except Exception:
            # 单个动态属性读取失败时跳过该候选，其他时间来源仍继续尝试。
            continue
    return values


def _call_timestamp_methods(event: Any) -> list[Any]:
    """调用事件上的时间戳读取方法。

    参数:
        event: 当前事件。

    返回:
        get_timestamp/get_time 的返回值候选列表；方法不存在或报错会跳过。
    """

    if event is None:
        return []

    values: list[Any] = []
    # values 收集 event 方法返回的候选时间戳。
    for method_name in ("get_timestamp", "get_time"):
        try:
            method = getattr(event, method_name, None)
        except Exception:
            continue
        if not callable(method):
            # 当前 event 没有这个方法就跳过，继续试下一个方法名。
            continue
        try:
            # 方法调用失败不影响其他候选来源。
            values.append(method())
        except Exception:
            continue
    return values
