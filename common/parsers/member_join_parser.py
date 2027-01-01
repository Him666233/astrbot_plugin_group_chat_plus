"""OneBot 新成员加入事件的公共解析器。

本模块处理的是“平台通知事实”，不是普通消息组件。它把工作拆成两个原子阶段：

1. :func:`extract_trusted_member_join_event` 同步校验平台、raw 事件类型和 raw/event
   身份一致性。这个阶段不调用任何平台 API，可安全放在空消息丢弃之前。
2. :func:`parse_member_join_notice` 在事件通过入口守卫后，按需补齐成员、操作人、
   环境和时间字段，并返回可放入系统前缀区的 notice；它不修改原消息链。

公共层使用“聊天环境”而非具体平台场景文案。当前只接受 AstrBot ``aiocqhttp``
适配器保留的 OneBot v11 ``group_increase`` raw 事件；其他平台会失败关闭。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .identity_parser import PersonIdentity
from .platform_api import (
    API_CALL_HARD_LIMIT,
    fetch_group_info,
    fetch_group_member_info,
    fetch_stranger_info,
    resolve_call_action,
)
from .placeholders import (
    UNKNOWN_GROUP_ID,
    UNKNOWN_GROUP_NAME,
    UNKNOWN_ID,
    UNKNOWN_USER,
)
from .sender_parser import normalize_role_label
from .timestamp_parser import (
    format_timestamp_or_unknown,
    resolve_message_timestamp,
)
from ..utils.logging import log_always, log_detail
from .value_reader import (
    clean_text,
    normalize_id,
    safe_int,
    safe_metadata_atom,
    same_id,
)


MEMBER_JOIN_NOTICE_PREFIX = "[成员加入事件]"
"""只有受信 ``group_increase`` raw 事件才能使用的系统 notice 标签。"""

SUPPORTED_MEMBER_JOIN_PLATFORM = "aiocqhttp"
"""当前已验证能够保留 OneBot v11 原始加入事件的 AstrBot 平台适配器。"""

_MEMBER_JOIN_SUB_TYPES = frozenset({"approve", "invite"})
"""OneBot v11 ``group_increase`` 已定义且本解析器能准确表达的加入方式。"""

_MEMBER_JOIN_VERIFICATION_TOKEN = object()
"""只由同步真实性提取器写入受信事实的模块私有标记。"""


@dataclass(frozen=True, slots=True)
class TrustedMemberJoinEvent:
    """通过平台与 raw 类型校验后的成员加入事实。

    ID 字段允许为空：平台事实仍然可信，但单个资料字段可能因适配器缺失或异常不可读。
    raw 与 event 同时提供同一 ID 时必须一致；冲突会让整个事实提取失败。这样既保留
    ``未知ID`` 的字段级冗余，也不会在两个互相矛盾的身份之间猜测。
    """

    member_id: str = ""
    member_name: str = ""
    operator_id: str = ""
    environment_id: str = ""
    self_id: str = ""
    sub_type: str = ""
    timestamp: int = 0
    # 这两个字段不参与构造、展示和相等比较。普通调用方即使直接实例化本 dataclass，
    # 也拿不到模块私有 token；解析入口还会核对事实是否绑定到当前同一个 event 对象。
    _verification_token: object | None = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )
    _source_event: Any = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class MemberJoinParseResult:
    """完整成员加入 notice 及各字段的结构化解析结果。"""

    notice: str = ""
    trusted_event: TrustedMemberJoinEvent = TrustedMemberJoinEvent()
    member: PersonIdentity = PersonIdentity()
    operator: PersonIdentity = PersonIdentity()
    environment_name: str = ""
    timestamp: int = 0


def extract_trusted_member_join_event(event: Any) -> TrustedMemberJoinEvent | None:
    """绝对不抛异常地提取受信成员加入事实；任何未预期代理异常都失败关闭。"""

    try:
        return _extract_trusted_member_join_event(event)
    except Exception:
        # 入口会在空消息守卫之前调用本函数，所以这里不能让任何动态属性、Mapping
        # 实现或异常字符串对象中断整个接收器。未知形态按非目标事件处理最稳妥。
        return None


def _extract_trusted_member_join_event(
    event: Any,
) -> TrustedMemberJoinEvent | None:
    """同步提取受信 OneBot 新成员加入事件，不调用平台 API。

    成功条件分成三层：

    1. AstrBot 平台名必须精确为 ``aiocqhttp``，避免其他平台碰巧使用同名 raw 字段。
    2. raw 必须精确为 ``notice/group_increase/approve|invite``。
    3. raw/event 同时存在的机器人、成员和环境 ID 必须一致；机器人自身加入会忽略。

    单个 ID 完全缺失时仍返回事实，由格式化阶段使用稳定占位。这是字段级失败回退，
    不是放宽事件类型：普通正文、组件或用户伪造的提示文本永远不能进入成功分支。
    """

    platform_name = _normalized_lower(
        _call_event_text(event, "get_platform_name")
    )
    if platform_name != SUPPORTED_MEMBER_JOIN_PLATFORM:
        # 平台是第一道能力边界。即使其他事件对象带有相同字段，也不能在尚未验证其
        # 适配行为时把它升级成系统 notice。
        return None

    raw_message = _read_raw_message(event)
    if raw_message is None:
        # 加入事件没有对应的普通消息组件，因此 raw 不可读时没有第二条可信证明渠道。
        return None

    post_type = _normalized_lower(_read_field(raw_message, "post_type"))
    notice_type = _normalized_lower(_read_field(raw_message, "notice_type"))
    sub_type = _normalized_lower(_read_field(raw_message, "sub_type"))
    if (
        post_type != "notice"
        or notice_type != "group_increase"
        or sub_type not in _MEMBER_JOIN_SUB_TYPES
    ):
        # 三个枚举必须同时命中。缺失 sub_type 时不能擅自按 approve 表达，否则会把
        # 未知加入方式写成确定事实。
        return None

    raw_member_id = _normalize_onebot_id(_read_field(raw_message, "user_id"))
    raw_environment_id = _normalize_onebot_id(
        _read_field(raw_message, "group_id")
    )
    raw_self_id = _normalize_onebot_id(_read_field(raw_message, "self_id"))
    raw_operator_id = _normalize_onebot_id(
        _read_field(raw_message, "operator_id")
    )

    event_member_id = _normalize_onebot_id(
        _call_event_text(event, "get_sender_id")
    )
    event_environment_id = _normalize_onebot_id(
        _call_event_text(event, "get_group_id")
    )
    event_self_id = _normalize_onebot_id(
        _call_event_text(event, "get_self_id")
    )

    if _ids_conflict(raw_member_id, event_member_id):
        # aiocqhttp 会把 notice.user_id 放到 event sender。两者冲突时不猜哪一边正确。
        return None
    if _ids_conflict(raw_environment_id, event_environment_id):
        # 环境冲突会把资料查询路由到错误位置，因此同样失败关闭。
        return None
    if _ids_conflict(raw_self_id, event_self_id):
        # 多机器人部署中 self_id 冲突尤其危险，不能用调用方顺序覆盖平台事实。
        return None

    member_id = raw_member_id or event_member_id
    environment_id = raw_environment_id or event_environment_id
    self_id = raw_self_id or event_self_id
    if member_id and self_id and same_id(member_id, self_id):
        # 机器人自己被加入时不产生“新成员”提示，避免把当前账号误当成普通参与者。
        return None

    member_name = _event_sender_name(event, member_id=member_id)
    raw_timestamp = safe_int(_read_field(raw_message, "time"), 0)
    # raw.time 是平台事件发生时间，优先级高于 AstrBot 包装对象的接收时间。
    timestamp = raw_timestamp if raw_timestamp > 0 else 0

    trusted_event = TrustedMemberJoinEvent(
        member_id=member_id,
        member_name=member_name,
        operator_id=raw_operator_id,
        environment_id=environment_id,
        self_id=self_id,
        sub_type=sub_type,
        timestamp=timestamp,
    )
    # frozen dataclass 阻止普通业务代码改写事实字段；这里是唯一允许写入内部验证元数据
    # 的构造路径。绑定原 event 可以阻止把另一条已验证事件的事实拿来套用到当前事件。
    object.__setattr__(
        trusted_event,
        "_verification_token",
        _MEMBER_JOIN_VERIFICATION_TOKEN,
    )
    object.__setattr__(trusted_event, "_source_event", event)
    return trusted_event


def is_trusted_member_join_event(event: Any) -> bool:
    """返回当前事件是否为受信成员加入通知；适合入口层空消息守卫使用。"""

    return extract_trusted_member_join_event(event) is not None


def is_verified_member_join_fact(
    value: Any,
    *,
    event: Any = None,
) -> bool:
    """判断一个结构化事实是否确由本模块提取，并可选核对其来源事件。

    ``TrustedMemberJoinEvent`` 的公开字段便于下游读取，但类本身仍可被普通 Python
    代码直接实例化。因此安全边界不能只做 ``isinstance``：必须同时命中模块私有 token；
    调用方提供 ``event`` 时，还必须与提取该事实的原事件保持对象身份一致。
    """

    try:
        if not isinstance(value, TrustedMemberJoinEvent):
            return False
        if value._verification_token is not _MEMBER_JOIN_VERIFICATION_TOKEN:
            return False
        return event is None or value._source_event is event
    except Exception:
        # 动态代理或未来字段实现异常时失败关闭，不能把“无法确认”当成已经验证。
        return False


async def parse_member_join_notice(
    event: Any,
    *,
    trusted_event: TrustedMemberJoinEvent | None = None,
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    include_member: bool = True,
    include_operator: bool = True,
    include_timestamp: bool = True,
    include_self_id: bool = True,
    include_environment: bool = False,
    include_group_role: bool = False,
) -> MemberJoinParseResult | None:
    """绝对不抛异常地补齐并格式化成员加入 notice。

    ``trusted_event`` 是一个受控的前置条件参数。显式传入时，本函数会检查模块私有
    验证标记以及来源 event 对象；只有 :func:`extract_trusted_member_join_event` 针对
    当前事件产生的事实才会被复用。普通调用方自行构造或从另一条事件复用的 dataclass
    会被忽略，并重新对当前 event 做同步真实性提取。

    省略 ``trusted_event`` 时，本函数会自行运行同步提取器；未命中受支持事件就返回
    ``None``。资料 API、单字段清洗或动态属性读取失败只会触发对应字段的局部回退，
    不会向调用方抛出异常，也不会把未验证事件升级成系统 notice。
    """

    try:
        return await _parse_member_join_notice(
            event,
            trusted_event=trusted_event,
            call_action=call_action,
            parse_context=parse_context,
            include_member=include_member,
            include_operator=include_operator,
            include_timestamp=include_timestamp,
            include_self_id=include_self_id,
            include_environment=include_environment,
            include_group_role=include_group_role,
        )
    except Exception as exc:
        # 若调用方传入的 trusted_event 有效，字段富化失败后仍保留已确认的平台事实；
        # 否则重新走绝对不抛异常的同步 extractor，未命中就不生成系统 notice。
        log_always(
            None,
            "warning",
            "[ChatPlus] 成员加入 notice 解析异常，已转最终兜底: %s",
            exc,
        )
        candidate = (
            trusted_event
            if is_verified_member_join_fact(trusted_event, event=event)
            else extract_trusted_member_join_event(event)
        )
        if candidate is None:
            return None
        try:
            return build_fallback_member_join_result(
                candidate,
                event=event,
                include_member=include_member,
                include_operator=include_operator,
                include_timestamp=include_timestamp,
                include_self_id=include_self_id,
                include_environment=include_environment,
            )
        except Exception as exc:
            # 极端情况下连 dataclass 字段本身都是异常对象时，宁可不生成 notice，
            # 也不能让未经清洗的对象或异常越过公共解析边界；最终兜底失败必须恒显。
            log_always(
                None,
                "error",
                "[ChatPlus] 成员加入最终兜底失败，放弃生成 notice: %s",
                exc,
            )
            return None


async def _parse_member_join_notice(
    event: Any,
    *,
    trusted_event: TrustedMemberJoinEvent | None = None,
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    include_member: bool = True,
    include_operator: bool = True,
    include_timestamp: bool = True,
    include_self_id: bool = True,
    include_environment: bool = False,
    include_group_role: bool = False,
) -> MemberJoinParseResult | None:
    """补齐成员加入字段并构建一个不带分隔冒号的系统 notice。

    本函数不搜索最终消息里的冒号，也不修改 event/message chain。调用方应把返回的
    ``notice`` 交给 ``append_current_message_notices``，由独立系统前缀结构决定唯一的
    系统区/正文区分隔冒号。

    每个可选字段独立降级：成员或操作人名称可由成员资料、事件名称、陌生人资料依次
    回退；ID 缺失使用 ``未知ID``；身份未知直接省略；环境名称/ID 与事件时间分别使用
    自己的占位。一个字段失败不会抹掉已经确认的加入事实。
    """

    candidate = (
        trusted_event
        if is_verified_member_join_fact(trusted_event, event=event)
        else extract_trusted_member_join_event(event)
    )
    if not is_verified_member_join_fact(candidate, event=event):
        # 未通过同步真实性提取时绝不生成系统 notice。
        return None

    context = parse_context if isinstance(parse_context, dict) else {}
    action = (
        call_action
        if callable(call_action)
        else resolve_call_action(event=event)
    )
    resolved_self_name = _call_event_text(event, "get_self_name")

    member, operator, environment_name = await resolve_member_join_enrichment(
        event,
        trusted_event=candidate,
        resolved_self_name=resolved_self_name,
        call_action=action,
        parse_context=context,
        include_member=include_member,
        include_operator=include_operator,
        include_environment=include_environment,
        include_group_role=include_group_role,
    )

    timestamp = (
        resolve_message_timestamp(
            timestamp=candidate.timestamp,
            event=event,
        )
        if include_timestamp
        else 0
    )

    notice = build_member_join_notice(
        trusted_event=candidate,
        member=member,
        operator=operator,
        environment_name=environment_name,
        timestamp=timestamp,
        include_member=include_member,
        include_operator=include_operator,
        include_timestamp=include_timestamp,
        include_self_id=include_self_id,
        include_environment=include_environment,
    )
    return MemberJoinParseResult(
        notice=notice,
        trusted_event=candidate,
        member=member,
        operator=operator,
        environment_name=environment_name,
        timestamp=timestamp,
    )


async def resolve_member_join_enrichment(
    event: Any,
    *,
    trusted_event: TrustedMemberJoinEvent,
    resolved_self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    include_member: bool = True,
    include_operator: bool = True,
    include_environment: bool = False,
    include_group_role: bool = False,
) -> tuple[PersonIdentity, PersonIdentity, str]:
    """编排成员、操作人和环境三条独立富化支路，并保持低额度时的旧优先级。

    每个参与者内部仍严格按“群成员资料 -> 已有名称/自身名称 -> 陌生人资料”执行；
    只有成员、不同操作人、环境这三组彼此独立的工作可以并发。若共享 API 额度不足以
    覆盖本次所有潜在调用，则退回原来的成员 -> 操作人 -> 环境顺序，避免在额度临界值
    改变谁优先得到最后一次查询机会。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    operator_matches_member = bool(
        include_operator
        and trusted_event.operator_id
        and trusted_event.member_id
        and same_id(trusted_event.operator_id, trusted_event.member_id)
    )
    # 新成员隐藏时不应只因身份开关而查询；但可见操作人与成员同 ID 时，成员查询结果
    # 会被操作人复用，因此仍需要执行一次资料解析。
    should_lookup_member = bool(include_member or operator_matches_member)
    should_include_member_role = bool(
        include_group_role and should_lookup_member
    )
    should_lookup_distinct_operator = bool(
        include_operator and not operator_matches_member
    )

    # 每个人最多产生一次成员查询和一次陌生人回退，环境最多一次查询。这里故意按最大值
    # 预算；只有预算完整时才并发，因此不会在 API 硬上限附近改变原有字段优先级。
    maximum_api_calls = (
        (2 if should_lookup_member else 0)
        + (2 if should_lookup_distinct_operator else 0)
        + (1 if include_environment else 0)
    )
    can_parallelize = (
        maximum_api_calls > 1
        and _has_member_join_api_budget(context, maximum_api_calls)
    )

    async def resolve_member() -> PersonIdentity:
        """只解析本次加入事件的新成员资料，并应用成员字段开关。"""

        return await resolve_member_join_participant(
            user_id=trusted_event.member_id,
            fallback_name=trusted_event.member_name,
            environment_id=trusted_event.environment_id,
            self_id=trusted_event.self_id,
            self_name=resolved_self_name,
            call_action=call_action,
            parse_context=context,
            include_group_role=should_include_member_role,
            allow_lookup=should_lookup_member,
        )

    async def resolve_distinct_operator() -> PersonIdentity:
        """只解析与新成员不同的操作人；同人或隐藏时返回空身份。"""

        if not should_lookup_distinct_operator:
            return PersonIdentity()
        return await resolve_member_join_participant(
            user_id=trusted_event.operator_id,
            environment_id=trusted_event.environment_id,
            self_id=trusted_event.self_id,
            self_name=resolved_self_name,
            call_action=call_action,
            parse_context=context,
            include_group_role=include_group_role,
            allow_lookup=True,
        )

    async def resolve_environment() -> str:
        """只按环境显示开关解析本次加入事件的环境名称。"""

        if not include_environment:
            return ""
        return await resolve_member_join_environment_name(
            event,
            environment_id=trusted_event.environment_id,
            self_id=trusted_event.self_id,
            call_action=call_action,
            parse_context=context,
        )

    if can_parallelize:
        # asyncio.gather 按参数顺序返回结果；共享 reserve_api_call 在每次真正 await API
        # 之前同步递增计数，所以单线程事件循环中不会丢失额度更新。
        member, distinct_operator, environment_name = await asyncio.gather(
            resolve_member(),
            resolve_distinct_operator(),
            resolve_environment(),
        )
    else:
        # 额度不足或只有一个支路时保持旧顺序，既避免无意义任务，也保留确定的降级优先级。
        member = await resolve_member()
        distinct_operator = await resolve_distinct_operator()
        environment_name = await resolve_environment()

    operator = member if operator_matches_member else distinct_operator
    return member, operator, environment_name


async def resolve_member_join_participant(
    *,
    user_id: Any = "",
    fallback_name: Any = "",
    environment_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    include_group_role: bool = False,
    allow_lookup: bool = True,
) -> PersonIdentity:
    """解析成员或操作人的名称、ID、可选环境身份和 AI 自身关系。

    名称回退顺序是：最新环境成员资料 -> 事件已有名称 -> AI 自身名称 -> 陌生人资料
    -> 展示阶段的未知用户占位。身份只信任环境成员资料，陌生人资料不会提供或伪造身份。
    """

    resolved_user_id = _normalize_onebot_id(user_id)
    resolved_environment_id = _normalize_onebot_id(environment_id)
    resolved_self_id = _normalize_onebot_id(self_id)
    resolved_name = _usable_name(fallback_name, user_id=resolved_user_id)
    resolved_role = ""
    is_self = same_id(resolved_user_id, resolved_self_id)

    member_info: dict[str, Any] | None = None
    if allow_lookup and resolved_user_id and resolved_environment_id:
        try:
            member_info = await fetch_group_member_info(
                call_action,
                group_id=resolved_environment_id,
                user_id=resolved_user_id,
                self_id=resolved_self_id,
                parse_context=parse_context,
                no_cache=True,
            )
        except Exception as exc:
            # 查询失败只意味着名称/身份暂时不可得，不影响 ID 和加入事实。
            log_detail(None, "[ChatPlus] 成员资料查询降级: %s", exc)
            member_info = None

    if isinstance(member_info, dict):
        member_name = _payload_name(member_info, user_id=resolved_user_id)
        if member_name:
            # 环境成员资料中的 card/nickname 比 notice 的数字昵称占位更准确。
            resolved_name = member_name
        if include_group_role:
            # 已知 OneBot role 会映射成中文；未知但可读的适配器角色会保留原文本，最终
            # 仍由 notice 原子清洗。单独角色字段异常只省略身份，不影响名称和 ID。
            resolved_role = _payload_role(member_info)

    if not resolved_name and is_self:
        # 操作人可能就是当前机器人。事件自身名称是无需额外 API 的可靠回退，但如果它
        # 仍只是裸 ID，_usable_name 会继续把它视为缺失。
        resolved_name = _usable_name(self_name, user_id=resolved_user_id)

    if allow_lookup and not resolved_name and resolved_user_id:
        try:
            stranger_info = await fetch_stranger_info(
                call_action,
                user_id=resolved_user_id,
                self_id=resolved_self_id,
                parse_context=parse_context,
                no_cache=True,
            )
        except Exception as exc:
            log_detail(None, "[ChatPlus] 陌生人资料查询降级: %s", exc)
            stranger_info = None
        if isinstance(stranger_info, dict):
            resolved_name = _payload_name(
                stranger_info,
                user_id=resolved_user_id,
            )

    return PersonIdentity(
        name=resolved_name,
        user_id=resolved_user_id,
        group_role=resolved_role,
        is_self=is_self,
    )


async def resolve_member_join_environment_name(
    event: Any,
    *,
    environment_id: Any = "",
    self_id: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
) -> str:
    """独立解析当前聊天环境名称；已有事件字段优先，API 失败只返回空名称。"""

    # notice 适配器通常只填 group_id，不填 group 对象；若其他适配器已经提供名称，
    # 直接复用可以省下一次 get_group_info，并避免不必要的超时。
    environment_name = _event_environment_name(event)
    resolved_environment_id = _normalize_onebot_id(environment_id)
    if environment_name or not resolved_environment_id:
        return environment_name
    try:
        group_info = await fetch_group_info(
            call_action,
            group_id=resolved_environment_id,
            self_id=self_id,
            parse_context=parse_context,
            no_cache=True,
        )
    except Exception as exc:
        # 平台 helper 当前已经吞异常；这里保留独立边界，未来 helper 行为变化也只丢环境名称。
        log_detail(None, "[ChatPlus] 环境资料查询降级: %s", exc)
        group_info = None
    if not isinstance(group_info, dict):
        return ""
    return _payload_text(
        group_info,
        ("group_name", "name", "group_display_name"),
    )


def build_member_join_notice(
    *,
    trusted_event: TrustedMemberJoinEvent,
    member: PersonIdentity,
    operator: PersonIdentity = PersonIdentity(),
    environment_name: Any = "",
    timestamp: Any = 0,
    include_member: bool = True,
    include_operator: bool = True,
    include_timestamp: bool = True,
    include_self_id: bool = True,
    include_environment: bool = False,
) -> str:
    """用固定模板构建成员加入 notice；所有动态字段均作为安全元数据原子写入。"""

    subject = (
        f"新成员 {format_member_join_participant(member)}"
        if include_member
        else "有新成员"
    )
    if trusted_event.sub_type == "invite":
        # invite 的 operator_id 表示邀请操作人，不能笼统写成审批人。
        event_sentence = f"{subject} 被邀请加入了当前聊天环境"
        operator_label = "邀请操作人"
    else:
        # extract 已把 sub_type 限定为 approve/invite；这里的 else 只对应 approve。
        event_sentence = f"{subject} 通过申请加入了当前聊天环境"
        operator_label = "审批操作人"

    parts = [MEMBER_JOIN_NOTICE_PREFIX, event_sentence]
    if include_environment:
        parts.append(
            format_member_join_environment(
                environment_name=environment_name,
                environment_id=trusted_event.environment_id,
            )
        )
    if include_operator:
        # 操作人 ID 缺失时仍明确输出未知占位，避免把“字段不可得”误写成“没有操作人”。
        parts.append(
            f"[{operator_label}: {format_member_join_participant(operator)}]"
        )
    if include_timestamp:
        # format_timestamp_or_unknown 不会用系统当前时间兜底；timestamp=0 会明确写未知时间。
        parts.append(f"[事件时间: {format_timestamp_or_unknown(timestamp)}]")
    if include_self_id:
        safe_self_id = _safe_notice_atom(
            trusted_event.self_id,
            max_len=80,
        ) or UNKNOWN_ID
        parts.append(f"[机器人ID: {safe_self_id}]")
    # 每个 notice 原子之间保留一个空格，避免多个系统提示视觉上粘连。
    return " ".join(part for part in parts if part)


def build_fallback_member_join_result(
    trusted_event: TrustedMemberJoinEvent,
    *,
    event: Any,
    include_member: bool = True,
    include_operator: bool = True,
    include_timestamp: bool = True,
    include_self_id: bool = True,
    include_environment: bool = False,
) -> MemberJoinParseResult | None:
    """在未预期解析异常时，仅用可信事实和稳定占位构建最终兜底结果。

    这个函数不调用平台 API，也不重新读取 event 的动态字段；``event`` 只用于核对
    ``trusted_event`` 是否确实绑定当前同一个来源对象。它保证已经通过入口真实性校验的
    当前事件不会因某个动态代理或未来资料 helper 异常而完全消失；缺失名称、ID、环境
    和时间仍各自使用展示层占位，且不会把低可信原始对象序列化进系统前缀。
    """

    if not is_verified_member_join_fact(trusted_event, event=event):
        # 本 helper 可能被群聊薄适配器直接调用。私有 token 只能证明它曾由本模块提取，
        # 还必须绑定当前 event；否则另一条真实事件的事实也可能经异常兜底被错误复用。
        return None

    member = PersonIdentity(
        # 同步提取阶段已经过滤“名称只是裸 ID”的适配器占位；最终兜底仍应保留真正的
        # event 名称，而不是因为后续 API 异常把已知字段倒退成未知用户。
        name=trusted_event.member_name,
        user_id=trusted_event.member_id,
    )
    if same_id(trusted_event.operator_id, trusted_event.member_id):
        # 操作人与成员相同的极端事件继续复用成员名称，保持和正常解析分支一致。
        operator = member
    else:
        operator = PersonIdentity(
            user_id=trusted_event.operator_id,
            is_self=same_id(trusted_event.operator_id, trusted_event.self_id),
        )
    timestamp = trusted_event.timestamp if include_timestamp else 0
    notice = build_member_join_notice(
        trusted_event=trusted_event,
        member=member,
        operator=operator,
        timestamp=timestamp,
        include_member=include_member,
        include_operator=include_operator,
        include_timestamp=include_timestamp,
        include_self_id=include_self_id,
        include_environment=include_environment,
    )
    return MemberJoinParseResult(
        notice=notice,
        trusted_event=trusted_event,
        member=member,
        operator=operator,
        timestamp=timestamp,
    )


def format_member_join_participant(participant: PersonIdentity) -> str:
    """稳定格式化参与者：名称、ID、可选身份，最后才是 AI ``(你)`` 标记。"""

    safe_name = _safe_notice_atom(participant.name, max_len=80) or UNKNOWN_USER
    safe_user_id = (
        _safe_notice_atom(participant.user_id, max_len=80) or UNKNOWN_ID
    )
    text = f"{safe_name}(ID:{safe_user_id})"
    safe_role = _safe_notice_atom(participant.group_role, max_len=40)
    if safe_role:
        # 身份查询失败时直接省略，不把未知身份误断言成普通成员。
        text += f"[{safe_role}]"
    if participant.is_self:
        # 操作人命中当前机器人时始终标记“你”，且放在可选身份之后。
        text += "(你)"
    return text


def format_member_join_environment(
    *,
    environment_name: Any = "",
    environment_id: Any = "",
) -> str:
    """格式化可选环境字段；名称和 ID 分别使用自己的稳定占位。"""

    safe_name = (
        _safe_notice_atom(environment_name, max_len=120)
        or UNKNOWN_GROUP_NAME
    )
    safe_environment_id = (
        _safe_notice_atom(environment_id, max_len=80)
        or UNKNOWN_GROUP_ID
    )
    return f"[环境: {safe_name}(环境ID:{safe_environment_id})]"


def _read_raw_message(event: Any) -> Any:
    """安全读取 AstrBot event 保存的平台 raw 事件。"""

    try:
        message_obj = getattr(event, "message_obj", None)
    except Exception:
        return None
    if message_obj is None:
        return None
    try:
        return getattr(message_obj, "raw_message", None)
    except Exception:
        # 动态代理属性不可读时等价于没有可信 raw，提取器会失败关闭。
        return None


def _read_field(source: Any, key: str) -> Any:
    """从 Mapping、带 ``get`` 的平台代理或普通属性中安全读取一个字段。"""

    if source is None:
        return None
    try:
        is_mapping = isinstance(source, Mapping)
    except Exception:
        is_mapping = False
    if is_mapping:
        try:
            return source.get(key)
        except Exception:
            return None
    try:
        getter = getattr(source, "get", None)
    except Exception:
        getter = None
    if callable(getter):
        try:
            return getter(key)
        except Exception:
            pass
    try:
        return getattr(source, key, None)
    except Exception:
        return None


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件同步方法，并把异常或缺失统一降级为空文本。"""

    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    if not callable(method):
        return ""
    try:
        return clean_text(method())
    except Exception:
        return ""


def _event_sender_name(event: Any, *, member_id: Any = "") -> str:
    """按 event getter、sender card/nickname 顺序读取非数字占位的新成员名称。"""

    direct_name = _usable_name(
        _call_event_text(event, "get_sender_name"),
        user_id=member_id,
    )
    if direct_name:
        return direct_name
    try:
        message_obj = getattr(event, "message_obj", None)
        sender = (
            getattr(message_obj, "sender", None)
            if message_obj is not None
            else None
        )
    except Exception:
        sender = None
    if sender is None:
        return ""
    for attr_name in ("card", "nickname", "name", "display_name"):
        try:
            candidate = getattr(sender, attr_name, None)
        except Exception:
            continue
        resolved = _usable_name(candidate, user_id=member_id)
        if resolved:
            return resolved
    return ""


def _safe_notice_atom(value: Any, *, max_len: int) -> str:
    """清洗一个 notice 动态字段；异常字符串对象按字段缺失处理。"""

    try:
        return safe_metadata_atom(value, max_len=max_len)
    except Exception:
        # 该字段会由调用方自己的 UNKNOWN_* 占位接管，其他已解析字段继续保留。
        return ""


def _event_environment_name(event: Any) -> str:
    """从 event.message_obj.group 读取已有环境名称，不触发额外平台请求。"""

    try:
        message_obj = getattr(event, "message_obj", None)
        group = (
            getattr(message_obj, "group", None)
            if message_obj is not None
            else None
        )
    except Exception:
        group = None
    if group is None:
        return ""
    for attr_name in ("group_name", "name", "display_name"):
        try:
            name = clean_text(getattr(group, attr_name, None))
        except Exception:
            continue
        if name:
            return name
    return ""


def _payload_name(payload: dict[str, Any], *, user_id: Any = "") -> str:
    """从成员或陌生人资料中读取第一个可用名称，并排除“名称就是 ID”的占位。"""

    for key in ("card", "nickname", "name", "display_name", "nick", "user_name"):
        try:
            candidate = payload.get(key)
        except Exception:
            # 某个动态字段不可读时只跳过该字段，继续尝试下一个名称来源。
            continue
        resolved = _usable_name(candidate, user_id=user_id)
        if resolved:
            # card 如果只是裸用户 ID，会被 _usable_name 判为缺失，但不会再阻断后面的
            # nickname/name；这比先取 first_non_empty 再统一判定更符合逐层回退语义。
            return resolved
    return ""


def _has_member_join_api_budget(
    context: dict[str, Any],
    required_calls: int,
) -> bool:
    """判断共享 API 额度是否足以覆盖全部潜在富化调用。"""

    try:
        used_calls = int(context.get("api_call_count", 0) or 0)
    except (TypeError, ValueError):
        # 与 platform_api.reserve_api_call 保持一致：损坏的计数字段按尚未使用处理。
        used_calls = 0
    used_calls = max(0, used_calls)
    required_calls = max(0, int(required_calls))
    return used_calls + required_calls <= API_CALL_HARD_LIMIT


def _payload_text(payload: dict[str, Any], keys: tuple[str, ...]) -> str:
    """逐字段读取普通资料文本；坏字段不会阻断后续候选或整条事件。"""

    for key in keys:
        try:
            value = payload.get(key)
            text = clean_text(value)
        except Exception:
            continue
        if text:
            return text
    return ""


def _payload_role(payload: dict[str, Any]) -> str:
    """读取并标准化单个身份字段；不可读值按未知身份省略。"""

    try:
        role_value = payload.get("role")
    except Exception:
        return ""
    try:
        return normalize_role_label(role_value)
    except Exception:
        # 身份是可选扩展字段；其异常不能让成员名称、ID、操作人或环境全部退回总兜底。
        return ""


def _usable_name(value: Any, *, user_id: Any = "") -> str:
    """返回可展示名称；空值或与用户 ID 相同的数字占位返回空字符串。"""

    try:
        name = clean_text(value)
    except Exception:
        return ""
    try:
        resolved_user_id = _normalize_onebot_id(user_id)
    except Exception:
        resolved_user_id = ""
    if name and resolved_user_id and name == resolved_user_id:
        return ""
    return name


def _normalize_onebot_id(value: Any) -> str:
    """归一化 OneBot ID，并把缺失哨兵 ``0/None/null`` 统一视为空。"""

    resolved = normalize_id(value)
    if resolved.lower() in {"", "0", "none", "null"}:
        return ""
    return resolved


def _ids_conflict(left: Any, right: Any) -> bool:
    """仅在两个 ID 都有效且不相同时报告冲突。"""

    left_id = _normalize_onebot_id(left)
    right_id = _normalize_onebot_id(right)
    return bool(left_id and right_id and not same_id(left_id, right_id))


def _normalized_lower(value: Any) -> str:
    """把平台枚举/文本字段归一化成小写字符串。"""

    return clean_text(value).lower()
