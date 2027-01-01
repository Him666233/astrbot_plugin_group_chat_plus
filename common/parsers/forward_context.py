"""合并转发解析的共享上下文、配置读取与安全限制。

这里不解析任何节点或消息组件，只负责把外部可能不完整的配置对象转换为稳定数值，
并维护缓存、API 预算以及递归活动集合。所有集合都由调用方通过 ``try/finally`` 退出，
因此一次失败不会把后续兄弟节点永久误判成循环。
"""

from __future__ import annotations

from typing import Any


FORWARD_NESTING_HARD_LIMIT = 10
"""无论配置如何，转发递归都不能超过十层。"""


_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "fetch_missing_content": True,
    "max_nesting_depth": 3,
    "max_nodes": 100,
    "max_components_per_node": 200,
    "max_rendered_chars": 40000,
    "include_structure_markers": True,
    "include_node_sender": True,
    "include_node_timestamp": True,
    "include_node_environment_name": False,
    "include_node_environment_id": False,
    "include_node_group_role": False,
    "include_node_system_notices": True,
    "include_at_group_role": False,
    "include_poke_group_role": False,
    "include_reply_sender": True,
    "include_reply_timestamp": True,
    "include_reply_group_role": False,
    "include_reply_environment_name": False,
    "include_reply_environment_id": False,
    "parse_structured_member_join_notices": True,
}


def ensure_forward_context(parse_context: dict[str, Any] | None) -> dict[str, Any]:
    """返回字段完整的共享上下文；外部传入字典时原地补齐但不清空已有缓存。"""

    context = parse_context if isinstance(parse_context, dict) else {}
    context.setdefault("api_call_count", 0)
    for key in (
        "forward_cache",
        "message_cache",
        "group_member_cache",
        "stranger_info_cache",
        "group_info_cache",
    ):
        if not isinstance(context.get(key), dict):
            context[key] = {}
    for key in ("active_forward_ids", "active_inline_forward_objects", "active_message_ids"):
        if not isinstance(context.get(key), set):
            context[key] = set()
    return context


def forward_option(config: Any, name: str) -> Any:
    """安全读取一项转发配置；代理属性异常时退回模块默认值。"""

    default = _DEFAULTS[name]
    if config is None:
        return default
    try:
        return getattr(config, name, default)
    except Exception:
        return default


def forward_bool(config: Any, name: str) -> bool:
    """读取布尔开关，字符串 false/off/0 也按关闭处理。"""

    value = forward_option(config, name)
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "off", "no", "disabled"}
    return bool(value)


def forward_limit(config: Any, name: str, *, minimum: int = 0, maximum: int) -> int:
    """读取并夹紧一个整数限制，坏值使用默认值。"""

    try:
        value = int(forward_option(config, name))
    except (TypeError, ValueError, OverflowError):
        value = int(_DEFAULTS[name])
    return min(max(value, minimum), maximum)


def max_forward_depth(config: Any, explicit: Any = None) -> int:
    """解析 0..10 的有效嵌套深度；显式兼容参数优先于配置。"""

    value = explicit if explicit is not None else forward_option(config, "max_nesting_depth")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        parsed = int(_DEFAULTS["max_nesting_depth"])
    return min(max(parsed, 0), FORWARD_NESTING_HARD_LIMIT)


def bounded_forward_output(text: str, config: Any) -> str:
    """按配置限制单个转发块字符数，并保留明确截断标记。"""

    # 配置模型已有范围校验，解析器仍硬夹紧到 1000..100000，防止外部手工构造对象
    # 绕过配置读取器后制造空输出或超大提示词。
    limit = forward_limit(
        config,
        "max_rendered_chars",
        minimum=1000,
        maximum=100_000,
    )
    value = str(text or "")
    if len(value) <= limit:
        return value
    marker = "\n[转发输出超过配置限制，后续内容已省略]"
    if limit <= len(marker):
        return marker[:limit]
    return f"{value[: limit - len(marker)]}{marker}"
