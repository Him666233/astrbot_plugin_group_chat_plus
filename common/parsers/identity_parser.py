"""当前账号、用户和聊天环境身份解析器。

本模块非常强调两个概念不能混：
1. 用户身份：用户名称、用户 ID、用户在群内角色。
2. 聊天环境身份：群名称、群 ID。群 ID 是环境 ID，不是用户 ID。

普通 @、引用发送者、转发节点发送者只展示用户身份，不附加当前环境；
只有“当前消息发送者身份”和“AI 自身环境身份”这类明确绑定当前事件的槽位，
才允许附加当前聊天环境名称和环境 ID。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from .placeholders import (
    UNKNOWN_GROUP_ID,
    UNKNOWN_GROUP_NAME,
    UNKNOWN_ID,
    UNKNOWN_NAME,
)
from .platform_api import (
    API_TIMEOUT_SECONDS,
    fetch_group_info,
    fetch_group_member_info,
    fetch_login_info,
    resolve_call_action,
)
from .sender_parser import (
    normalize_role_label,
    parse_sender_display,
    resolve_sender_info,
)
from .value_reader import clean_text, normalize_id, same_id


@dataclass(frozen=True, slots=True)
class GroupInfo:
    """标准化后的聊天环境信息。

    group_id 表示群/频道/会话环境 ID，不表示用户 ID。
    """

    group_name: str = ""
    group_id: str = ""


@dataclass(frozen=True, slots=True)
class PersonIdentity:
    """标准化后的用户身份信息。

    is_self 表示这个用户是否就是 AI 当前账号，用于在提示词中标注“你”。
    """

    name: str = ""
    user_id: str = ""
    group_role: str = ""
    is_self: bool = False


def parse_person_identity(
    *,
    name: Any = "",
    user_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """解析普通用户身份为短展示文本。

    参数:
        name/user_id: 目标用户名称和 ID。
        self_id/self_name: AI 当前账号信息，用于把目标是自己时标成“你”。
        group_role: 目标用户在当前环境内的角色。

    返回:
        形如 “昵称(你)(ID:xxx)[管理员]” 的文本。不会附加环境名称或环境 ID。
    """

    # 短身份统一交给 sender_parser 格式化，保证 @、引用、转发的人名显示一致。
    return parse_sender_display(
        sender_name=name,
        sender_id=user_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )


def parse_person_identity_block(
    *,
    name: Any = "",
    user_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
    label: str = "人物身份",
) -> str:
    """解析普通用户身份为块级说明文本。

    参数:
        name/user_id: 目标用户名称和 ID。
        self_id/self_name: AI 当前账号信息，用于识别目标是否是自己。
        group_role: 目标用户在当前环境内的角色。
        label: 身份块标题。

    返回:
        带 label 的身份说明块。不会附加聊天环境名称或环境 ID。
    """

    identity = resolve_person_identity(
        name=name,
        user_id=user_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )
    # identity 是标准化后的用户身份结构；此时已经完成 ID 清洗、名称清洗、是否为 AI 自己判断。
    # 块级身份文本用于槽位注入，字段写得更明确，便于 LLM 区分名称、ID 和关系。
    parts = [
        f"用户名称: {identity.name or UNKNOWN_NAME}",
        f"用户ID: {identity.user_id or UNKNOWN_ID}",
    ]
    if identity.is_self:
        parts.append("关系: AI自己/你")
    if identity.group_role:
        parts.append(f"当前环境内用户身份: {identity.group_role}")
    return f"[{label}] " + " | ".join(parts)


def parse_current_sender_identity(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """解析当前消息发送者身份。

    这是唯一允许把“当前聊天环境名称/环境ID”附加到用户身份旁边的
    普通消息身份解析函数，且环境 ID 会明确标注为环境 ID。
    """

    person = resolve_person_identity(
        name=sender_name,
        user_id=sender_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )
    # person 表示当前主消息发送者。和普通 person_identity 不同，它允许继续拼接环境信息。
    # 当前发送者身份描述的是“这条主消息是谁发的”，允许后面追加当前环境信息。
    parts = [
        f"发送者名称: {person.name or UNKNOWN_NAME}",
        f"发送者用户ID: {person.user_id or UNKNOWN_ID}",
    ]
    if person.is_self:
        parts.append("发送者关系: AI自己/你")
    if person.group_role:
        parts.append(f"发送者在当前环境内身份: {person.group_role}")

    environment_text = format_environment_identity(
        group_name=group_name,
        group_id=group_id,
    )
    if environment_text:
        # 只有当前发送者身份允许把环境信息并入用户身份块。
        parts.append(environment_text)
    return "[当前发送者身份] " + " | ".join(parts)


def parse_self_environment_identity(
    *,
    self_name: Any = "",
    self_id: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
) -> str:
    """解析 AI 自己在当前聊天环境中的身份。

    参数:
        self_name/self_id: AI 当前平台账号名称和 ID。
        group_role: AI 在当前环境内的角色。
        group_name/group_id: 当前聊天环境名称和环境 ID。

    返回:
        AI 自身环境身份块。此函数允许附加环境名称和环境 ID，并明确这是环境 ID。
    """

    name = clean_text(self_name) or UNKNOWN_NAME
    # name 是 AI 当前账号名称。没有可靠名称时用 UNKNOWN_NAME，避免身份块里出现空字段。
    user_id = normalize_id(self_id) or UNKNOWN_ID
    # user_id 是 AI 当前账号用户 ID。注意这里是用户 ID，不是环境 ID。
    role = normalize_role_label(group_role)
    # role 是 AI 在当前群环境内的角色，可能为空；为空时不写角色字段。
    # AI 自身身份必须明确写“关系: AI自己/你”，避免模型把当前账号当成普通群成员。
    parts = [
        f"当前账号名称: {name}",
        f"当前账号用户ID: {user_id}",
        "关系: AI自己/你",
    ]
    if role:
        parts.append(f"AI在当前环境内身份: {role}")

    environment_text = format_environment_identity(
        group_name=group_name,
        group_id=group_id,
    )
    if environment_text:
        parts.append(environment_text)
    return "[AI自身环境身份] " + " | ".join(parts)


def parse_self_identity(
    *,
    self_name: Any = "",
    self_id: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
) -> str:
    """兼容旧调用：解析 AI 自己在当前环境中的身份。

    参数:
        self_name/self_id/group_role/group_name/group_id: 同 parse_self_environment_identity。

    返回:
        AI 自身环境身份块。新代码应优先调用 parse_self_environment_identity。
    """

    return parse_self_environment_identity(
        self_name=self_name,
        self_id=self_id,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
    )


def parse_at_target_identity(
    *,
    target_name: Any = "",
    target_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """解析 @ 目标身份。

    参数:
        target_name/target_id: 被 @ 的目标名称和 ID。
        self_id/self_name: AI 当前账号信息，用于把 @AI 标成“你”。
        group_role: @ 目标在当前环境内的角色。

    返回:
        @ 目标短身份文本。不会附加环境名称或环境 ID。
    """

    return parse_person_identity(
        name=target_name,
        user_id=target_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )


def parse_reply_sender_identity(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """解析引用消息发送者身份。

    参数:
        sender_name/sender_id: 被引用消息的原发送者名称和 ID。
        self_id/self_name: AI 当前账号信息，用于识别被引用消息是否由自己发送。
        group_role: 原发送者在当时/当前环境中可得的角色。

    返回:
        引用发送者短身份文本。不会附加当前聊天环境名称或环境 ID。
    """

    return parse_person_identity(
        name=sender_name,
        user_id=sender_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )


def parse_forward_sender_identity(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """解析转发节点发送者身份。

    参数:
        sender_name/sender_id: 转发节点原发送者名称和 ID。
        self_id/self_name: AI 当前账号信息，用于识别节点是否由自己发送。
        group_role: 节点发送者可得的角色。

    返回:
        转发节点发送者短身份文本。不会附加当前聊天环境名称或环境 ID。
    """

    return parse_person_identity(
        name=sender_name,
        user_id=sender_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
    )


def format_environment_identity(*, group_name: Any = "", group_id: Any = "") -> str:
    """格式化当前聊天环境说明。

    参数:
        group_name/group_id: 当前聊天环境名称和环境 ID。

    返回:
        明确标注“环境ID，不是用户ID”的环境说明；名称和 ID 都缺失时返回空字符串。
    """

    resolved_group_name = clean_text(group_name)
    # resolved_group_name 是聊天环境名称，不是用户昵称。
    resolved_group_id = normalize_id(group_id)
    # resolved_group_id 是聊天环境 ID，不是发送者 ID，也不是 AI 自身 ID。
    if not resolved_group_name and not resolved_group_id:
        # 名称和 ID 都没有时不生成环境文本，避免写一个全是未知占位的噪音块。
        return ""
    # 文案里明确标注“环境ID，不是用户ID”，这是为了避免后续提示词或维护者混淆。
    return (
        f"当前聊天环境名称: {resolved_group_name or UNKNOWN_GROUP_NAME}"
        f" | 当前聊天环境ID(环境ID，不是用户ID): "
        f"{resolved_group_id or UNKNOWN_GROUP_ID}"
    )


def resolve_person_identity(
    *,
    name: Any = "",
    user_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> PersonIdentity:
    """标准化任意用户身份。

    参数:
        name/user_id: 用户名称和用户 ID。
        self_id/self_name: AI 当前账号信息，用于识别这个用户是否是 AI 自己。
        group_role: 用户在当前环境内的角色；只保存角色，不附加环境名或环境 ID。

    返回:
        PersonIdentity。名称缺失且 user_id 指向 AI 自己时，会使用 self_name 兜底。
    """

    resolved_user_id = normalize_id(user_id)
    # resolved_user_id 是用户 ID 的标准字符串形态。
    resolved_name = clean_text(name)
    # resolved_name 是用户名称的清洗结果，可能为空。
    is_self = same_id(resolved_user_id, self_id)
    # is_self 表示目标用户是否就是 AI 当前账号；same_id 要求两边都非空才会 True。
    if is_self and not resolved_name:
        # 如果用户 ID 指向 AI 自己，但没有传名称，用 self_name 兜底。
        resolved_name = clean_text(self_name)
    if resolved_name and resolved_user_id and resolved_name == resolved_user_id:
        # 平台偶尔把名称字段填成 ID。清空名称后展示层会使用 UNKNOWN_NAME/UNKNOWN_USER。
        resolved_name = ""
    return PersonIdentity(
        name=resolved_name,
        user_id=resolved_user_id,
        group_role=normalize_role_label(group_role),
        is_self=is_self,
    )


async def build_current_sender_identity_from_event(
    *,
    event: Any,
    call_action: Any = None,
    include_environment: bool = True,
    include_group_role: bool = True,
    self_id: Any = "",
    self_name: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> str:
    """从当前事件解析消息发送者身份。

    参数:
        event: 当前 AstrBot 消息事件。
        call_action: 平台公开 API 调用入口，用于按需读取群成员角色。
        include_environment: 是否把当前聊天环境名称和环境 ID 写入身份文本。
        include_group_role: 是否尝试解析发送者群角色。
        self_id/self_name: AI 当前账号信息，用于识别发送者是否是自己。
        parse_context: 与正文槽位共用的资料缓存及 API 总预算，不为身份补齐另开计数器。

    返回:
        当前消息发送者身份块。此函数允许附加环境信息，并会明确标注环境 ID 不是用户 ID。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    self_id = resolve_self_id(event=event, fallback=self_id)
    action = call_action if callable(call_action) else resolve_call_action(event=event)
    # 身份块中的群资料和成员角色也属于本条消息；显式账号和入口贯穿两个查询分支。
    sender = resolve_sender_info(event=event, self_id=self_id)
    # sender 是从当前 event 解析出的主消息发送者。
    group_id = _call_event_text(event, "get_group_id")
    # group_id 是当前聊天环境 ID，用来查询群名/群角色，不是 sender.user_id。
    # 当前发送者身份可以读取群环境，因为它描述的就是当前事件。
    group_info = await resolve_group_info(
        event=event,
        group_id=group_id,
        include_group_info=include_environment,
        call_action=action,
        self_id=self_id,
        parse_context=context,
    )
    role = sender.group_role
    # role 先使用平台成员资料中的群角色；AstrBot event.role 是框架权限，不是群身份。
    if include_group_role and not role:
        # 平台成员资料缺少群角色时，再通过公开 API 查询，不能把框架权限当群角色。
        role = await resolve_group_role(
            event=event,
            call_action=action,
            group_id=group_info.group_id or group_id,
            user_id=sender.user_id,
            self_id=self_id,
            parse_context=context,
        )
    return parse_current_sender_identity(
        sender_name=sender.name,
        sender_id=sender.user_id,
        group_role=role,
        group_name=group_info.group_name if include_environment else "",
        group_id=group_info.group_id if include_environment else "",
        self_id=self_id,
        self_name=self_name,
    )


async def build_self_environment_identity_from_event(
    *,
    event: Any | None = None,
    bot: Any = None,
    call_action: Any = None,
    include_environment: bool = True,
    include_group_role: bool = True,
    self_id: Any = "",
    self_name: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> str:
    """从当前事件或 bot 解析 AI 自己在当前环境中的身份。

    参数:
        event: 当前事件；用于读取 self_id、群 ID 和群信息。
        bot: 平台 bot；event 不足时用于 get_login_info 等公开 API。
        call_action: 平台公开 API 调用入口，用于读取群成员角色。
        include_environment: 是否附加当前聊天环境名称和环境 ID。
        include_group_role: 是否尝试解析 AI 在群内的角色。
        self_id/self_name: 上游已经确认的当前账号，优先使用；缺失时再从事件或 API 补齐。
        parse_context: 与正文、群资料和成员查询共用的缓存及 API 总预算。

    返回:
        AI 自身环境身份块。失败字段使用占位符或跳过，不抛出平台异常。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    action = call_action if callable(call_action) else resolve_call_action(event=event, bot=bot)
    # 本块的登录资料、群名和群角色查询共用同一个上下文；独立调用也不能各自重新计数。
    self_id = resolve_self_id(event=event, fallback=self_id)
    # self_id 是 AI 自己的账号 ID，用于后面查询自己在群里的角色。
    self_name = await resolve_self_name(
        event=event,
        bot=bot,
        fallback=self_name,
        call_action=action,
        self_id=self_id,
        parse_context=context,
    )
    # self_name 是 AI 自己的账号名称，可能来自 event、get_login_info 或 raw_message。
    group_id = _call_event_text(event, "get_group_id") if event is not None else ""
    # group_id 是当前环境 ID。event 为空时保持空字符串，后续环境解析会自然失败为空。
    # AI 自身环境身份同样允许读取当前群环境。
    group_info = await resolve_group_info(
        event=event,
        group_id=group_id,
        include_group_info=include_environment,
        call_action=action,
        self_id=self_id,
        parse_context=context,
    )
    role = ""
    # role 默认空字符串，表示“不知道/不显示角色”，不是普通成员的意思。
    if include_group_role:
        # 查询 AI 自己在当前群的角色，失败时保持空字符串，不影响身份块生成。
        role = await resolve_group_role(
            event=event,
            call_action=action,
            group_id=group_info.group_id or group_id,
            user_id=self_id,
            self_id=self_id,
            parse_context=context,
        )
    return parse_self_environment_identity(
        self_name=self_name,
        self_id=self_id,
        group_role=role,
        group_name=group_info.group_name if include_environment else "",
        group_id=group_info.group_id if include_environment else "",
    )


async def build_current_identity(
    *,
    event: Any = None,
    bot: Any = None,
    include_group_info: bool = True,
    group_role: Any = "",
    call_action: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> str:
    """兼容旧调用：从当前事件中解析 AI 自身身份和环境。

    参数:
        event/bot: 当前事件和平台 bot。
        include_group_info: 是否附加当前聊天环境信息。
        group_role: 调用方已经解析到的 AI 群角色。
        call_action/self_id/self_name: 上游已选择的公开入口与账号资料，缺失时保持旧来源备用。
        parse_context: 可选的整条消息共享上下文，避免旧入口绕过登录或群资料查询预算。

    返回:
        AI 自身环境身份块。新代码应优先调用 build_self_environment_identity_from_event。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    action = call_action if callable(call_action) else resolve_call_action(event=event, bot=bot)
    self_id = resolve_self_id(event=event, fallback=self_id)
    self_name = await resolve_self_name(
        event=event, bot=bot, fallback=self_name, call_action=action,
        self_id=self_id, parse_context=context,
    )
    group_id = _call_event_text(event, "get_group_id") if event is not None else ""
    # 兼容旧接口时也复用新的环境解析逻辑。
    group_info = await resolve_group_info(
        event=event,
        group_id=group_id,
        include_group_info=include_group_info,
        call_action=action,
        self_id=self_id,
        parse_context=context,
    )
    return parse_self_environment_identity(
        self_name=self_name,
        self_id=self_id,
        group_role=group_role,
        group_name=group_info.group_name,
        group_id=group_info.group_id,
    )


async def resolve_self_name(
    *,
    event: Any = None,
    bot: Any = None,
    fallback: Any = "",
    call_action: Any = None,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> str:
    """解析当前账号名称。

    参数:
        event: 当前事件；优先尝试 event.get_self_name 和事件原始数据。
        bot: 平台 bot 对象；event 不足时尝试公开 get_login_info。
        fallback: 调用方已经知道的名称，优先返回。
        call_action: 上游选定的公开 API 入口；未提供时才从 bot/event 解析。
        self_id: 已确认的目标账号，用于登录资料查询的路由和校验；与事件账号明确冲突时，
            不从该事件的名称 getter 或 raw 借用其他账号昵称。
        parse_context: 整条消息共享的资料缓存与 API 次数限制。

    返回:
        当前账号名称；所有路径失败时返回空字符串。
    """

    fallback_name = clean_text(fallback)
    # fallback_name 是调用方显式提供的账号名称，优先级最高。
    if fallback_name:
        return fallback_name

    explicit_self_id = normalize_id(self_id)
    event_self_id = resolve_self_id(event=event)
    resolved_self_id = explicit_self_id or event_self_id
    event_account_conflicts = bool(
        explicit_self_id and event_self_id and explicit_self_id != event_self_id
    )
    # 名称必须和目标账号对应。显式账号与事件账号都已知且不同，才能确认 getter/raw
    # 属于另一个账号；缺少 ID 时仍保留旧适配器的名称备用，不凭缺失字段推断冲突。
    if event is not None and not event_account_conflicts:
        # 优先读取 event 方法，通常不需要额外 API。
        event_name = _call_event_text(event, "get_self_name")
        if event_name:
            return event_name

    action = call_action if callable(call_action) else resolve_call_action(event=event, bot=bot)
    # event 取不到时再查询登录资料。该可选请求必须计入和群名、成员、正文一致的预算，
    # 命中成功/失败缓存时不重试；明确失败或另一个账号的响应不能成为 AI 自身昵称。
    login_info = await fetch_login_info(
        action,
        self_id=resolved_self_id,
        parse_context=parse_context,
    )
    login_name = _extract_login_name(login_info)
    if login_name:
        return login_name

    raw_name = "" if event_account_conflicts else _extract_self_name_from_raw(event)
    # raw_name 是从原始平台消息字段里兜底提取的机器人昵称。
    if raw_name:
        return raw_name
    return ""


def resolve_self_id(*, event: Any = None, fallback: Any = "") -> str:
    """解析当前账号 ID。

    参数:
        event: 当前事件；会尝试 event.get_self_id。
        fallback: 调用方已经知道的账号 ID，优先返回。

    返回:
        当前账号 ID 字符串；解析失败时返回空字符串。
    """

    fallback_id = normalize_id(fallback)
    # fallback_id 是调用方显式提供的账号 ID，优先级最高。
    if fallback_id:
        return fallback_id
    # 当前账号 ID 通常由 event.get_self_id 提供。
    return _call_event_text(event, "get_self_id") if event is not None else ""


async def resolve_group_info(
    *,
    event: Any = None,
    group_id: Any = "",
    include_group_info: bool = True,
    call_action: Any = None,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> GroupInfo:
    """解析当前聊天环境信息。

    参数:
        event: 当前事件；优先读取轻量群字段和同步取值方法。
        group_id: 调用方已经拿到的环境 ID，优先保留。
        include_group_info: 为 False 时只返回已有 group_id，不读取群名。
        call_action: OneBot 公开 action 入口；缺失时从 event.bot 解析。
        self_id: 可选机器人账号 ID，用于 OneBot 多账号路由。
        parse_context: 当前解析链共享缓存和 API 次数限制。

    返回:
        GroupInfo，包含目标聊天环境名称和环境 ID；解析失败字段为空字符串。

    读取顺序:
        先保留显式 group_id，再逐字段读取属于同一环境的 message_obj.group 和同步
        取值方法。aiocqhttp 仍缺资料时使用公开 get_group_info，与正文和成员查询共享
        缓存、超时及额度；其他平台或缺少 action 的旧适配器继续尝试公开 get_group。
        显式目标是历史群时，当前群的名称和无参数查询结果不能充当备用资料。
    """

    resolved_group_id = normalize_id(group_id)
    # resolved_group_id 先保存调用方已知的环境 ID。后面即使取不到群名，也要尽量保留 ID。
    if not include_group_info:
        # 调用方只需要 group_id 时，不读取群对象，避免不必要的异步调用。
        return GroupInfo(group_id=resolved_group_id)

    group_name = ""
    # group_name 默认空，表示尚未解析到群名。下面每一个来源、每一个字段都独立读取：
    # 动态 group_name 属性失败时仍应保留同对象可读的 group_id，反之亦然。
    message_obj = _safe_attr(event, "message_obj") if event is not None else None
    group = _safe_attr(message_obj, "group") if message_obj is not None else None
    event_group_id = _call_event_text(event, "get_group_id")
    wrapped_group_id = _safe_attr_id(group, "group_id")
    explicit_other_group = bool(resolved_group_id) and any(
        value and value != resolved_group_id for value in (event_group_id, wrapped_group_id)
    )
    # explicit_other_group 表示显式目标与任一可读的当前环境 ID 明确不同。只要存在
    # 冲突，就不能从当前包装对象或同步取值方法借用名称；否则会生成“历史群 ID +
    # 当前群名称”的错误组合。可选资料宁可缺失，也不能跨环境拼接。
    if group is not None and not explicit_other_group:
        # AstrBot message_obj.group 是最轻量的群信息来源。名称和 ID 分别失败关闭，不能把
        # 一个字段的动态代理异常升级成整个元数据阶段异常。
        group_name = _safe_attr_text(group, "group_name")
        if not resolved_group_id:
            resolved_group_id = _safe_attr_id(group, "group_id")

    if event is not None and not explicit_other_group:
        # 少数适配器只提供同步取值方法，不提供 message_obj.group 或异步 get_group。
        # 它们是独立冗余来源：已有值优先，缺失字段才继续读取，避免不必要代理调用。
        if not group_name:
            group_name = _call_event_text(event, "get_group_name")
        if not resolved_group_id:
            resolved_group_id = normalize_id(
                _call_event_text(event, "get_group_id")
            )

    if group_name and resolved_group_id:
        return GroupInfo(group_name=group_name, group_id=resolved_group_id)

    action = call_action if callable(call_action) else resolve_call_action(event=event)
    if _call_event_text(event, "get_platform_name") == "aiocqhttp" and callable(action):
        # QQ 的 get_group 会额外拉完整成员列表。这里只取所需群名，并共享缓存、超时和
        # API 总预算；失败或额度耗尽后直接保留已知字段，不能再经 get_group 绕过限制。
        # 这里的 action 仍是官方文档展示的协议端公开 API，属于针对平台的公开查询；
        # 使用它是为了让一次资料补齐对应可计数的请求，而不是访问 AstrBot 内部实现。
        resolved_self_id = normalize_id(self_id) or _call_event_text(event, "get_self_id")
        try:
            info = await fetch_group_info(
                action,
                group_id=resolved_group_id,
                self_id=resolved_self_id,
                parse_context=parse_context,
            )
        except Exception:
            info = None
        if not group_name:
            group_name = _safe_attr_text(info, "group_name")
        # 此分支必须在这里结束：None、错误响应、预算耗尽都是已经完成的可选查询，
        # 后续展示层会给空群名添加未知占位，不能另走高成本来源来绕过共同约束。
        return GroupInfo(group_name=group_name, group_id=resolved_group_id)

    if event is not None:
        # 其他平台或缺少 action 的旧适配器保留 get_group 兼容入口。字段独立回退，
        # 某个属性抛错不能丢掉另一个字段，也不能覆盖更高优先级的已知值。
        group_obj = await _call_get_group(
            event, group_id=resolved_group_id if explicit_other_group else ""
        )
        if group_obj is not None:
            returned_id = _safe_attr_id(group_obj, "group_id")
            if explicit_other_group and returned_id != resolved_group_id:
                # 历史群查询必须由返回对象确认目标 ID；缺失 ID 也不足以证明对象属于
                # 目标环境，因此和明确错配一样拒绝其名称，继续保留已知的历史群 ID。
                return GroupInfo(group_name=group_name, group_id=resolved_group_id)
            if not group_name:
                group_name = _safe_attr_text(group_obj, "group_name")
            if not resolved_group_id:
                resolved_group_id = _safe_attr_id(group_obj, "group_id")

    return GroupInfo(group_name=group_name, group_id=resolved_group_id)


async def resolve_group_role(
    *,
    event: Any = None,
    call_action: Any = None,
    group_id: Any = "",
    user_id: Any = "",
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> str:
    """通过平台公开 API 解析群角色。

    参数:
        event: 当前事件；call_action 缺失时会尝试从 event 解析。
        call_action: 平台公开 API 调用入口。
        group_id/user_id: 要查询的群 ID 和用户 ID。
        self_id: 可选机器人账号 ID；缺失时从 event 读取，用于 OneBot 多账号路由。
        parse_context: 可选的消息解析共享上下文，用于缓存和 API 调用总量限制。

    返回:
        中文群角色标签。参数不足、平台不支持或调用失败时返回空字符串。
    """

    gid = normalize_id(group_id)
    # gid 是群/环境 ID。为空时不能调用 get_group_member_info。
    uid = normalize_id(user_id)
    # uid 是要查询角色的用户 ID。为空时同样不能调用 API。
    if not gid or not uid:
        # 负向判断：参数不足时直接返回空角色，不做 API 调用。
        return ""

    action = call_action or resolve_call_action(event=event)
    if not callable(action):
        # 没有平台 API 入口时无法查角色，返回空字符串表示未知。
        return ""

    resolved_self_id = normalize_id(self_id) or _call_event_text(
        event,
        "get_self_id",
    )
    # resolved_self_id 只用于告诉平台“由哪个机器人账号执行查询”，不能和上面的 uid
    # 混淆。uid 始终是被查询成员，self_id 始终是当前机器人账号。
    result = await fetch_group_member_info(
        action,
        group_id=gid,
        user_id=uid,
        self_id=resolved_self_id,
        parse_context=parse_context,
    )
    if not isinstance(result, dict):
        # API 失败或返回非 dict 时，不尝试继续读 role。
        return ""

    role = result.get("role")
    # fetch_group_member_info 已经合并顶层和 data 子字典，可直接读取 role。
    return normalize_role_label(role)


def _extract_login_name(result: Any) -> str:
    """从 get_login_info 返回值中提取当前账号昵称。

    参数:
        result: 平台公开 API get_login_info 的返回值。

    返回:
        nickname/nick 字段；无法提取时返回空字符串。
    """

    if not isinstance(result, dict):
        # get_login_info 失败或返回非 dict 时没有可提取昵称。
        return ""
    name = clean_text(result.get("nickname") or result.get("nick"))
    # name 优先从顶层 nickname/nick 取。
    if name:
        return name
    data = result.get("data")
    if isinstance(data, dict):
        # get_login_info 常见返回 {"data": {"nickname": ...}}。
        return clean_text(data.get("nickname") or data.get("nick"))
    return ""


def _extract_self_name_from_raw(event: Any) -> str:
    """从事件原始消息里提取当前账号名称。

    参数:
        event: 当前事件，可能包含 message_obj.raw_message。

    返回:
        self_nickname/self_name/bot_nickname 中第一个非空值；失败时返回空字符串。
    """

    try:
        message_obj = getattr(event, "message_obj", None) if event is not None else None
        raw = getattr(message_obj, "raw_message", None) if message_obj is not None else None
    except Exception:
        # 动态代理属性不可读时等价于没有可信 raw；该来源按缺失处理。
        raw = None
    if not isinstance(raw, dict):
        # raw_message 不存在或不是 dict 时，不能按字段提取机器人昵称。
        return ""
    for key in ("self_nickname", "self_name", "bot_nickname"):
        # 原始平台消息里可能保留机器人昵称字段。
        value = clean_text(raw.get(key))
        if value:
            return value
    return ""


async def _call_get_group(event: Any, *, group_id: str = "") -> Any:
    """安全调用 event.get_group 获取群对象。

    参数:
        event: 当前事件。
        group_id: 显式查询其他环境时传入目标 ID；不支持此参数时不能改查当前群。

    返回:
        群对象；方法不存在或调用失败时返回 None。

    显式 group_id 只用于跨环境查询。不支持该参数时直接降级，不能捕获 TypeError 后
    改成无参数调用，因为无参数一般会查询当前群，与调用方要求的历史环境不同。
    本入口不负责共享 action 计数；aiocqhttp 已有 action 时不会从主分支进入这里。
    """

    try:
        get_group = getattr(event, "get_group", None)
    except Exception:
        # 动态事件代理可能在读取方法属性时已经抛错；把该来源视为不可用即可。
        return None
    if not callable(get_group):
        return None
    try:
        # get_group 是异步公开事件方法，超时或失败只放弃本层群资料补齐。
        request = get_group(group_id=group_id) if group_id else get_group()
        return await asyncio.wait_for(request, timeout=API_TIMEOUT_SECONDS)
    except Exception:
        return None


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件上的同步文本方法。

    参数:
        event: 当前事件。
        method_name: 要调用的方法名，例如 get_group_id 或 get_sender_id。

    返回:
        方法返回值的清理后字符串；方法不存在或报错时返回空字符串。
    """

    if event is None:
        return ""
    try:
        method = getattr(event, method_name, None)
    except Exception:
        # 属性读取失败和方法调用失败都只表示当前冗余来源不可用。
        return ""
    if not callable(method):
        return ""
    try:
        # 只返回清理后的字符串，异常统一吞掉，避免身份解析影响整条消息解析。
        return clean_text(method())
    except Exception:
        return ""


def _safe_attr(source: Any, attr_name: str) -> Any:
    """从字典或动态对象独立读取一个字段，不可读时返回 None。

    字典使用内建 dict.get，避免子类覆盖的读取方法再次触发异常；对象属性也逐项
    保护。因此 group_name 读取失败不会阻断之后对同一对象 group_id 的读取。
    """

    if source is None:
        return None
    try:
        if isinstance(source, dict):
            return dict.get(source, attr_name)
        return getattr(source, attr_name, None)
    except Exception:
        return None


def _safe_attr_text(source: Any, attr_name: str) -> str:
    """逐字段读取并清理文本属性，属性或 ``str`` 转换失败都返回空字符串。"""

    value = _safe_attr(source, attr_name)
    try:
        return clean_text(value)
    except Exception:
        return ""


def _safe_attr_id(source: Any, attr_name: str) -> str:
    """逐字段读取并标准化 ID 属性，任何动态代理异常都按字段缺失处理。"""

    value = _safe_attr(source, attr_name)
    try:
        return normalize_id(value)
    except Exception:
        return ""
