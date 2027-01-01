"""将 AstrBot 配置读取为 Chat Plus 配置对象。

AstrBot 传入的配置可能是 AstrBotConfig，也可能在测试中是普通 dict。
本模块的目标是把这些"外部形态"统一压成内部不可变 dataclass：
    raw AstrBotConfig/dict -> PluginConfig -> receiver/pipeline 只读使用

这样做有两个意图：
1. 所有默认值、类型转换、空值兜底都集中在这里，不散落在业务代码里。
2. 下游模块拿到的配置结构稳定，可读性和测试性都更好。
"""

from collections.abc import Mapping
from typing import Any

from .config_access import read_enabled, read_group_access
from .config_fields import ConfigFields
from .history_block_config import MAX_DEFAULT_HISTORY_BLOCKS, validate_default_history_blocks
from .history_config_validation import validate_max_messages, validate_trim_count
from .logging import log_always
from .reply_config_reader import read_reply_sections

from ..models.config import (
    DEFAULT_HISTORY_BLOCKS,
    GROUP_HISTORY_DEFAULTS,
    MAX_COMMAND_MARKER_SECONDS,
    MAX_HISTORY_MESSAGES,
    PRIVATE_HISTORY_DEFAULTS,
    CommandFilterConfig,
    ForwardMessageParsingConfig,
    GroupChatConfig,
    MessageHistoryConfig,
    MessageParsingConfig,
    PluginConfig,
    PrivateChatConfig,
    RuntimeConfig,
)


def load_plugin_config(
    raw_config: Any, *, previous: PluginConfig | None = None,
) -> PluginConfig:
    """统一读取平台配置。缺键按模型补初值，只有显式刷新才可能拿到同侧旧值。

    普通设置允许复用有效旧值。准入不明则关闭对应入口，保留策略不明则暂停删除。
    全程不改写原配置，也不在不同实例、群聊与私聊之间保存或传递旧策略。
    """

    data = _as_mapping(raw_config)
    runtime_data = _section(data, "runtime")
    group_data = _section(data, "group_chat")
    private_data = _section(data, "private_chat")
    old = previous.group_chat if previous is not None else None
    old_private = previous.private_chat if previous is not None else None

    runtime = ConfigFields(
        runtime_data, "runtime", RuntimeConfig(), previous.runtime if previous is not None else None,
    )
    group = ConfigFields(group_data, "group_chat", GroupChatConfig(), old)
    private = ConfigFields(private_data, "private_chat", PrivateChatConfig(), old_private)
    enabled, groups, blacklist, users = read_group_access(group_data)
    return PluginConfig(
        runtime=RuntimeConfig(
            enabled=read_enabled(runtime_data, "runtime"),
            debug_log=runtime.switch("debug_log"),
        ),
        group_chat=GroupChatConfig(
            enabled=enabled,
            enabled_groups=groups,
            enable_user_blacklist=blacklist,
            blacklist_user_ids=users,
            messages_per_group=group.integer("messages_per_group", 1, 200),
            default_history_blocks=_read_default_history_blocks(group_data, "group_chat", old),
            history=_read_history_config(group_data, "group_chat", GROUP_HISTORY_DEFAULTS, old),
            command_filter=_read_command_filter(group_data, old),
            message_parsing=_read_parsing(data, group_data, old),
            **read_reply_sections(group_data, "group_chat", GroupChatConfig(), old),
        ),
        private_chat=PrivateChatConfig(
            messages_per_group=private.integer("messages_per_group", 1, 200),
            default_history_blocks=_read_default_history_blocks(private_data, "private_chat", old_private),
            history=_read_history_config(private_data, "private_chat", PRIVATE_HISTORY_DEFAULTS, old_private),
            **read_reply_sections(private_data, "private_chat", PrivateChatConfig(), old_private),
        ),
    )


def _read_command_filter(group: Mapping[str, Any], old: GroupChatConfig | None) -> CommandFilterConfig:
    """高优先级与低优先级共享指令标记。过短会漏判，过长会积压。"""

    fields = ConfigFields(
        _section(group, "command_filter", "group_chat."), "group_chat.command_filter",
        CommandFilterConfig(), old.command_filter if old is not None else None,
    )
    return CommandFilterConfig(
        enabled=fields.switch("enabled"),
        prefixes=fields.commands("prefixes"),
        full_match_enabled=fields.switch("full_match_enabled"),
        full_commands=fields.commands("full_commands"),
        prefix_match_enabled=fields.switch("prefix_match_enabled"),
        prefix_match_commands=fields.commands("prefix_match_commands"),
        marker_ttl_seconds=fields.integer("marker_ttl_seconds", 1, MAX_COMMAND_MARKER_SECONDS),
    )


def _read_parsing(
    data: Mapping[str, Any], group: Mapping[str, Any], old: GroupChatConfig | None,
) -> MessageParsingConfig:
    """外层消息与转发内部各自读取开关，同名字段不得互相覆盖。"""

    parsing = _section(group, "message_parsing", "group_chat.")
    prior = old.message_parsing if old is not None else None
    fields = ConfigFields(parsing, "group_chat.message_parsing", MessageParsingConfig(), prior)
    forward = _forward_message_section(parsing, group, data)
    return MessageParsingConfig(
        include_sender=fields.switch("include_sender"),
        include_timestamp=fields.switch("include_timestamp"),
        include_environment=fields.switch("include_environment"),
        include_group_role=fields.switch("include_group_role"),
        enable_member_join_parsing=fields.switch("enable_member_join_parsing"),
        include_member_join_operator=fields.switch("include_member_join_operator"),
        include_member_join_self_id=fields.switch("include_member_join_self_id"),
        include_at_group_role=fields.switch("include_at_group_role"),
        include_poke_group_role=fields.switch("include_poke_group_role"),
        include_reply_group_role=fields.switch("include_reply_group_role"),
        include_reply_group_name=fields.switch("include_reply_group_name"),
        include_reply_group_id=fields.switch("include_reply_group_id"),
        forward_message=_read_forward(forward, prior),
    )


def _read_forward(
    data: Mapping[str, Any], prior: MessageParsingConfig | None,
) -> ForwardMessageParsingConfig:
    """同一套范围限制覆盖新结构与兼容字段，解析器另有独立的预算保护。"""

    fields = ConfigFields(
        data, "group_chat.message_parsing.forward_message",
        ForwardMessageParsingConfig(), prior.forward_message if prior is not None else None,
    )
    return ForwardMessageParsingConfig(
        max_nesting_depth=fields.integer("max_nesting_depth", 0, 10),
        max_nodes=fields.integer("max_nodes", 1, 200),
        max_components_per_node=fields.integer("max_components_per_node", 1, 500),
        max_rendered_chars=fields.integer("max_rendered_chars", 1000, 100000),
        enabled=fields.switch("enabled"),
        fetch_missing_content=fields.switch("fetch_missing_content"),
        include_structure_markers=fields.switch("include_structure_markers"),
        include_node_sender=fields.switch("include_node_sender"),
        include_node_timestamp=fields.switch("include_node_timestamp"),
        include_node_environment_name=fields.switch("include_node_environment_name"),
        include_node_environment_id=fields.switch("include_node_environment_id"),
        include_node_group_role=fields.switch("include_node_group_role"),
        include_node_system_notices=fields.switch("include_node_system_notices"),
        include_at_group_role=fields.switch("include_at_group_role"),
        include_poke_group_role=fields.switch("include_poke_group_role"),
        include_reply_sender=fields.switch("include_reply_sender"),
        include_reply_timestamp=fields.switch("include_reply_timestamp"),
        include_reply_group_role=fields.switch("include_reply_group_role"),
        include_reply_environment_name=fields.switch("include_reply_environment_name"),
        include_reply_environment_id=fields.switch("include_reply_environment_id"),
        parse_structured_member_join_notices=fields.switch("parse_structured_member_join_notices"),
    )


def _read_default_history_blocks(
    module: Mapping[str, Any], name: str, previous: GroupChatConfig | PrivateChatConfig | None,
) -> int:
    """老配置缺字段时补初值。显式非法值不夹到上限，避免无意扩大回看范围。"""

    try:
        value = module.get("default_history_blocks", DEFAULT_HISTORY_BLOCKS)
        return validate_default_history_blocks(value)
    except ValueError:
        # 仅复用同侧已归一化的有效整数。合法的 0 必须保留，日志也不能带原始输入。
        old = getattr(previous, "default_history_blocks", None)
        reuse = type(old) is int and 0 <= old <= MAX_DEFAULT_HISTORY_BLOCKS
        count = old if reuse else 0
        log_always(
            None, "warning",
            "[ChatPlus] %s.default_history_blocks 应为 0～%d 的整数，%s（%d 块）",
            name, MAX_DEFAULT_HISTORY_BLOCKS, "沿用上次有效值" if reuse else "已关闭默认回看", count,
        )
        return count


def _history_reason(field: str, error: ValueError) -> str:
    """只输出本地校验器定义的原因，避免把输入代理抛出的异常文本传给 logger。"""

    for reason in (
        "必须大于 0", "超过面板安全整数范围", "不能为负数", "不能超过生效后的 max_messages", "必须是整数",
    ):
        label = f"{field} {reason}"
        if error.args == (label,):
            return label
    return f"{field} 无效"


def _read_history_config(
    module: Mapping[str, Any], name: str, defaults: MessageHistoryConfig,
    previous: GroupChatConfig | PrivateChatConfig | None,
) -> MessageHistoryConfig:
    """只有明确可用的策略才能删除。坏字段保留诊断用阈值，整组退回只追加。"""

    history = module.get("history", {})
    old = getattr(getattr(previous, "history", None), "max_messages", None)
    fallback = old if type(old) is int and 1 <= old <= MAX_HISTORY_MESSAGES else defaults.max_messages
    if not isinstance(history, Mapping):
        log_always(
            None, "warning", "[ChatPlus] %s.history 应为配置对象，阈值暂取 %d，已暂停自动清理",
            name, fallback,
        )
        return MessageHistoryConfig(fallback, 0)

    # 先核定阈值，再独立报告清理量错误。即使计算出的旧阈值合法，也不能借此授权删除。
    valid_limit = True
    try:
        maximum = validate_max_messages(history.get("max_messages", defaults.max_messages))
    except ValueError as exc:
        valid_limit = False
        maximum = fallback
        log_always(
            None, "warning", "[ChatPlus] %s.history.%s，阈值暂取 %d，已暂停自动清理",
            name, _history_reason("max_messages", exc), maximum,
        )

    try:
        count = validate_trim_count(history.get("trim_count", defaults.trim_count), maximum)
    except ValueError as exc:
        count = 0
        log_always(
            None, "warning", "[ChatPlus] %s.history.%s，已暂停自动清理（0 条）",
            name, _history_reason("trim_count", exc),
        )
    return MessageHistoryConfig(maximum, count if valid_limit else 0)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    """4.30.4 的 AstrBotConfig 继承 dict，只有非映射包装器才尝试读取 .config。"""

    if isinstance(value, Mapping):
        return value
    try:
        inner = getattr(value, "config", None)
    except Exception:
        inner = None
    if isinstance(inner, Mapping):
        return inner
    log_always(None, "warning", "[ChatPlus] 根配置无效，已停用运行时并暂停自动清理")
    stopped = {"history": {"trim_count": 0}, "default_history_blocks": 0}
    return {"runtime": {"enabled": False}, "group_chat": stopped, "private_chat": stopped}


def _section(data: Mapping[str, Any], key: str, prefix: str = "") -> Mapping[str, Any]:
    """分区缺失兼容旧安装，显式损坏时避免套用默认开放的权限或删除策略。"""

    value = data.get(key, {})
    if isinstance(value, Mapping):
        return value
    if key == "runtime":
        log_always(None, "warning", "[ChatPlus] runtime 分区无效，已停用运行时")
        return {"enabled": False}
    if key in ("group_chat", "private_chat"):
        # 私聊仍允许显式调用存储接口。损坏分区时不引入不存在的私聊启用开关。
        fallback = {"history": {"trim_count": 0}, "default_history_blocks": 0,
                    "ai_history": {"trim_count": 0, "default_rounds": 0}}
        if key == "group_chat":
            log_always(None, "warning", "[ChatPlus] group_chat 分区无效，已暂停群聊处理")
            return {**fallback, "enabled": False}
        log_always(None, "warning", "[ChatPlus] private_chat 分区无效，已暂停自动清理和默认回看")
        return fallback
    log_always(None, "warning", "[ChatPlus] %s%s 分区无效，已使用该组默认值", prefix, key)
    return {}


def _forward_message_section(
    parsing_data: Mapping[str, Any],
    group_data: Mapping[str, Any],
    root_data: Mapping[str, Any],
) -> Mapping[str, Any]:
    """读取转发内部配置，并在新子对象缺失时执行受控旧字段兼容。

    兼容顺序严格固定为：
        group_chat.message_parsing.forward_message（新结构）
        -> group_chat.message_parsing 的两个旧扁平键
        -> group_chat 的两个更旧扁平键
        -> 插件顶层的两个最旧扁平键

    新子对象只要键存在，就不会读取任何旧字段。旧字段之间则按“键是否存在”逐字段
    选择，而不是按值的真假选择，因此显式 ``False`` 和显式 ``0`` 都不会被下一层覆盖。
    该兼容仅适用于传入时仍存在的旧键。AstrBot 4.30.4 可能先按 schema 清理旧键并补入
    新对象的默认值，读取器无法据此还原旧值，也不能覆盖用户显式配置。
    """

    if "forward_message" in parsing_data:
        # 键存在即表示用户已经迁移到新结构。形态正确时读取它；形态错误时返回空 mapping
        # 使用完整默认值。这里不能调用旧字段兜底，否则面板里显式关闭可能被历史配置反转。
        return _section(parsing_data, "forward_message", "group_chat.message_parsing.")

    legacy: dict[str, Any] = {}
    # enabled 的旧名是 enable_forward_message_parsing。先检查更靠近新结构的
    # message_parsing 分区；只有该键完全不存在时才查看 group_chat 顶层旧键。
    if "enable_forward_message_parsing" in parsing_data:
        legacy["enabled"] = parsing_data.get("enable_forward_message_parsing")
    elif "enable_forward_message_parsing" in group_data:
        legacy["enabled"] = group_data.get("enable_forward_message_parsing")
    elif "enable_forward_message_parsing" in root_data:
        legacy["enabled"] = root_data.get("enable_forward_message_parsing")

    # 嵌套深度也逐字段独立兼容。显式 0 是合法配置，后续会夹紧在 0..10，不能因为
    # Python 假值判断而错误回退到 group_chat 的另一份旧值。
    if "forward_max_nesting_depth" in parsing_data:
        legacy["max_nesting_depth"] = parsing_data.get(
            "forward_max_nesting_depth"
        )
    elif "forward_max_nesting_depth" in group_data:
        legacy["max_nesting_depth"] = group_data.get(
            "forward_max_nesting_depth"
        )
    elif "forward_max_nesting_depth" in root_data:
        legacy["max_nesting_depth"] = root_data.get(
            "forward_max_nesting_depth"
        )
    return legacy
