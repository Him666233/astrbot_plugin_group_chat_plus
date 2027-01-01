"""准入配置必须完整有效才允许群聊处理。此处只校验配置，不访问事件和平台。"""

from collections.abc import Mapping
from typing import Any

from .config_fields import parse_string_list, parse_switch
from .logging import log_always


def read_enabled(data: Mapping[str, Any], name: str) -> bool:
    """缺键沿用安装初值。显式坏值不能用默认开启或旧配置覆盖。"""

    try:
        return parse_switch(data.get("enabled", True))
    except ValueError:
        log_always(None, "warning", "[ChatPlus] %s.enabled 无效，已停用该模块", name)
        return False


def _read_ids(data: Mapping[str, Any], key: str, active: bool) -> tuple[str, ...] | None:
    """空元组表示用户没有设置限制，None 表示无法确认准入范围。"""

    try:
        return parse_string_list(data.get(key, ()))
    except ValueError:
        log_always(
            None, "warning", "[ChatPlus] group_chat.%s 名单无效，%s", key,
            "已暂停群聊处理" if active else "黑名单未启用，已忽略该列表",
        )
        return None if active else ()


def read_group_access(data: Mapping[str, Any]) -> tuple[bool, tuple[str, ...], bool, tuple[str, ...]]:
    """一次决定群开关、白名单和黑名单。坏名单不能当成空名单放行。"""

    enabled = read_enabled(data, "group_chat")
    try:
        blacklist = parse_switch(data.get("enable_user_blacklist", False))
    except ValueError:
        log_always(None, "warning", "[ChatPlus] group_chat.enable_user_blacklist 无效，已暂停群聊处理")
        enabled = blacklist = False

    groups = _read_ids(data, "enabled_groups", True)
    users = _read_ids(data, "blacklist_user_ids", blacklist)
    allowed = enabled and groups is not None and users is not None
    return allowed, groups or (), blacklist, users or ()
