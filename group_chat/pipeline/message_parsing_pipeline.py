"""群聊消息到公共当前消息编排器的薄适配入口。

固定解析阶段已经统一位于 ``common.parsers.current_message_orchestrator``。本模块只读取
群聊 event 的 source/raw 快照，把标准化配置和可信成员加入事实传入公共入口，并保留
群聊专属 event.extra 观测。它不再复制 Reply/At/Poke/Forward 或元数据的阶段顺序。
"""

from __future__ import annotations

from typing import Any

from ...common.models.current_message import CurrentMessageParsingResult
from ...common.models.config import GroupChatConfig
from ...common.parsers.current_message_orchestrator import (
    build_current_message_parsing_options,
    parse_current_message,
)
from ...common.parsers.event_message_reader import (
    extract_event_message_content,
    extract_event_raw_message_content,
)
from ...common.parsers.member_join_parser import TrustedMemberJoinEvent


async def run_message_parsing_pipeline(
    event: Any,
    *,
    config: GroupChatConfig,
    self_id: str = "",
    trusted_member_join_event: TrustedMemberJoinEvent | None = None,
    logger: Any = None,
) -> str:
    """把群聊 event/config 薄适配到唯一公共当前消息编排器。

    本函数继续返回字符串以兼容 reply_pipeline；Reply、At、Poke、成员加入、Forward、
    通用组件、当前发送者元数据、系统说明和最终渲染的真实顺序全部由 common 公共层
    负责。此适配器仅用于群聊，私聊的标签和拼装顺序另行设计。
    """

    result = await parse_group_event(
        event, config=config, self_id=self_id,
        trusted_member_join_event=trusted_member_join_event, logger=logger,
    )
    return result.text


async def parse_group_event(
    event: Any,
    *,
    config: GroupChatConfig,
    self_id: str = "",
    trusted_member_join_event: TrustedMemberJoinEvent | None = None,
    logger: Any = None,
) -> CurrentMessageParsingResult:
    """供收集和回复共用，保留正文及可信通知，供历史排除只有元数据的空消息。"""

    # source_content 和 raw_event_content 都只读取一次。前者是当前顶层消息的唯一工作链
    # 来源；后者仅供 Forward 按顶层序号补足包装组件丢失的节点，不能混入外层正文。
    source_content = extract_event_message_content(event)
    raw_event_content = extract_event_raw_message_content(event)
    options = build_current_message_parsing_options(config.message_parsing)
    result = await parse_current_message(
        source_content,
        event=event,
        self_id=self_id,
        parse_context={},
        trusted_member_join_event=trusted_member_join_event,
        raw_event_content=raw_event_content,
        options=options,
        logger=logger,
    )

    # 成员加入 notice 的结构化 extra 仍属于群聊入口观测职责；公共编排器只返回字段，
    # 不依赖 AstrBot set_extra。
    if result.member_join_notice:
        _set_extra(event, "_chat_plus_member_join_notice", result.member_join_notice)
    return result


def _set_extra(event: Any, key: str, value: Any) -> None:
    """安全写入解析阶段观测字段；事件不支持 extra 时静默跳过。"""

    try:
        set_extra = getattr(event, "set_extra", None)
    except Exception:
        set_extra = None
    if callable(set_extra):
        try:
            set_extra(key, value)
        except Exception:
            # extra 只用于调试，写入失败不能影响已经生成的解析结果。
            pass
