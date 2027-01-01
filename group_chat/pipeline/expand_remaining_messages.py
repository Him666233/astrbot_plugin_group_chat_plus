"""群聊剩余通用组件解析的兼容薄适配器。

旧分阶段调用方会在 Reply、At、Poke、Forward 已原位替换后调用这里。本文件不重新实现
组件解析，只把同一工作链交给公共 ``parse_message_chain_in_place``。实时群聊入口现在
直接使用公共完整编排器；本模块仅保留兼容接口和专项测试表面。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.message_parser import parse_message_chain_in_place
from ...common.parsers.platform_api import resolve_call_action


async def expand_remaining_current_messages(
    chain: list[Any],
    *,
    event: Any,
    config: MessageParsingConfig,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
) -> list[Any]:
    """使用公共通用正文解析器原位展开 Forward 后仍未文本化的顶层组件。

    ``chain`` 是从原事件构建的工作链副本。本函数只修改这份列表的槽位，不会修改
    ``event.message_obj.message``、``raw_message`` 或事件的纯文本摘要。
    """

    resolved_self_id = self_id or _call_event_text(event, "get_self_id")
    forward_config = config.forward_message
    return await parse_message_chain_in_place(
        chain,
        event=event,
        bot=_read_event_bot(event),
        self_id=resolved_self_id,
        self_name=_call_event_text(event, "get_self_name"),
        call_action=resolve_call_action(event=event),
        parse_context=parse_context,
        max_depth=forward_config.max_nesting_depth,
        current_at_environment_id=_call_event_text(event, "get_group_id"),
        include_current_at_role=config.include_at_group_role,
        force_current_reply_metadata=True,
        include_current_reply_role=config.include_reply_group_role,
        include_current_reply_environment_name=config.include_reply_group_name,
        include_current_reply_environment_id=config.include_reply_group_id,
        forward_message_config=forward_config,
    )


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


def _read_event_bot(event: Any) -> Any:
    """安全读取事件绑定的 bot；公共运行时仍会在缺失时自行降级。"""

    try:
        return getattr(event, "bot", None)
    except Exception:
        return None
