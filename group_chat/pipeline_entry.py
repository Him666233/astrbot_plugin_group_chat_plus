"""群聊消息管线入口。

群聊消息在前置过滤层 group_chat.entry.GroupChatReceiver.handle_message 通过所有基础检查
之后，从这里进入总处理管线。这里是"外部事件入口"和"内部回复管线"的分界点：
entry 负责确认这条消息能不能进入 Chat Plus，pipeline_entry 负责补齐管线第一层需要的
公共参数，再交给 reply_pipeline 按步骤执行。

后续如果管线需要更多从 event 提取的一次性公共信息，例如 platform_name、group_id、
self_id、call_action 等，优先在这里集中提取并传给下游，避免每个阶段重复碰 AstrBot event。
"""

from __future__ import annotations

from typing import Any

from ..common.models.config import GroupChatConfig
from ..common.models.message import MessagePipelineResult, ParsedMessageResult
from ..common.parsers.member_join_parser import (
    TrustedMemberJoinEvent,
    extract_trusted_member_join_event,
    is_verified_member_join_fact,
)
from ..common.utils.logging import log_always
from .history_handoff import CollectedMessage, read_history_identity, resolve_event_ids
from .pipeline.reply_pipeline import run_reply_pipeline


async def launch_reply_pipeline(
    event: Any,
    *,
    config: GroupChatConfig,
    trusted_member_join_event: TrustedMemberJoinEvent | None = None,
    prepared: ParsedMessageResult | None = None,
    collection: CollectedMessage | None = None,
    responder: Any = None,
    logger: Any = None,
) -> MessagePipelineResult:
    """群聊消息进入总处理管线。

    调用关系:
        GroupChatReceiver.handle_message -> launch_reply_pipeline -> run_reply_pipeline

    本函数当前提取 sender_id 和 self_id，是因为第一阶段 message_guard 只需要发送者 ID，
    第二阶段 message_parsing 需要 self_id 来识别 @AI 等场景。
    未来接入"上下文构建、回复生成"时，这里可以继续作为参数汇聚点。

    参数:
        event: 已通过前置过滤层的 AstrBot 群聊消息事件。
        config: 群聊运行时配置。
        trusted_member_join_event: 入口在空消息守卫前确认的可选成员加入事实。
        prepared: 本事件在收集入口已完成的解析；为空时由回复管线独立解析。
        collection: 接收器交付的同事件快照，来源变化时正文和回执一起作废。
        logger: 可选的日志记录器。

    返回:
        ``run_reply_pipeline`` 原样返回的结构化管线结果。本入口只负责提取和校验参数，
        不复制、不改写解析产物，确保以后群聊调用方看到的是同一个结果对象。
    """

    # 即使未来其他入口直接调用本函数，也不能只凭 dataclass 类型信任成员加入事实。
    # 必须同时命中公共解析器的私有验证标记，并且绑定当前同一个 event 对象。
    resolved_member_join_event = (
        extract_trusted_member_join_event(event)
        if is_verified_member_join_fact(trusted_member_join_event, event=event)
        else None
    )

    if collection is not None:
        identity = read_history_identity(event, resolved_member_join_event, logger)
        if identity != collection.identity:
            log_always(logger, "warning", "[ChatPlus] 事件来源已变化，放弃旧解析和回执，重新解析当前事件")
            collection = None
            prepared = None
    if collection is None:
        sender_id, self_id = resolve_event_ids(event, resolved_member_join_event)
    else:
        sender_id, self_id = collection.identity.sender_id, collection.identity.bot_id
    return await run_reply_pipeline(
        event,
        config=config,
        sender_id=sender_id,
        self_id=self_id,
        trusted_member_join_event=resolved_member_join_event,
        prepared=prepared,
        collection=collection,
        responder=responder,
        logger=logger,
    )
