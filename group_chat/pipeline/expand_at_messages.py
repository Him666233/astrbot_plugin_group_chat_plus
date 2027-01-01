"""群聊当前主消息 @ 原位展开的兼容适配器。

实时群聊入口统一调用公共 ``current_message_orchestrator``；本文件只为旧分阶段调用方和
专项测试保留。旧调用顺序中它位于 Reply 之后，因此只看当前消息顶层仍存在的 At 槽位，
不会再次进入引用内部，也不会递归进入转发节点。

处理结果仍是一条工作链：每个 At 只替换自己的 ``chain[index]``，其他文字、媒体、
引用、转发等槽位保持原位置和原对象引用，交给后续步骤继续处理。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.current_at_chain_expander import (
    CurrentAtExpansionResult,
    expand_current_at_chain,
)
from ...common.parsers.platform_api import resolve_call_action
from ...common.utils.logging import log_detail


async def expand_current_at_messages(
    chain: list[Any],
    *,
    event: Any,
    config: MessageParsingConfig,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> CurrentAtExpansionResult:
    """原位展开当前主消息工作链中的全部 At 槽位。

    参数:
        chain: Reply 步骤处理后的工作链；本函数直接替换其中的当前主消息 At 槽位。
        event: 当前 AstrBot 群聊事件，用于取得群 ID、AI 名称和平台 API 入口。
        config: 消息解析配置；``include_at_group_role`` 只控制身份第三段。
        self_id: AI 当前账号 ID，用于生成 ``名称(你)``。
        parse_context: 本条消息共享缓存与 API 调用限制上下文。
        logger: 可选日志记录器。

    返回:
        包含同一条工作链，以及 @指向/@全体系统说明的结构化结果。
    """

    self_name = _call_event_text(event, "get_self_name")
    result = await expand_current_at_chain(
        chain,
        self_id=self_id,
        self_name=self_name,
        call_action=resolve_call_action(event=event),
        parse_context=parse_context,
        environment_id=_call_event_text(event, "get_group_id"),
        include_target_role=config.include_at_group_role,
    )
    if result.parsed_count:
        log_detail(
            logger,
            "[ChatPlus] 当前主消息 @ 原位解析完成: count=%s",
            result.parsed_count,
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
