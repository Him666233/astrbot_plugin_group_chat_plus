"""群聊当前消息元数据前缀的兼容包装器。

实时 ``message_parsing_pipeline`` 已直接委托公共 ``current_message_orchestrator``，并在
正文组件之后查询/构建当前发送者元数据，避免抢占低 API 预算。本文件不再是实时第 2.1
步；它只保留旧直接调用接口，在调用方提供 ``body_text`` 时完成前缀与正文拼接。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.identity_parser import resolve_group_info, resolve_group_role
from ...common.parsers.message_prefix_parser import build_current_message_prefix
from ...common.parsers.platform_api import resolve_call_action
from ...common.parsers.sender_parser import resolve_sender_info
from ...common.parsers.timestamp_parser import resolve_message_timestamp
from ...common.utils.logging import log_always, log_detail


async def prepend_message_metadata(
    event: Any,
    *,
    config: MessageParsingConfig,
    self_id: str = "",
    body_text: str | None = None,
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> str:
    """从 AstrBot 事件提取发送者/时间/环境/角色信息，拼接到原始正文前面。

    兼容调用关系:
        旧直接调用方 -> prepend_message_metadata
                     -> build_message_metadata_prefix + 已解析或原始正文

    参数:
        event: AstrBot 群聊消息事件。
        config: 消息解析配置，控制当前消息元数据拼接内容。
        self_id: AI 当前账号 ID；不传从 event 读取。
        body_text: 可选的已解析正文；不传时退回提取原始纯文本。
        logger: 可选的日志记录器。

    返回:
        - 开关全开: "[时间] Name(ID)[角色] [环境: 群名(环境ID:xxx)]: 原始正文"
        - 开关全关: "原始正文"（无冒号）
    """

    prefix = await build_message_metadata_prefix(
        event=event,
        config=config,
        self_id=self_id,
        parse_context=parse_context,
        logger=logger,
    )

    # 正文：优先使用上游已经展开过的正文；没有传入时保持旧的纯文本提取行为。
    raw_body = body_text if body_text is not None else _extract_raw_body_text(event)
    raw_body = str(raw_body or "").strip()

    if prefix:
        result = f"{prefix} {raw_body}" if raw_body else prefix
    else:
        result = raw_body

    # 兼容入口的结果可能直接以正文开头，详细日志也只记录长度。
    log_detail(logger, "[ChatPlus] 元数据拼接完成，共 %d 字符", len(result))

    return result


async def build_message_metadata_prefix(
    event: Any,
    *,
    config: MessageParsingConfig,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> str:
    """构建当前消息元数据前缀，不读取或拼接正文。

    参数:
        event: AstrBot 群聊消息事件。
        config: 消息解析配置，控制当前消息元数据拼接内容。
        self_id: AI 当前账号 ID；不传从 event 读取。
        logger: 可选的日志记录器。

    返回:
        有元数据时返回以冒号结尾的前缀；全部元数据开关关闭时返回空字符串。
    """

    resolved_self_id = self_id or _call_event_text(event, "get_self_id")
    self_name = _call_event_text(event, "get_self_name")
    call_action = resolve_call_action(event=event)

    # 发送者
    sender_info = resolve_sender_info(event=event, self_id=resolved_self_id)

    # 时间戳关闭时不要主动读取 event/message_obj/raw_message。除了省去无用工作，也避免
    # 某些动态适配器代理在读取未使用的 raw 属性时抛错并阻断后续 Poke 防伪步骤。
    timestamp_value = (
        resolve_message_timestamp(event=event)
        if config.include_timestamp
        else 0
    )

    # 群环境（依赖 include_sender）
    include_env = config.include_environment and config.include_sender
    group_name = ""
    group_id = ""
    if include_env:
        info = await resolve_group_info(
            event=event,
            include_group_info=True,
            call_action=call_action,
            self_id=resolved_self_id,
            parse_context=parse_context,
        )
        group_name = info.group_name
        group_id = info.group_id

    # 群角色（依赖 include_sender）
    group_role = ""
    if config.include_group_role and config.include_sender:
        # 只有群角色开关开启才允许采用自动提取的群成员事实；sender_parser 已明确排除
        # AstrBot event.role，因为全局管理员权限不能作为当前群里的身份备用来源。
        group_role = sender_info.group_role
        if callable(call_action):
            group_role = group_role or await _resolve_group_role(
                event=event,
                call_action=call_action,
                parse_context=parse_context,
                logger=logger,
            )
        else:
            log_detail(
                logger,
                "[ChatPlus] 群角色解析跳过：无可用平台 API 入口",
            )

    # 构建前缀
    prefix = build_current_message_prefix(
        sender_name=sender_info.name,
        sender_id=sender_info.user_id,
        timestamp=timestamp_value,
        self_id=resolved_self_id,
        self_name=self_name,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
        include_sender=config.include_sender,
        include_timestamp=config.include_timestamp,
        include_environment=include_env,
    )
    log_detail(logger, "[ChatPlus] 元数据前缀构建完成，共 %d 字符", len(prefix))
    return prefix


def _extract_raw_body_text(event: Any) -> str:
    """从事件提取原始消息正文（纯文本，不展开组件）。"""

    try:
        get_message_str = getattr(event, "get_message_str", None)
    except Exception:
        get_message_str = None
    if callable(get_message_str):
        try:
            text = get_message_str()
            if text:
                return str(text).strip()
        except Exception as exc:
            # 正文摘要失败继续回退消息链；动态代理异常只在详细日志里留观测痕迹。
            log_detail(
                None,
                "[ChatPlus] 正文摘要读取失败，继续回退消息链: %s",
                exc,
            )

    try:
        message_obj = getattr(event, "message_obj", None)
        chain = (
            getattr(message_obj, "message", None)
            if message_obj is not None
            else None
        )
    except Exception:
        # 消息对象不可读时没有纯文本正文可回退，返回空字符串交给上层占位。
        chain = None
    if isinstance(chain, list):
        parts: list[str] = []
        for comp in chain:
            try:
                text = getattr(comp, "text", None)
            except Exception:
                # 单个组件字段不可读只跳过该组件，其余 Plain 文本继续保留。
                text = None
            if text is not None:
                parts.append(str(text))
        return "".join(parts).strip()

    return ""


async def _resolve_group_role(
    *,
    event: Any,
    call_action: Any,
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> str:
    """通过平台 API 查询发送者群角色。"""

    group_id = _call_event_text(event, "get_group_id")
    sender_id = _call_event_text(event, "get_sender_id")
    if not group_id or not sender_id:
        return ""

    try:
        role = await resolve_group_role(
            event=event,
            call_action=call_action,
            group_id=group_id,
            user_id=sender_id,
            parse_context=parse_context,
        )
        if role:
            log_detail(logger, "[ChatPlus] 群角色解析完成")
        return role
    except Exception as exc:
        # 群角色属于可选扩展元数据；异常降级为空并保持可见，避免影响整条消息解析。
        log_always(
            logger,
            "warning",
            "[ChatPlus] 群角色解析异常，已省略角色信息: %s",
            exc,
        )
        return ""


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件同步方法，返回字符串。"""
    if event is None:
        return ""
    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    if not callable(method):
        return ""
    try:
        return str(method() or "").strip()
    except Exception:
        return ""
