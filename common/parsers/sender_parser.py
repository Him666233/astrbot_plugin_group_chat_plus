"""发送者名称与身份显示解析器。

本模块统一处理“用户是谁、怎么展示”。它不读取群环境名称，只处理用户名称、用户 ID、
群角色和是否是 AI 自己。当前环境名称/环境 ID 的附加由 identity_parser 或
message_prefix_parser 控制，避免把“用户 ID”和“环境 ID”混在一起。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .placeholders import UNKNOWN_USER
from .timestamp_parser import format_timestamp
from .value_reader import (
    clean_text,
    first_non_empty,
    normalize_id,
    safe_metadata_atom,
    same_id,
)


ROLE_LABELS = {
    "owner": "群主",
    "admin": "管理员",
    "member": "普通群成员",
}


@dataclass(frozen=True, slots=True)
class SenderInfo:
    """标准化后的发送者信息。"""

    name: str = ""
    user_id: str = ""
    group_role: str = ""
    is_self: bool = False


def parse_sender_name(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    sender: Any = None,
    event: Any = None,
    data: dict[str, Any] | None = None,
) -> str:
    """解析发送者展示名称。

    参数:
        sender_name/sender_id: 显式发送者名称和 ID。
        sender: 平台 sender 对象。
        event: 当前事件；会尝试 get_sender_name/get_sender_id。
        data: 平台字典数据，可能包含 sender 子字典。

    返回:
        可展示名称；名称缺失时返回统一未知用户占位。
    """

    info = resolve_sender_info(
        sender_name=sender_name,
        sender_id=sender_id,
        sender=sender,
        event=event,
        data=data,
    )
    if info.name:
        return info.name
    # 名称缺失时返回统一占位，避免提示词里出现空发送者。
    return UNKNOWN_USER


def parse_sender_display(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """解析发送者完整展示文本。

    参数:
        sender_name/sender_id: 用户名称和 ID。
        self_id/self_name: AI 当前账号信息，用于把自己标为“你”。
        group_role: 用户在当前环境里的角色，会被转成中文标签。

    返回:
        形如 “昵称(你)(ID:xxx)[管理员]” 的文本；名称缺失时使用未知用户占位。
    """

    raw_user_id = normalize_id(sender_id)
    # raw_user_id 保留标准化后的真实比较值；结构清洗只用于最终展示，不能影响 self 判断。
    name = clean_text(sender_name)
    # name 是发送者昵称/名片的清洗结果，空字符串表示未知。
    role = normalize_role_label(group_role)
    # role 是中文化后的群角色标签，例如 群主/管理员/普通群成员。
    is_self = same_id(raw_user_id, self_id)
    # is_self 表示这个发送者是不是 AI 自己，只有 user_id 和 self_id 都非空且相等才为 True。

    if is_self and not name:
        # 如果只知道这是 AI 自己但没有名称，用 self_name 兜底。
        name = clean_text(self_name)
    if name and raw_user_id and name == raw_user_id:
        # 有些平台会把昵称字段也填成 ID。展示时清空名称，让 UNKNOWN_USER 兜底更诚实。
        name = ""

    display_name = safe_metadata_atom(name, max_len=80) or UNKNOWN_USER
    # display_name 是最终展示名的基础。没有昵称时用 UNKNOWN_USER，不直接展示空字符串。
    if is_self:
        display_name = f"{display_name}(你)"
    safe_user_id = safe_metadata_atom(raw_user_id, max_len=80)
    if safe_user_id:
        display_name = f"{display_name}(ID:{safe_user_id})"
    safe_role = safe_metadata_atom(role, max_len=40)
    if safe_role:
        display_name = f"{display_name}[{safe_role}]"
    return display_name


def parse_sender_context_prefix(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = 0,
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
    include_sender: bool = True,
    include_timestamp: bool = True,
) -> str:
    """解析“发送时间 + 发送者”前缀。

    参数:
        sender_name/sender_id: 消息发送者。
        timestamp: 这条消息自己的时间戳，调用方必须按当前/引用/转发节点分别传入。
        self_id/self_name/group_role: 用于格式化发送者展示文本。
        include_sender/include_timestamp: 控制是否输出发送者和时间。

    返回:
        拼好的前缀。注意只有 include_sender 且有发送者信息时才会带冒号；
        当前主消息请优先使用 message_prefix_parser.build_current_message_prefix。
    """

    parts: list[str] = []
    # parts 按顺序收集前缀片段，最后用空格拼接。
    if include_timestamp:
        time_text = format_timestamp(timestamp)
        # time_text 为空表示时间戳无效；这种情况下不往 parts 加时间片段。
        if time_text:
            parts.append(f"[{time_text}]")

    if include_sender and (sender_name or sender_id):
        # 只有确实有发送者信息时才附加冒号，避免产生 “[时间] : 内容” 这种怪格式。
        sender_text = parse_sender_display(
            sender_name=sender_name,
            sender_id=sender_id,
            self_id=self_id,
            self_name=self_name,
            group_role=group_role,
        )
        parts.append(f"{sender_text}:")

    return " ".join(parts).strip()


def resolve_sender_info(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    sender: Any = None,
    event: Any = None,
    data: dict[str, Any] | None = None,
    self_id: Any = "",
) -> SenderInfo:
    """从显式字段、sender 对象、event 或 dict 中解析发送者信息。

    参数:
        sender_name/sender_id: 最高优先级的显式字段。
        sender: 平台 sender 对象，常见字段包括 nickname/name/card/user_id/uin。
        event: 当前事件，只读取 get_sender_name/get_sender_id，不把 event.role 当群角色。
        data: 调用方确认归属的发送者资料，可能直接包含字段或 sender 子字典。
        self_id: AI 当前账号 ID，用于计算 is_self。

    返回:
        SenderInfo。名称与 ID 完全相同时会清空名称，交给展示层使用未知用户兜底。
    """

    source = data if isinstance(data, dict) else {}
    # source 是平台 dict 数据源。data 不是 dict 时使用空 dict，后续 first_non_empty 自然读不到。
    nested_sender = source.get("sender") if isinstance(source.get("sender"), dict) else {}
    # nested_sender 是 source["sender"] 子对象，很多 API 把昵称/ID/角色放在这里。

    # 优先级从“调用方显式传入”开始，因为显式字段通常是上游已经解析/修正过的结果。
    name = clean_text(sender_name)
    user_id = normalize_id(sender_id)
    role = normalize_role_label(source.get("group_role") or nested_sender.get("role"))
    # 群角色只接收调用方已确认归属的 data.group_role 或 data.sender.role。
    # AstrBot event.role 表示 admins_id 对应的全局管理员权限，默认 member 也不代表
    # QQ 普通群成员。此处不能拿它兜底；缺少群角色时由调用方按开关查询群成员 API。

    if not name:
        # 负向判断：只有显式 sender_name 为空时，才从 nested_sender 读昵称，避免覆盖上游传入值。
        # 平台字典常把发送者信息放在 sender 子对象里。
        name = clean_text(
            first_non_empty(
                nested_sender,
                ("nickname", "card", "name", "sender_nickname", "sender_name"),
            )
        )
    if not user_id:
        # 只有显式 sender_id 为空时，才从 nested_sender 读 ID。
        user_id = normalize_id(
            first_non_empty(nested_sender, ("user_id", "uin", "id", "qq"))
        )
    if not name:
        # 有些 API 响应没有 sender 子对象，而是把 sender_name/nickname 等字段平铺在顶层。
        name = clean_text(
            first_non_empty(
                source,
                (
                    "sender_nickname",
                    "sender_name",
                    "nickname",
                    "card",
                    "name",
                    "user_name",
                ),
            )
        )
    if not user_id:
        user_id = normalize_id(
            first_non_empty(source, ("sender_id", "user_id", "uin", "id", "qq"))
        )

    if sender is not None:
        # sender 对象是另一种平台形态，只有前面还没解析出来时才读取。
        if not name:
            name = clean_text(
                _safe_attr(sender, "nickname")
                or _safe_attr(sender, "name")
                or _safe_attr(sender, "card")
            )
        if not user_id:
            user_id = normalize_id(
                _safe_attr(sender, "user_id")
                or _safe_attr(sender, "uin")
                or _safe_attr(sender, "id")
                or _safe_attr(sender, "qq")
            )

    if event is not None:
        # event 方法作为最后兜底，避免为了读取发送者过早依赖 AstrBot event。
        if not name:
            name = _call_event_text(event, "get_sender_name")
        if not user_id:
            user_id = _call_event_text(event, "get_sender_id")

    if name and user_id and name == user_id:
        # 如果昵称和 ID 完全一样，通常说明平台没有提供真实昵称，只是把 ID 填进名称字段。
        name = ""

    # 返回结构化结果，而不是直接拼字符串，让 prefix/identity 层能按不同语境展示。
    return SenderInfo(
        name=name,
        user_id=user_id,
        group_role=role,
        is_self=same_id(user_id, self_id),
    )


def normalize_role_label(role: Any) -> str:
    """把平台角色值转换成中文标签。

    参数:
        role: 平台角色值，例如 owner/admin/member，也可能已经是中文或其他文本。

    返回:
        已知角色返回中文标签；未知但非空的角色原样返回；空值返回空字符串。
    """

    role_text = clean_text(role)
    # role_text 是平台角色字段的清洗结果。
    if not role_text:
        # 空角色表示未知，不要强行写成“普通群成员”。
        return ""
    return ROLE_LABELS.get(role_text.lower(), role_text)


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件上的同步文本方法。

    参数:
        event: 当前事件。
        method_name: 要调用的方法名。

    返回:
        清理后的字符串；方法不存在或调用失败时返回空字符串。
    """

    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    if not callable(method):
        # 事件没有该方法时返回空，让上层继续尝试其他来源。
        return ""
    try:
        return clean_text(method())
    except Exception:
        # 方法调用失败同样返回空，避免发送者解析影响整条消息解析。
        return ""


def _safe_attr(source: Any, attr_name: str) -> Any:
    """读取可能由动态代理提供的属性；失败时返回 None。"""

    try:
        return getattr(source, attr_name, None)
    except Exception:
        return None
