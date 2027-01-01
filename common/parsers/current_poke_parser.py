"""当前主消息顶层戳一戳事件解析器。

当前主消息里的 ``Poke`` 组件有两种完全不同的来源：

1. 平台真实下发的戳一戳 notice。此时 ``message_obj.raw_message`` 会携带受信任的
   ``post_type=notice / notice_type=notify / sub_type=poke`` 事件事实。
2. 普通用户消息中携带的 Poke/CQ 消息段。它在 AstrBot 里也会被转换成同一个
   ``Poke`` 组件，但不能因此升级成真实平台事件。

本模块把“组件形态”和“平台事件事实”分开处理：Poke 组件只负责说明当前槽位看起来
像戳一戳；只有受信 raw notice 通过严格校验后，才生成真正的 ``[戳一戳事件]``。
无法证明为真实 notice 的组件会生成 ``[戳一戳防伪说明]``，并在冒号右侧保留固定的
Poke 槽位语义标记，避免用户把伪造文本提升到系统元数据区。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .component_normalizer import normalize_segment
from .platform_api import fetch_group_member_info
from .placeholders import UNKNOWN_ID, UNKNOWN_USER
from .poke_parser import extract_poke_target_id
from .sender_parser import normalize_role_label, resolve_sender_info
from .value_reader import (
    clean_text,
    first_non_empty,
    normalize_id,
    safe_metadata_atom,
    same_id,
)
from ..utils.logging import log_detail


POKE_COMPONENT_MARKER = "[ComponentType.Poke]"
"""Poke 槽位在用户正文区中的固定表示；同名用户文本会由防伪扫描另行标记。"""

POKE_EVENT_NOTICE_PREFIX = "[戳一戳事件]"
"""只有受信平台 notice 才能使用的系统元数据前缀。"""

POKE_SPOOF_NOTICE_PREFIX = "[戳一戳防伪说明]"
"""当前顶层 Poke 无法通过真实性校验，或文字命中保留标记时使用的防伪前缀。"""

UNVERIFIED_POKE_ENRICHMENT_SLOT_LIMIT = 2
"""单条消息最多允许两个未验证 Poke 说明进入可选成员资料富化阶段。"""

_UNVERIFIED_POKE_ENRICHMENT_COUNT_KEY = "unverified_poke_enrichment_slots_used"
"""保存在共享 parse_context 中的未验证 Poke 富化槽位计数键。"""


@dataclass(frozen=True, slots=True)
class PokeParticipantInfo:
    """戳一戳关系中的一个参与者。

    ``user_id`` 与 ``name`` 始终分别保存，避免名称解析失败时把裸 ID 伪装成昵称。
    ``group_role`` 只在调用方开启身份扩展且查询成功时存在；``is_self`` 独立于身份
    开关，用来保证 AI 自身始终能在最终文本末尾标注 ``(你)``。
    """

    user_id: str = ""
    name: str = ""
    group_role: str = ""
    is_self: bool = False


@dataclass(frozen=True, slots=True)
class TrustedPokeEvent:
    """从受信 raw notice 中提取出的真实戳一戳事实。"""

    sender_id: str = ""
    sender_name: str = ""
    sender_group_role: str = ""
    target_id: str = ""
    target_name: str = ""
    target_group_role: str = ""
    environment_id: str = ""
    self_id: str = ""


@dataclass(frozen=True, slots=True)
class CurrentPokeParseResult:
    """单个当前顶层 Poke 槽位的结构化解析结果。"""

    notice: str = ""
    body_text: str = POKE_COMPONENT_MARKER
    is_genuine: bool = False
    sender: PokeParticipantInfo = PokeParticipantInfo()
    target: PokeParticipantInfo = PokeParticipantInfo()


def extract_trusted_poke_event(event: Any) -> TrustedPokeEvent | None:
    """从当前事件提取经过严格校验的真实戳一戳事实。

    真实性只由平台原始事件决定。普通消息中的 Poke 组件、用户输入的
    ``[ComponentType.Poke]`` 或 ``[戳一戳事件]`` 文本都不能进入本函数的成功分支。

    返回:
        raw notice 同时满足 ``notice/notify/poke``、目标 ID 有效、发送者别名互相一致，
        并且 raw 中可用的 self/sender/environment ID 与 AstrBot event 不冲突时返回事实
        对象；否则返回 None。
    """

    raw_message = _read_raw_message(event)
    if raw_message is None:
        # raw_message 缺失时没有可信来源证明这是平台事件。这里必须失败关闭，不能因为
        # 消息链里恰好有 Poke 组件就把普通用户消息判成真实戳一戳。
        return None

    post_type = _normalized_lower(_read_field(raw_message, "post_type"))
    notice_type = _normalized_lower(_read_field(raw_message, "notice_type"))
    sub_type = _normalized_lower(_read_field(raw_message, "sub_type"))
    if (
        post_type != "notice"
        or notice_type != "notify"
        or sub_type != "poke"
    ):
        # 三个字段必须同时命中。普通 post_type=message 即使被 AstrBot 转成 Poke 组件，
        # 也只能进入防伪分支。
        return None

    target_id = _normalize_poke_user_id(_read_field(raw_message, "target_id"))
    if not target_id:
        # AstrBot 的 Poke 默认 id/qq 可能是 0。0 不是真实目标，因此缺失目标的 notice
        # 不能被升级成可信事件。
        return None

    raw_self_id = _normalize_poke_user_id(_read_field(raw_message, "self_id"))
    raw_user_id = _normalize_poke_user_id(_read_field(raw_message, "user_id"))
    raw_operator_id = _normalize_poke_user_id(
        _read_field(raw_message, "operator_id")
    )
    if raw_user_id and raw_operator_id and not same_id(
        raw_user_id,
        raw_operator_id,
    ):
        # OneBot Poke 中 user_id/operator_id 都描述动作发起者。两个有效别名互相冲突时，
        # 不能按字段顺序挑一个继续判真，否则矛盾 raw 数据可能被提升成系统事件。
        return None
    raw_sender_id = raw_user_id or raw_operator_id
    raw_environment_id = _normalize_poke_user_id(
        _read_field(raw_message, "group_id")
    )

    event_self_id = _call_event_text(event, "get_self_id")
    event_sender_id = _call_event_text(event, "get_sender_id")
    event_environment_id = _call_event_text(event, "get_group_id")

    if raw_self_id and event_self_id and not same_id(raw_self_id, event_self_id):
        # 同一个 AstrBot 事件的机器人账号不应前后冲突。冲突时按不可信处理，避免多账号
        # 路由或测试替身错误把别的账号 notice 注入当前消息。
        return None
    if raw_sender_id and event_sender_id and not same_id(
        raw_sender_id,
        event_sender_id,
    ):
        # AstrBot notice 的 sender 应来自已校验一致的 raw user_id/operator_id。它与 event
        # 发送者不一致时仍不猜测哪一边正确，统一失败关闭。
        return None
    if raw_environment_id and event_environment_id and not same_id(
        raw_environment_id,
        event_environment_id,
    ):
        # 环境冲突同样失败关闭，防止把另一个环境里的身份关系写进当前消息。
        return None

    sender_data = _read_mapping(_read_field(raw_message, "sender"))
    sender_name = clean_text(
        first_non_empty(
            sender_data,
            ("card", "nickname", "name", "sender_name"),
        )
    )
    if not sender_name:
        # aiocqhttp notice 常把 event sender nickname 填成裸 ID。这里可以先保存 event
        # 提供的名称，后续参与者解析仍会把“名称等于 ID”视为未解析并查询成员信息。
        sender_name = _event_sender_name(event)

    target_name = clean_text(
        _read_field(raw_message, "target_name")
        or _read_field(raw_message, "target_nickname")
    )

    return TrustedPokeEvent(
        sender_id=raw_sender_id or event_sender_id,
        sender_name=sender_name,
        sender_group_role=clean_text(sender_data.get("role")),
        target_id=target_id,
        target_name=target_name,
        target_group_role=clean_text(_read_field(raw_message, "target_role")),
        environment_id=raw_environment_id or event_environment_id,
        self_id=raw_self_id or event_self_id,
    )


async def parse_current_poke_segment(
    poke_segment: Any,
    *,
    event: Any = None,
    trusted_event: TrustedPokeEvent | None = None,
    allow_genuine: bool = True,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_group_role: bool = False,
) -> CurrentPokeParseResult:
    """解析当前主消息中的一个顶层 Poke 槽位。

    ``allow_genuine`` 由链级展开器控制。一个平台事件只能证明一次真实动作；如果异常消息
    链里出现多个 Poke 槽位，只有第一个与 raw target 匹配的槽位可以消费可信事实，其余
    槽位必须按未通过真实性验证的组件生成防伪说明。
    """

    try:
        seg_type, _ = normalize_segment(poke_segment)
        if seg_type != "poke":
            # 公开函数被误传其他组件时返回空说明，并保留稳定正文占位。链级展开器正常
            # 情况下只会对已经确认的 poke 槽位调用这里。
            return CurrentPokeParseResult(body_text=POKE_COMPONENT_MARKER)

        context = parse_context if isinstance(parse_context, dict) else {}
        resolved_self_id = _normalize_poke_user_id(self_id) or _call_event_text(
            event,
            "get_self_id",
        )
        resolved_self_name = clean_text(self_name) or _call_event_text(
            event,
            "get_self_name",
        )
        component_target_id = _normalize_poke_user_id(
            extract_poke_target_id(poke_segment)
        )

        candidate = trusted_event
        if allow_genuine and candidate is None:
            # 单段公共调用允许自行读取 raw 事实；链级展开器会预先提取一次并显式传入，避免
            # 同一事件重复做真实性检查。
            candidate = extract_trusted_poke_event(event)

        is_genuine = bool(
            allow_genuine
            and candidate is not None
            # 真实 raw notice 还必须在当前顶层工作链中找到带有效目标的 Poke 槽位。
            # 组件目标缺失、默认 id=0、目标别名互相冲突或与 raw target_id 冲突时都失败
            # 关闭；否则仅凭一份 raw 字典就可能把无目标/矛盾组件升级成真实事件。
            and component_target_id
            and same_id(component_target_id, candidate.target_id)
        )

        if is_genuine and candidate is not None:
            # 真实分支的关系事实完全以 raw notice 为准。组件只用于验证 target 一致性，
            # 绝不能用组件里的用户可控字段覆盖 raw sender/target。
            sender_id_value = candidate.sender_id
            sender_name_value = candidate.sender_name
            sender_role_value = candidate.sender_group_role
            target_id_value = candidate.target_id
            target_name_value = candidate.target_name
            target_role_value = candidate.target_group_role
            resolved_environment_id = (
                candidate.environment_id
                or _normalize_poke_user_id(environment_id)
                or _call_event_text(event, "get_group_id")
            )
            # 真实分支应优先采用已通过 raw/event 一致性校验的账号 ID。公共调用方若误传了
            # 另一个 self_id，不能让这个较低可信参数覆盖平台事实、丢失 ``(你)`` 标记或把
            # 成员查询路由到错误机器人账号；只有候选事实确实缺失时才使用调用方回退值。
            resolved_self_id = candidate.self_id or resolved_self_id
            # 真实事件最多只有两名参与者，不受未验证组件攻击面的小额度限制；仍然受公共
            # platform_api 的总 API 硬上限、超时、缓存和异常回退约束。
            allow_member_lookup = True
        else:
            # 防伪分支的真实发送者必须来自当前 event/message_obj.sender。Poke data 中的
            # sender_id/operator_id 可能由普通消息发送者构造，不能作为可信发送者。
            message_obj = getattr(event, "message_obj", None)
            event_sender = getattr(message_obj, "sender", None)
            sender_info = resolve_sender_info(
                sender=event_sender,
                event=event,
                data=None,
                self_id=resolved_self_id,
            )
            sender_id_value = sender_info.user_id
            sender_name_value = sender_info.name
            sender_role_value = sender_info.group_role
            target_id_value = component_target_id
            # 普通消息组件里的 target_name/role 与 target_id 一样都可能由发送者构造。
            # 防伪说明可以明确展示“组件声称指向哪个 ID”，但不能把它自带的伪造昵称或
            # owner/admin 字段提升成可信系统身份。名称和可选身份只能按该 ID 重新查询；
            # 查询失败时分别回退未知用户和省略身份。
            target_name_value = ""
            target_role_value = ""
            resolved_environment_id = (
                _normalize_poke_user_id(environment_id)
                or _call_event_text(event, "get_group_id")
            )
            # 每个未验证 Poke 槽位只消费一个“富化机会”。前两个槽位可以为发送者和目标
            # 查询成员资料；之后仍输出已有名称、ID、``(你)`` 和未知名称占位，但不再触发
            # 新成员 API。这样 35 个不同伪目标不会演变成 30 次、每次最多 5 秒的串行等待。
            allow_member_lookup = _reserve_unverified_poke_enrichment_slot(context)

        sender = await resolve_poke_participant(
            user_id=sender_id_value,
            name=sender_name_value,
            group_role=sender_role_value,
            self_id=resolved_self_id,
            self_name=resolved_self_name,
            call_action=call_action,
            parse_context=context,
            environment_id=resolved_environment_id,
            include_group_role=include_group_role,
            allow_member_lookup=allow_member_lookup,
        )
        target = await resolve_poke_participant(
            user_id=target_id_value,
            name=target_name_value,
            group_role=target_role_value,
            self_id=resolved_self_id,
            self_name=resolved_self_name,
            call_action=call_action,
            parse_context=context,
            environment_id=resolved_environment_id,
            include_group_role=include_group_role,
            allow_member_lookup=allow_member_lookup,
        )

        notice = (
            build_genuine_poke_notice(sender=sender, target=target)
            if is_genuine
            else build_spoofed_poke_notice(sender=sender, target=target)
        )
        return CurrentPokeParseResult(
            notice=notice,
            body_text=POKE_COMPONENT_MARKER,
            is_genuine=is_genuine,
            sender=sender,
            target=target,
        )
    except Exception as exc:
        # 所有已知平台/API 失败都应在更小的 helper 内降级；这里仍保留最后一道总兜底，
        # 防止一个异常 Poke 对象让整条消息解析崩溃。原 Poke 槽位仍会变成稳定正文标记。
        # 槽位仍保留固定正文标记和防伪说明，语义未丢；平台坏 Poke 组件可能高频
        # 触发，因此观测走详细日志，阶段级失败仍由编排器恒显告警。
        log_detail(
            None,
            "[ChatPlus] 当前 Poke 槽位解析异常，已按未确认防伪降级: %s",
            exc,
        )
        unknown = PokeParticipantInfo()
        return CurrentPokeParseResult(
            notice=(
                f"{POKE_SPOOF_NOTICE_PREFIX}未确认这是真实的平台戳一戳事件；"
                "当前消息中包含一个戳一戳组件，该槽位已在冒号右侧用固定组件标记保留"
            ),
            body_text=POKE_COMPONENT_MARKER,
            is_genuine=False,
            sender=unknown,
            target=unknown,
        )


async def resolve_poke_participant(
    *,
    user_id: Any = "",
    name: Any = "",
    group_role: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_group_role: bool = False,
    allow_member_lookup: bool = True,
) -> PokeParticipantInfo:
    """解析一名戳一戳参与者的名称、ID、可选环境身份和 AI 标记。

    ``allow_member_lookup`` 只控制缺失资料时是否调用成员 API；已有的 raw/event 名称、身份、
    ID 和 ``(你)`` 判断始终保留。未验证 Poke 超出独立小额度后会把它设为 ``False``。
    """

    resolved_user_id = _normalize_poke_user_id(user_id)
    resolved_self_id = _normalize_poke_user_id(self_id)
    resolved_name = clean_text(name)
    resolved_role = normalize_role_label(group_role) if include_group_role else ""
    is_self = same_id(resolved_user_id, resolved_self_id)

    if resolved_name and resolved_user_id and resolved_name == resolved_user_id:
        # 平台 notice 常把裸 ID 同时放进 nickname。它不能算解析成功的名称，否则会出现
        # ``123(ID:123)`` 这种误导文本。
        resolved_name = ""

    if is_self and not resolved_name:
        # self_name 是调用方显式参数或 event getter 提供的自身名称回退，应在决定是否查询
        # 成员 API 之前使用。它不等同于 raw 事件事实，下一分支仍会排除“名称只是裸 ID”的
        # 适配器占位；身份开关开启时也仍可继续查询 role。
        resolved_name = clean_text(self_name)

    if resolved_name and resolved_user_id and resolved_name == resolved_user_id:
        # self_name 也可能只是适配器用机器人 ID 填出的占位值。它与普通 nickname 一样不能
        # 算作已解析名称，必须清空后继续尝试成员查询，避免输出 ``999(ID:999)(你)``。
        resolved_name = ""

    member_info: dict[str, Any] | None = None
    needs_member_name = bool(resolved_user_id and not resolved_name)
    needs_member_role = bool(
        include_group_role and resolved_user_id and not resolved_role
    )
    if allow_member_lookup and (needs_member_name or needs_member_role):
        try:
            member_info = await fetch_group_member_info(
                call_action,
                group_id=environment_id,
                user_id=resolved_user_id,
                self_id=resolved_self_id,
                parse_context=parse_context,
            )
        except Exception as exc:
            # fetch_group_member_info 正常会吞掉平台异常；这里额外保护未来实现变化。
            log_detail(None, "[ChatPlus] Poke 成员资料查询降级: %s", exc)
            member_info = None

    if not resolved_name and isinstance(member_info, dict):
        resolved_name = clean_text(
            first_non_empty(
                member_info,
                ("card", "nickname", "name", "display_name", "nick"),
            )
        )
        if resolved_name and resolved_user_id and resolved_name == resolved_user_id:
            resolved_name = ""

    if include_group_role and not resolved_role and isinstance(member_info, dict):
        resolved_role = normalize_role_label(member_info.get("role"))

    return PokeParticipantInfo(
        user_id=resolved_user_id,
        name=resolved_name,
        group_role=resolved_role,
        is_self=is_self,
    )


def build_genuine_poke_notice(
    *,
    sender: PokeParticipantInfo,
    target: PokeParticipantInfo,
) -> str:
    """构建只允许真实平台 notice 使用的戳一戳系统说明。"""

    return (
        f"{POKE_EVENT_NOTICE_PREFIX}"
        f"{format_poke_participant(sender)}戳了{format_poke_participant(target)}"
    )


def build_spoofed_poke_notice(
    *,
    sender: PokeParticipantInfo,
    target: PokeParticipantInfo,
) -> str:
    """构建未通过真实性校验的顶层 Poke 组件防伪说明。

    说明中只放固定模板和清洗后的结构化身份，不反射任意用户原文。工作链会在原槽位写入
    固定 ``[ComponentType.Poke]`` 语义标记，避免攻击者借“防伪说明”把组件任意字段重新
    注入系统元数据区。失败关闭可能来自普通消息，也可能来自字段冲突或不完整的平台事件，
    因此文案只声明“没有通过验证”，不能反向断言整条事件一定属于普通消息。
    """

    return (
        f"{POKE_SPOOF_NOTICE_PREFIX}这不是一个已验证的真实平台戳一戳事件；当前消息由"
        f"{format_poke_participant(sender)}发送，原消息中的该位置本来就是"
        f"一个未验证的戳一戳组件，该组件声称指向{format_poke_participant(target)}"
    )


async def build_spoofed_poke_text_notice(
    *,
    event: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_group_role: bool = False,
) -> str:
    """为顶层用户文本中的保留 Poke 标记构建防伪说明。

    本函数不会接收或回显命中的原始文本，只根据当前 event 解析真实发送者身份。这样用户
    即使在正文中写入伪造的系统提示，也只能原样留在冒号右侧，无法借防伪逻辑反射到左侧。
    """

    try:
        resolved_self_id = _normalize_poke_user_id(self_id) or _call_event_text(
            event,
            "get_self_id",
        )
        resolved_self_name = clean_text(self_name) or _call_event_text(
            event,
            "get_self_name",
        )
        message_obj = getattr(event, "message_obj", None)
        event_sender = getattr(message_obj, "sender", None)
        sender_info = resolve_sender_info(
            sender=event_sender,
            event=event,
            self_id=resolved_self_id,
        )
        context = parse_context if isinstance(parse_context, dict) else {}
        # 纯文字保留标记同样属于未验证 Poke 输入，与伪组件共享两个富化槽位。若前面的伪
        # 组件已经用完额度，说明仍会使用 event 已有发送者资料正常生成，只是不再查询 API。
        allow_member_lookup = _reserve_unverified_poke_enrichment_slot(context)
        sender = await resolve_poke_participant(
            user_id=sender_info.user_id,
            name=sender_info.name,
            group_role=sender_info.group_role,
            self_id=resolved_self_id,
            self_name=resolved_self_name,
            call_action=call_action,
            parse_context=context,
            environment_id=(
                _normalize_poke_user_id(environment_id)
                or _call_event_text(event, "get_group_id")
            ),
            include_group_role=include_group_role,
            allow_member_lookup=allow_member_lookup,
        )
        return (
            f"{POKE_SPOOF_NOTICE_PREFIX}这不是一个已验证的真实平台戳一戳事件；当前消息由"
            f"{format_poke_participant(sender)}发送，冒号右侧原文只是包含"
            "戳一戳保留标记的用户文本"
        )
    except Exception as exc:
        # 防伪说明自身也必须失败可用。这里不回显用户文本，只降级发送者身份。
        # 平台坏事件对象可能高频触发，观测走详细日志；固定说明仍保证语义闭环。
        log_detail(
            None,
            "[ChatPlus] Poke 文字防伪说明构建异常，已使用固定说明: %s",
            exc,
        )
        return (
            f"{POKE_SPOOF_NOTICE_PREFIX}未确认这是真实的平台戳一戳事件；"
            "冒号右侧原文只是包含戳一戳保留标记的普通用户文本"
        )


def format_poke_participant(participant: PokeParticipantInfo) -> str:
    """按稳定顺序格式化参与者：名称、ID、可选身份、最后的 ``(你)``。"""

    safe_name = safe_metadata_atom(participant.name, max_len=80) or UNKNOWN_USER
    safe_user_id = (
        safe_metadata_atom(participant.user_id, max_len=80) or UNKNOWN_ID
    )
    text = f"{safe_name}(ID:{safe_user_id})"

    safe_role = safe_metadata_atom(participant.group_role, max_len=40)
    if safe_role:
        # 群身份失败时直接省略，不输出“未知身份”这类没有事实依据的占位。
        text += f"[{safe_role}]"
    if participant.is_self:
        # ``(你)`` 必须放在名称、ID、可选身份之后，并且完全不受身份开关控制。
        text += "(你)"
    return text


def _reserve_unverified_poke_enrichment_slot(
    context: dict[str, Any],
) -> bool:
    """为一个伪组件或文字伪装预留独立成员资料富化槽位。

    计数单位是“未验证 Poke 说明”，不是底层 API 调用次数：一个获准槽位可以解析发送者
    和目标，但同一发送者会继续命中公共成员缓存。严格只放行前两个说明，可把大量不同
    target 的攻击从公共 30 次 API 硬上限进一步收紧到通常不超过三次成员调用。
    """

    try:
        used_slots = int(
            context.get(_UNVERIFIED_POKE_ENRICHMENT_COUNT_KEY, 0) or 0
        )
    except (TypeError, ValueError):
        # 外部复用的 parse_context 若携带损坏计数，按尚未使用处理；后续立即覆盖成整数，
        # 避免一个无关上下文字段让整条消息失去基本的首槽富化能力。
        used_slots = 0
    used_slots = max(used_slots, 0)
    if used_slots >= UNVERIFIED_POKE_ENRICHMENT_SLOT_LIMIT:
        return False
    context[_UNVERIFIED_POKE_ENRICHMENT_COUNT_KEY] = used_slots + 1
    return True


def _read_raw_message(event: Any) -> Any:
    """读取 AstrBot event 上保留的平台原始消息。"""

    try:
        message_obj = getattr(event, "message_obj", None)
        return (
            getattr(message_obj, "raw_message", None)
            if message_obj is not None
            else None
        )
    except Exception:
        # 动态事件代理可能在读取属性时抛错；raw 不可读等价于无法证明真实事件。
        return None


def _read_field(source: Any, key: str) -> Any:
    """从 Mapping、带 get 方法的事件对象或普通属性中安全读取字段。"""

    if source is None:
        return None
    try:
        # collections.abc 的运行时实例检查可能读取动态代理的 ``__class__``；连这一步
        # 都必须包含在异常边界内，不能假设 isinstance 对任意平台代理都绝对安全。
        is_mapping = isinstance(source, Mapping)
    except Exception:
        is_mapping = False
    if is_mapping:
        try:
            # Mapping 子类仍可能覆盖 get 并在读取动态字段时抛错；真实性输入不可读时
            # 必须按字段缺失失败关闭，不能让异常离开本 helper。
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


def _read_mapping(value: Any) -> dict[str, Any]:
    """把嵌套平台对象安全复制成脱离原对象的浅拷贝字典。"""

    try:
        is_mapping = isinstance(value, Mapping)
    except Exception:
        is_mapping = False
    if is_mapping:
        try:
            return dict(value)
        except Exception:
            return {}
    try:
        items = getattr(value, "items", None)
    except Exception:
        items = None
    if callable(items):
        try:
            return dict(items())
        except Exception:
            return {}
    return {}


def _event_sender_name(event: Any) -> str:
    """按 event 方法、message_obj.sender 的顺序读取当前真实发送者名称。"""

    name = _call_event_text(event, "get_sender_name")
    if name:
        return name
    try:
        message_obj = getattr(event, "message_obj", None)
        sender = (
            getattr(message_obj, "sender", None)
            if message_obj is not None
            else None
        )
        return clean_text(
            getattr(sender, "card", None)
            or getattr(sender, "nickname", None)
            or getattr(sender, "name", None)
        )
    except Exception:
        return ""


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用 AstrBot event 的同步取值方法。"""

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


def _normalize_poke_user_id(value: Any) -> str:
    """归一化戳一戳用户 ID，并把 Poke 默认值 0 视为未知。"""

    resolved = normalize_id(value)
    if resolved.lower() in {"", "0", "none", "null"}:
        return ""
    return resolved


def _normalized_lower(value: Any) -> str:
    """把平台枚举/字符串字段转换成小写文本。"""

    return clean_text(value).lower()
