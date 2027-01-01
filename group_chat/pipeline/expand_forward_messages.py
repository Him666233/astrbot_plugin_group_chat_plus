"""群聊当前消息顶层 Forward 的兼容薄适配器。

转发节点解析、raw/source 序号配对、逐槽异常隔离全部位于 ``common.parsers``。本文件
只负责从群聊 event/config 读取公共展开器所需上下文，确保未来私聊入口可以复用同一套
Forward 行为，而无需依赖群聊管线。实时群聊入口已直接调用公共完整编排器；本文件只
保留旧直接调用接口和专项测试表面。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.current_forward_chain_expander import (
    CurrentForwardExpansionResult,
    build_fallback_current_forward_expansion,
    expand_current_forward_chain,
)
from ...common.parsers.event_message_reader import extract_event_raw_message_content
from ...common.parsers.platform_api import resolve_call_action
from ...common.utils.logging import log_always, log_detail


async def expand_current_forward_messages(
    chain: list[Any],
    *,
    event: Any,
    config: MessageParsingConfig,
    source_content: Any = None,
    raw_event_content: Any = None,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> CurrentForwardExpansionResult:
    """原位展开群聊工作链中的全部顶层 Forward 槽位。"""

    raw_source = (
        raw_event_content
        if raw_event_content is not None
        else extract_event_raw_message_content(event)
    )
    forward_config = config.forward_message
    try:
        result = await expand_current_forward_chain(
            chain,
            source_content=source_content,
            raw_event_content=raw_source,
            event=event,
            self_id=self_id or _call_event_text(event, "get_self_id"),
            self_name=_call_event_text(event, "get_self_name"),
            call_action=resolve_call_action(event=event),
            parse_context=parse_context,
            max_depth=forward_config.max_nesting_depth,
            forward_config=forward_config,
        )
    except Exception as exc:
        # 公共展开器已经逐槽降级；此处只防御未来入口适配异常。兜底只保证“仍可识别”
        # 的 Forward 被替换成稳定占位，无法确认类型的槽位原样保留并交给最终渲染兜底。
        log_always(
            logger,
            "warning",
            "[ChatPlus] 当前主消息 Forward 入口异常，已逐槽保留可识别占位: %s",
            exc,
        )
        try:
            return build_fallback_current_forward_expansion(chain)
        except Exception:
            # 兜底构造自身失败时至少保留原工作链；最终渲染仍有稳定占位边界。
            log_always(
                logger,
                "error",
                "[ChatPlus] Forward 兜底构造失败，保留原工作链",
            )
            return CurrentForwardExpansionResult(chain=chain)

    if result.parsed_count:
        log_detail(
            logger,
            "[ChatPlus] 当前主消息 Forward 原位解析完成: count=%s failed=%s",
            result.parsed_count,
            result.failed_count,
        )
    return result


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件同步文本方法；缺失或异常时返回空字符串。"""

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
