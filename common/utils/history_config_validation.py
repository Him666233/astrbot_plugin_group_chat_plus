"""会话历史策略的纯校验规则。平台加载时逐项复用，外部表单可在提交前校验整组。"""

from __future__ import annotations

from collections.abc import Mapping

from ..models.config import MAX_HISTORY_MESSAGES, MessageHistoryConfig
from .config_integer import parse_config_integer


def validate_max_messages(value: object) -> int:
    """保留上限须为正整数，关闭自动清理由 trim_count 单独控制。"""

    maximum = parse_config_integer(value, field="max_messages")
    if maximum <= 0:
        raise ValueError("max_messages 必须大于 0")
    if maximum > MAX_HISTORY_MESSAGES:
        raise ValueError("max_messages 超过面板安全整数范围")
    return maximum


def validate_trim_count(value: object, max_messages: int) -> int:
    """相对实际生效的上限校验清理量，保留显式 0 的只追加语义。"""

    count = parse_config_integer(value, field="trim_count")
    if count < 0:
        raise ValueError("trim_count 不能为负数")
    if count > max_messages:
        raise ValueError("trim_count 不能超过生效后的 max_messages")
    return count


def validate_history_candidate(candidate: Mapping[str, object]) -> MessageHistoryConfig:
    """校验待提交的完整 history 对象，失败抛出 ValueError，调用方应保留原有配置。

    预留给外部表单。这里只校验传入内容，不加载平台配置、不填默认值、不写回数据。
    """

    if not isinstance(candidate, Mapping) or candidate.keys() != {"max_messages", "trim_count"}:
        raise ValueError("history 必须且只能包含 max_messages 和 trim_count")
    maximum = validate_max_messages(candidate["max_messages"])
    count = validate_trim_count(candidate["trim_count"], maximum)
    return MessageHistoryConfig(max_messages=maximum, trim_count=count)
