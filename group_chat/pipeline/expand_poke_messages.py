"""群聊当前主消息 Poke 与防伪说明的兼容适配器。

本文件只负责把群聊 event/config/logger 适配成公共 Poke 链级展开器所需参数。真实性
判定、双方身份解析、AI ``(你)`` 标记、成员缓存和失败回退都位于 ``common.parsers``，
未来私聊或其他入口可以直接复用，不需要复制本文件的群聊适配逻辑。实时群聊入口现已
直接调用公共完整编排器；本模块保留给旧直接调用方和专项测试。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.current_poke_chain_expander import (
    CurrentPokeExpansionResult,
    build_fallback_current_poke_expansion,
    expand_current_poke_chain,
)  # noqa: E501
from ...common.parsers.event_message_reader import extract_event_message_content
from ...common.parsers.platform_api import resolve_call_action
from ...common.utils.logging import log_always, log_detail


async def expand_current_poke_messages(
    chain: list[Any],
    *,
    event: Any,
    config: MessageParsingConfig,
    source_content: Any = None,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> CurrentPokeExpansionResult:
    """原位展开当前主消息顶层 Poke，并返回冒号左侧的系统说明。

    参数:
        chain: Reply、At 步骤已经处理过的同一条工作链。
        event: 当前 AstrBot 群聊事件，用于读取受信 raw notice、参与者和平台 API。
        config: 消息解析配置；Poke 本身始终被动解析，只有双方群身份受独立开关控制。
        source_content: 原始顶层消息链，只用于防伪文字扫描；缺失时从 event 安全读取。
        self_id: AI 当前账号 ID。
        parse_context: 与元数据、Reply、At 共享的成员缓存和 API 调用额度。
        logger: 可选日志记录器。

    返回:
        同一条工作链、真实/防伪说明和解析计数。任何局部解析失败都由公共层降级，
        不会因为一个 Poke 槽位让整条群聊消息解析中断。
    """

    original_source = (
        source_content
        if source_content is not None
        else extract_event_message_content(event)
    )
    resolved_self_id = self_id or _call_event_text(event, "get_self_id")
    try:
        result = await expand_current_poke_chain(
            chain,
            source_content=original_source,
            event=event,
            self_id=resolved_self_id,
            self_name=_call_event_text(event, "get_self_name"),
            call_action=resolve_call_action(event=event),
            parse_context=parse_context,
            environment_id=_call_event_text(event, "get_group_id"),
            include_participant_role=config.include_poke_group_role,
        )
    except Exception as exc:
        # 公共层已有逐槽兜底；这里再守住入口边界。未预期异常时仍把可识别 Poke
        # 槽位降级成正文标记和固定防伪说明，避免原组件被最终 renderer 静默丢掉。
        log_always(
            logger,
            "warning",
            "[ChatPlus] 当前主消息 Poke 解析异常，已尝试逐槽保留可识别槽位: %s",
            exc,
        )
        try:
            return build_fallback_current_poke_expansion(chain)
        except Exception:
            # 兜底构造自身失败时至少保留原工作链；最终渲染仍有稳定占位边界。
            log_always(
                logger,
                "error",
                "[ChatPlus] Poke 兜底构造失败，保留原工作链",
            )
            return CurrentPokeExpansionResult(chain=chain)

    # parsed_count 只表示结构化 Poke 槽位；纯文字保留标记不会抬高它或 spoofed_count，
    # 因此日志必须用独立布尔字段 text_spoof 表达文字防伪命中，避免计数口径歧义。
    has_poke_observation = bool(
        result.parsed_count or result.text_spoof_detected
    )
    if has_poke_observation:
        log_detail(
            logger,
            "[ChatPlus] 当前主消息 Poke 解析完成: "
            "count=%s genuine=%s spoofed=%s text_spoof=%s",
            result.parsed_count,
            result.genuine_count,
            result.spoofed_count,
            result.text_spoof_detected,
        )
    return result


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用当前事件的同步文本方法。"""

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
