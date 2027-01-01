"""当前完整消息的唯一公共编排器。

所有聊天入口都应通过本模块执行当前消息的完整解析，而不是各自在群聊/私聊目录复制阶段
顺序。固定顺序为：Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余通用组件 ->
发送者/时间/环境前缀 -> 系统说明 -> 渲染。所有阶段共享同一个 ``parse_context`` 和同一个
``call_action``，因此 API 预算、缓存命中及失败回退不会因入口不同而分叉。
"""

from __future__ import annotations

from typing import Any

from ..models.config import MessageParsingConfig
from ..models.current_message import (
    CurrentMessageParsingOptions,
    CurrentMessageParsingResult,
)
from .chain_renderer import render_chain_text, render_segment_text
from .current_at_chain_expander import (
    build_fallback_current_at_expansion,
    expand_current_at_chain,
)
from .current_chain_parser import parse_current_chain_in_place
from .current_forward_chain_expander import (
    build_fallback_current_forward_expansion,
    expand_current_forward_chain,
)
from .current_poke_chain_expander import (
    CurrentPokeExpansionResult,
    build_fallback_current_poke_expansion,
    expand_current_poke_chain,
)
from .current_reply_chain_expander import (
    build_fallback_current_reply_expansion,
    expand_current_reply_chain,
)
from .event_message_reader import extract_event_raw_message_content
from .onebot_message_reconciler import recover_onebot_message_chain
from .identity_parser import resolve_group_info, resolve_group_role
from .member_join_parser import (
    MemberJoinParseResult,
    TrustedMemberJoinEvent,
    build_fallback_member_join_result,
    extract_trusted_member_join_event,
    is_verified_member_join_fact,
    parse_member_join_notice,
)
from .message_prefix_parser import (
    append_current_message_notices,
    build_current_message_prefix,
)
from .parser_runtime import build_parser_runtime
from .placeholders import UNKNOWN_SEGMENT
from .platform_api import resolve_call_action
from .sender_parser import SenderInfo, resolve_sender_info
from .text_segment import make_text_segment
from .timestamp_parser import resolve_message_timestamp
from .value_reader import clean_text, normalize_id
from .working_chain import build_working_chain
from ..utils.logging import log_always, log_detail, log_safely


# ``None`` 是“调用方已读取但平台没有 raw”的合法结果；独立 sentinel 才表示未提供。
_RAW_EVENT_CONTENT_UNSET = object()


def build_current_message_parsing_options(
    config: MessageParsingConfig,
) -> CurrentMessageParsingOptions:
    """把公共标准化配置映射成完整消息编排选项。"""

    return CurrentMessageParsingOptions(
        include_sender=config.include_sender,
        include_timestamp=config.include_timestamp,
        include_environment=config.include_environment,
        include_group_role=config.include_group_role,
        enable_member_join_parsing=config.enable_member_join_parsing,
        include_member_join_operator=config.include_member_join_operator,
        include_member_join_self_id=config.include_member_join_self_id,
        include_member_join_group_role=config.include_group_role,
        include_at_role=config.include_at_group_role,
        include_poke_group_role=config.include_poke_group_role,
        force_reply_metadata=True,
        include_reply_role=config.include_reply_group_role,
        include_reply_environment_name=config.include_reply_group_name,
        include_reply_environment_id=config.include_reply_group_id,
        forward_message_config=config.forward_message,
    )


async def parse_current_message(
    raw_content: Any,
    *,
    event: Any = None,
    bot: Any = None,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    trusted_member_join_event: TrustedMemberJoinEvent | None = None,
    raw_event_content: Any = _RAW_EVENT_CONTENT_UNSET,
    options: CurrentMessageParsingOptions | None = None,
    logger: Any = None,
) -> CurrentMessageParsingResult:
    """按唯一公共顺序解析一条当前完整消息并返回结构化结果。

    调用方传入的 ``raw_content`` 和 event 原始链只读使用。编排器只替换顶层工作链副本的
    槽位；每个专用阶段都有独立链级异常边界，阶段内部已经成功替换的槽位会原样保留，
    未处理槽位继续交给后续阶段或稳定占位回退。
    """

    resolved_options = options or CurrentMessageParsingOptions()
    resolved_self_id = _safe_normalize_id(self_id) or _call_event_text(
        event,
        "get_self_id",
    )
    resolved_self_name = _safe_clean_text(self_name) or _call_event_text(
        event,
        "get_self_name",
    )
    environment_id = _safe_normalize_id(group_id) or _call_event_text(
        event,
        "get_group_id",
    )
    shared_context = parse_context if isinstance(parse_context, dict) else {}
    resolved_bot = bot if bot is not None else _read_event_bot(event)
    resolved_call_action = _resolve_call_action(
        call_action,
        event=event,
        bot=resolved_bot,
        logger=logger,
    )
    trusted_event = _resolve_member_join_event(
        event,
        supplied=trusted_member_join_event,
        enabled=resolved_options.enable_member_join_parsing,
        logger=logger,
    )
    raw_content = recover_onebot_message_chain(raw_content, event=event)
    working_chain = _build_working_chain_safely(raw_content, logger=logger)
    log_detail(logger, "[ChatPlus] 开始解析当前消息，工作链 %d 个槽位", len(working_chain))

    # 每个阶段接收并返回同一顶层工作链对象；只替换自己负责的槽位，不重新读取 event 链。
    working_chain = await _run_reply_stage(
        working_chain,
        event=event,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        options=resolved_options,
        logger=logger,
    )
    log_detail(logger, "[ChatPlus] Reply 阶段结束，进入 At 解析")
    working_chain, at_notices = await _run_at_stage(
        working_chain,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        environment_id=environment_id,
        options=resolved_options,
        logger=logger,
    )
    log_detail(logger, "[ChatPlus] At 阶段结束，进入 Poke 解析")
    poke_result = await _run_poke_stage(
        working_chain,
        source_content=raw_content,
        event=event,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        environment_id=environment_id,
        options=resolved_options,
        logger=logger,
    )
    working_chain = poke_result.chain
    log_detail(logger, "[ChatPlus] Poke 阶段结束，检查成员加入通知")
    member_join_result = await _run_member_join_stage(
        event,
        trusted_event=trusted_event,
        call_action=resolved_call_action,
        parse_context=shared_context,
        options=resolved_options,
        logger=logger,
    )
    log_detail(logger, "[ChatPlus] 成员加入检查结束，进入 Forward 解析")
    working_chain = await _run_forward_stage(
        working_chain,
        source_content=raw_content,
        raw_event_content=raw_event_content,
        event=event,
        bot=resolved_bot,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        options=resolved_options,
        logger=logger,
    )
    log_detail(logger, "[ChatPlus] Forward 阶段结束，进入其余组件解析")
    working_chain = await _run_remaining_stage(
        working_chain,
        event=event,
        bot=resolved_bot,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        environment_id=environment_id,
        options=resolved_options,
        logger=logger,
    )

    # 元数据故意排在所有正文组件之后。这样低 API 预算始终先服务 Reply/At/Poke 等原槽位，
    # 当前发送者群身份不会只因某个入口提前构建前缀而抢走第一笔查询额度。
    log_detail(logger, "[ChatPlus] 组件解析结束，开始组装元数据")
    metadata_prefix = await _build_metadata_prefix_stage(
        event=event,
        sender_name=sender_name,
        sender_id=sender_id,
        timestamp=timestamp,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
        self_id=resolved_self_id,
        self_name=resolved_self_name,
        call_action=resolved_call_action,
        parse_context=shared_context,
        trusted_member_join_event=trusted_event,
        options=resolved_options,
        logger=logger,
    )
    member_join_notice = (
        member_join_result.notice
        if member_join_result is not None and member_join_result.notice
        else ""
    )
    metadata_notices = tuple(
        notice
        for notice in (
            *at_notices,
            *poke_result.metadata_notices,
            member_join_notice,
        )
        if notice
    )
    metadata_prefix = _append_notices_safely(
        metadata_prefix,
        metadata_notices,
        logger=logger,
    )

    # 渲染是最后一步；它只读取已经解析完成的工作链，不重新理解或消费任何组件/API。
    body_text = _render_chain_safely(working_chain, logger=logger)
    final_text = _combine_prefix_and_body_safely(
        metadata_prefix,
        body_text,
        logger=logger,
    )
    log_detail(logger, "[ChatPlus] 当前消息渲染结束，正文非空=%s，系统说明 %d 条",
               bool(body_text), len(metadata_notices))
    return CurrentMessageParsingResult(
        text=final_text,
        body_text=body_text,
        metadata_prefix=metadata_prefix,
        metadata_notices=metadata_notices,
        member_join_notice=member_join_notice,
        parsed_chain=tuple(working_chain),
    )


async def _run_reply_stage(
    chain: list[Any],
    *,
    event: Any,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> list[Any]:
    """只执行当前顶层 Reply 阶段；链级失败时保留已完成槽位。"""

    try:
        result = await expand_current_reply_chain(
            chain,
            event=event,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            max_depth=options.max_depth,
            depth=options.depth,
            force_required_metadata=options.force_reply_metadata,
            include_role=options.include_reply_role,
            include_environment_name=options.include_reply_environment_name,
            include_environment_id=options.include_reply_environment_id,
            forward_message_config=options.forward_message_config,
        )
        return result.chain
    except Exception as exc:
        _log_stage_failure(logger, "Reply", exc)
        try:
            # 链级失败时仍要把可识别的 Reply 槽位替换成稳定占位，避免 renderer 静默丢弃。
            return build_fallback_current_reply_expansion(chain).chain
        except Exception:
            log_always(
                logger,
                "error",
                "[ChatPlus] Reply 阶段兜底构造失败，保留原工作链",
            )
            return chain


async def _run_at_stage(
    chain: list[Any],
    *,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    environment_id: str,
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> tuple[list[Any], tuple[str, ...]]:
    """只执行当前顶层 At 阶段并返回结构化系统说明。"""

    try:
        result = await expand_current_at_chain(
            chain,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            environment_id=environment_id,
            include_target_role=options.include_at_role,
        )
        return result.chain, result.metadata_notices
    except Exception as exc:
        _log_stage_failure(logger, "At", exc)
        try:
            # 链级失败时仍要把可识别的 At 槽位替换成稳定占位，避免 renderer 静默丢弃。
            return build_fallback_current_at_expansion(chain).chain, ()
        except Exception:
            log_always(
                logger,
                "error",
                "[ChatPlus] At 阶段兜底构造失败，保留原工作链",
            )
            return chain, ()


async def _run_poke_stage(
    chain: list[Any],
    *,
    source_content: Any,
    event: Any,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    environment_id: str,
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> CurrentPokeExpansionResult:
    """只执行当前顶层 Poke 阶段；异常时逐槽写入公共稳定回退。"""

    try:
        return await expand_current_poke_chain(
            chain,
            source_content=source_content,
            event=event,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            environment_id=environment_id,
            include_participant_role=options.include_poke_group_role,
        )
    except Exception as exc:
        _log_stage_failure(logger, "Poke", exc)
        try:
            return build_fallback_current_poke_expansion(chain)
        except Exception:
            # 兜底构造自身失败时至少保留原工作链，最终渲染仍有稳定占位边界。
            log_always(
                logger,
                "error",
                "[ChatPlus] Poke 阶段兜底构造失败，保留原工作链",
            )
            return CurrentPokeExpansionResult(chain=chain)


async def _run_member_join_stage(
    event: Any,
    *,
    trusted_event: TrustedMemberJoinEvent | None,
    call_action: Any,
    parse_context: dict[str, Any],
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> MemberJoinParseResult | None:
    """只解析可信成员加入事实；非目标事件不产生 notice 或 API 调用。"""

    if trusted_event is None:
        return None
    try:
        return await parse_member_join_notice(
            event,
            trusted_event=trusted_event,
            call_action=call_action,
            parse_context=parse_context,
            include_member=options.include_sender,
            include_operator=options.include_member_join_operator,
            include_timestamp=options.include_timestamp,
            include_self_id=options.include_member_join_self_id,
            include_environment=options.include_environment,
            include_group_role=options.include_member_join_group_role,
        )
    except Exception as exc:
        _log_stage_failure(logger, "成员加入", exc)
        try:
            return build_fallback_member_join_result(
                trusted_event,
                event=event,
                include_member=options.include_sender,
                include_operator=options.include_member_join_operator,
                include_timestamp=options.include_timestamp,
                include_self_id=options.include_member_join_self_id,
                include_environment=options.include_environment,
            )
        except Exception:
            log_always(
                logger,
                "error",
                "[ChatPlus] 成员加入阶段兜底构造失败，放弃本次 notice",
            )
            return None


async def _run_forward_stage(
    chain: list[Any],
    *,
    source_content: Any,
    raw_event_content: Any,
    event: Any,
    bot: Any,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> list[Any]:
    """只执行顶层 Forward 阶段；链级失败时保留前序槽位并补剩余 Forward。"""

    raw_source = (
        _extract_raw_event_content_safely(event, logger=logger)
        if raw_event_content is _RAW_EVENT_CONTENT_UNSET
        else raw_event_content
    )
    try:
        result = await expand_current_forward_chain(
            chain,
            source_content=source_content,
            raw_event_content=raw_source,
            event=event,
            bot=bot,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            max_depth=options.forward_message_config.max_nesting_depth,
            depth=options.depth,
            forward_config=options.forward_message_config,
        )
        return result.chain
    except Exception as exc:
        _log_stage_failure(logger, "Forward", exc)
        try:
            return build_fallback_current_forward_expansion(chain).chain
        except Exception:
            log_always(
                logger,
                "error",
                "[ChatPlus] Forward 阶段兜底构造失败，保留原工作链",
            )
            return chain


async def _run_remaining_stage(
    chain: list[Any],
    *,
    event: Any,
    bot: Any,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    environment_id: str,
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> list[Any]:
    """只解析专用阶段后剩余的通用组件；异常时保留已经替换的每个槽位。"""

    try:
        # runtime 构建会接触 event/bot/动态参数，也属于“剩余通用组件”阶段边界；不能让
        # 构造期异常绕过与真正逐槽解析相同的降级语义。
        runtime = build_parser_runtime(
            event=event,
            bot=bot,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            max_depth=options.max_depth,
            depth=options.depth,
            current_at_environment_id=environment_id,
            include_current_at_role=options.include_at_role,
            force_current_reply_metadata=options.force_reply_metadata,
            include_current_reply_role=options.include_reply_role,
            include_current_reply_environment_name=options.include_reply_environment_name,
            include_current_reply_environment_id=options.include_reply_environment_id,
            forward_message_config=options.forward_message_config,
        )
        return await parse_current_chain_in_place(chain, runtime)
    except Exception as exc:
        # parse_current_chain_in_place 逐槽替换同一列表；即使未来某个适配器触发链级异常，
        # 此刻 chain 中已经完成的槽位也必须继续进入前缀与最终渲染，不能回滚整条消息。
        _log_stage_failure(logger, "剩余通用组件", exc)
        for index, segment in enumerate(chain):
            try:
                text = render_segment_text(segment)
            except Exception:
                text = UNKNOWN_SEGMENT
            # 最后文本化同时封住 parsed_chain 出口，不能把未处理的原平台对象交给下游。
            chain[index] = {"type": "text", "data": {"text": text}}
        return chain


async def _build_metadata_prefix_stage(
    *,
    event: Any,
    sender_name: Any,
    sender_id: Any,
    timestamp: Any,
    group_role: Any,
    group_name: Any,
    group_id: Any,
    self_id: str,
    self_name: str,
    call_action: Any,
    parse_context: dict[str, Any],
    trusted_member_join_event: TrustedMemberJoinEvent | None,
    options: CurrentMessageParsingOptions,
    logger: Any,
) -> str:
    """只构建正文完成后的当前发送者/时间/环境前缀。"""

    if trusted_member_join_event is not None:
        # 成员加入 notice 已按相同开关表达成员、时间和环境；普通事件 sender 常只是数字 ID，
        # 再构建外层普通前缀会重复时间并引入错误昵称。
        return ""

    try:
        sender_info = resolve_sender_info(
            sender_name=sender_name,
            sender_id=sender_id,
            event=event,
            self_id=self_id,
        )
    except Exception as exc:
        _log_stage_failure(logger, "当前发送者字段", exc)
        sender_info = SenderInfo(
            name=_safe_clean_text(sender_name),
            user_id=_safe_normalize_id(sender_id),
        )

    timestamp_value = 0
    if options.include_timestamp:
        try:
            timestamp_value = resolve_message_timestamp(
                timestamp=timestamp,
                event=event,
            )
        except Exception as exc:
            _log_stage_failure(logger, "当前消息时间", exc)

    include_environment = options.include_environment and options.include_sender
    resolved_group_name, resolved_group_id = await _resolve_prefix_environment(
        event=event,
        group_name=group_name,
        group_id=group_id,
        include_environment=include_environment,
        call_action=call_action,
        self_id=self_id,
        parse_context=parse_context,
        logger=logger,
    )
    # 显式 group_role 是旧公共入口已经解析好的调用方事实，始终保持兼容展示；自动补齐
    # 的群成员资料受 include_group_role 控制。AstrBot event.role 属于全局管理员权限，
    # 不参与群身份推断，未知群身份只能按共享预算查询平台 API，失败时保持未知。
    role = _safe_clean_text(group_role)
    if options.include_group_role and options.include_sender and not role:
        role = sender_info.group_role
        if not role:
            role = await _resolve_current_sender_role(
                event=event,
                call_action=call_action,
                parse_context=parse_context,
                group_id=resolved_group_id or _call_event_text(event, "get_group_id"),
                sender_id=sender_info.user_id or _call_event_text(event, "get_sender_id"),
                self_id=self_id,
                logger=logger,
            )

    try:
        return build_current_message_prefix(
            sender_name=sender_info.name,
            sender_id=sender_info.user_id,
            timestamp=timestamp_value,
            self_id=self_id,
            self_name=self_name,
            group_role=role,
            group_name=resolved_group_name,
            group_id=resolved_group_id,
            include_sender=options.include_sender,
            include_timestamp=options.include_timestamp,
            include_environment=include_environment,
        )
    except Exception as exc:
        _log_stage_failure(logger, "当前消息前缀", exc)
        return ""


async def _resolve_prefix_environment(
    *,
    event: Any,
    group_name: Any,
    group_id: Any,
    include_environment: bool,
    call_action: Any,
    self_id: str,
    parse_context: dict[str, Any],
    logger: Any,
) -> tuple[str, str]:
    """按显式值优先规则解析前缀环境；开关关闭时不读取事件环境对象。"""

    resolved_name = _safe_clean_text(group_name)
    resolved_id = _safe_normalize_id(group_id)
    if not include_environment or event is None or (resolved_name and resolved_id):
        return resolved_name, resolved_id
    try:
        info = await resolve_group_info(
            event=event,
            group_id=resolved_id,
            include_group_info=True,
            call_action=call_action,
            self_id=self_id,
            parse_context=parse_context,
        )
    except Exception as exc:
        _log_stage_failure(logger, "当前消息环境", exc)
        return resolved_name, resolved_id
    return resolved_name or info.group_name, resolved_id or info.group_id


async def _resolve_current_sender_role(
    *,
    event: Any,
    call_action: Any,
    parse_context: dict[str, Any],
    group_id: Any,
    sender_id: Any,
    self_id: Any,
    logger: Any,
) -> str:
    """在全部正文组件之后查询当前发送者身份，并共享同一 API 预算。"""

    try:
        return await resolve_group_role(
            event=event,
            call_action=call_action,
            group_id=group_id,
            user_id=sender_id,
            self_id=self_id,
            parse_context=parse_context,
        )
    except Exception as exc:
        _log_stage_failure(logger, "当前发送者群身份", exc)
        return ""


def _resolve_member_join_event(
    event: Any,
    *,
    supplied: TrustedMemberJoinEvent | None,
    enabled: bool,
    logger: Any = None,
) -> TrustedMemberJoinEvent | None:
    """验证入口事实；缺失或失效时从当前 event 同步重新提取。"""

    if not enabled:
        return None
    if is_verified_member_join_fact(supplied, event=event):
        return supplied
    try:
        return extract_trusted_member_join_event(event)
    except Exception as exc:
        # 提取失败意味着本次消息不生成成员加入 notice；详细日志保留失败原因。
        log_detail(logger, "[ChatPlus] 成员加入事实提取失败，本次不生成加入 notice: %s", exc)
        return None


def _build_working_chain_safely(raw_content: Any, *, logger: Any) -> list[Any]:
    """构建唯一工作链副本；异常输入用明确未知消息段占位而不静默消失。"""

    try:
        return build_working_chain(raw_content)
    except Exception as exc:
        _log_stage_failure(logger, "工作链构建", exc)
        # 只有真正发生异常才输出占位；None、空字符串或空列表等合法无内容输入会由
        # build_working_chain 正常返回空链，不应被误报为未知消息段。
        return [make_text_segment(UNKNOWN_SEGMENT)]


def _extract_raw_event_content_safely(event: Any, *, logger: Any = None) -> Any:
    """安全读取仅供 Forward 序号配对使用的 raw event 内容。"""

    try:
        return extract_event_raw_message_content(event)
    except Exception as exc:
        # raw 只用于补足 Forward 候选，失败不丢当前槽位；详细日志保留原因。
        log_detail(logger, "[ChatPlus] raw 事件内容读取失败，按无 raw 候选处理: %s", exc)
        return None


def _resolve_call_action(
    call_action: Any,
    *,
    event: Any,
    bot: Any,
    logger: Any = None,
) -> Any:
    """只解析一次平台 API 入口；动态事件代理异常时按无 API 降级。"""

    if callable(call_action):
        return call_action
    try:
        return resolve_call_action(event=event, bot=bot)
    except Exception as exc:
        # API 入口解析失败会让 Reply/Forward/Poke 等富化全部退化，属于可见降级。
        log_always(
            logger,
            "warning",
            "[ChatPlus] 平台 API 入口解析失败，按无 API 降级: %s",
            exc,
        )
        return None


def _render_chain_safely(chain: list[Any], *, logger: Any) -> str:
    """整链渲染失败后逐槽尝试；单槽也失败才进入独立最小文本读取。

    已能渲染的槽位按原顺序保留，坏槽位不会遮住后续正文。最小读取不依赖渲染器、
    归一化或平台请求，避免两个层级实际调用同一个坏组件后把可读原文误判为不存在。
    此备用只保证文本和占位可继续，不保证维持常规渲染器的所有块级换行格式。
    """

    try:
        return render_chain_text(chain)
    except Exception as exc:
        _log_stage_failure(logger, "最终渲染", exc)

    parts: list[str] = []
    for segment in chain:
        try:
            text = render_chain_text([segment])
        except Exception as exc:
            # 同一渲染器可能整体失效；不把它的异常等同于原槽位没有可读文字。
            log_detail(logger, "[ChatPlus] 单槽渲染失败，使用独立最小文本读取: %s", exc)
            text = _read_last_resort_text(segment)
        if text:
            parts.append(text)
    return "".join(parts).strip()


def _read_last_resort_text(segment: Any) -> str:
    """不调用归一化、组件处理器或渲染器，只读明确文本；失败写固定未知段。

    字符串直接保留；字典必须明确标成 text/plain，再按 text/content/message/data
    读取载荷；对象也必须有可识别文本类型，只读 text 属性。字典使用内建 get 绕开
    子类覆写。合法空文本返回空字符串，非文本或异常读取返回 UNKNOWN_SEGMENT。
    不对未知整对象直接调用 str/repr，不把媒体地址或通知字段猜成原文，也不触发 API。
    """

    try:
        if isinstance(segment, str):
            return str(segment)
        if isinstance(segment, dict):
            kind = dict.get(segment, "type", "")
            if not isinstance(kind, str) or str.lower(kind) not in {"text", "plain"}:
                return UNKNOWN_SEGMENT
            data = dict.get(segment, "data", segment)
            if isinstance(data, dict):
                for key in ("text", "content", "message", "data"):
                    value = dict.get(data, key)
                    if value is not None and value != "":
                        return str(value)
                return ""
            return str(data) if data is not None else ""
        kind = getattr(segment, "type", "")
        kind = getattr(kind, "value", kind)
        if isinstance(kind, str) and str.lower(kind).rsplit(".", 1)[-1] in {"text", "plain"}:
            text = getattr(segment, "text", "")
            return str(text) if text is not None else ""
    except Exception:
        pass
    return UNKNOWN_SEGMENT


def _append_notices_safely(
    prefix: str,
    notices: tuple[str, ...],
    *,
    logger: Any,
) -> str:
    """安全追加系统说明；异常时至少保留已完成的基础元数据前缀。"""

    try:
        return append_current_message_notices(prefix, notices)
    except Exception as exc:
        _log_stage_failure(logger, "系统说明组装", exc)
        return prefix


def _combine_prefix_and_body_safely(
    prefix: str,
    body: str,
    *,
    logger: Any,
) -> str:
    """安全拼接唯一系统前缀和正文，不搜索正文中的冒号。"""

    try:
        if prefix:
            return f"{prefix} {body}" if body else prefix
        return body or ""
    except Exception as exc:
        # prefix/body 正常都已是 str；此边界只防未来模型或代理类型变化。优先保留正文，
        # 正文不可用时再保留前缀，不能让最终拼接异常升级为整条解析失败。
        _log_stage_failure(logger, "最终前缀正文拼接", exc)
        return body if isinstance(body, str) else (prefix if isinstance(prefix, str) else "")


def _call_event_text(event: Any, method_name: str) -> str:
    """安全读取事件同步文本方法；字段缺失或代理异常时返回空字符串。"""

    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    if not callable(method):
        return ""
    try:
        return _safe_clean_text(method())
    except Exception:
        return ""


def _read_event_bot(event: Any) -> Any:
    """安全读取事件绑定 bot。"""

    try:
        return getattr(event, "bot", None)
    except Exception:
        return None


def _safe_clean_text(value: Any) -> str:
    """在字段对象连字符串转换都异常时返回空文本。"""

    try:
        return clean_text(value)
    except Exception:
        return ""


def _safe_normalize_id(value: Any) -> str:
    """在动态 ID 对象转换异常时返回空 ID。"""

    try:
        return normalize_id(value)
    except Exception:
        return ""


def _log_stage_failure(logger: Any, stage: str, error: Exception) -> None:
    """尽力记录公共阶段降级；日志代理失败绝不改变解析结果。"""

    log_safely(
        logger,
        "warning",
        "[ChatPlus] 当前消息%s阶段异常，已保留可用槽位: %s",
        stage,
        error,
    )
