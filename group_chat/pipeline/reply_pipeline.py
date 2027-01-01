"""群聊回复处理管线入口。

在 event 通过前置过滤层（空消息、指令过滤、send_oper）之后，由
GroupChatReceiver.handle_message -> launch_reply_pipeline 调用本管线。

本模块的定位是"顺序编排器"：它不应该把每一步的细节都写在一个大函数里，
而是按阶段调用独立模块。这样后续增加窗口策略、提示词构建、模型调用、
回复发送等步骤时，每一步都能独立测试，也能在拦截时留下明确的 event.extra 原因。

当前步骤：
    第一步：消息守卫（用户黑名单检查）
    第二步：消息解析 — 进入消息解析子管线
    历史已由接收器独立收集，回复管线只复用本事件的解析，不重复写入。
    第三步：回复派发 — 打包扁平化回复输入，进入群聊专用回复路径
    已接管且允许回复的事件进入串行队列。模型决定与交付结果由独立出口记录。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import GroupChatConfig
from ...common.models.message import MessagePipelineResult, ParsedMessageResult
from ...common.parsers.member_join_parser import TrustedMemberJoinEvent
from ...common.utils.logging import log_detail, log_safely
from ..history_handoff import CollectedMessage
from ..reply_input import build_group_chat_reply_input
from ..reply_service import run_group_chat_reply
from .message_guard import check_group_message_allowed
from .message_parsing_pipeline import run_message_parsing_pipeline


# stop_reason 是返回给后续消费者的稳定机器可读值；中文说明继续留在日志和注释中。
_STOP_REASON_SENDER_BLACKLISTED = "sender_blacklisted"
_STOP_REASON_MESSAGE_PARSING_FAILED = "message_parsing_failed"


async def run_reply_pipeline(
    event: Any,
    *,
    config: GroupChatConfig,
    sender_id: str = "",
    self_id: str = "",
    trusted_member_join_event: TrustedMemberJoinEvent | None = None,
    prepared: ParsedMessageResult | None = None,
    collection: CollectedMessage | None = None,
    responder: Any = None,
    logger: Any = None,
) -> MessagePipelineResult:
    """群聊回复处理管线入口。

    按顺序执行各处理步骤。任意一步需要拦截时返回结构化停止结果，并尽量写入一个
    `_chat_plus_*` extra 标记说明原因。正常完成解析时返回统一的消息管线结果，供未来
    上下文、决策和回复阶段直接消费，不要求下游重新读取 event.extra。

    参数:
        event: AstrBot 群聊消息事件。
        config: 群聊运行时配置。
        sender_id: 当前消息发送者的用户 ID（已在 pipeline_entry 层提取）。
        self_id: AI 当前账号 ID（已在 pipeline_entry 层提取）。
        trusted_member_join_event: 入口同步识别出的可选成员加入事实；不包含 API 富化结果。
        prepared: 已收集事件的解析状态。仅复用本次消息，不检索、拼接其他历史。
        collection: 与该次解析绑定的来源与写入结果。独立调用默认不携带。
        logger: 可选的日志记录器。

    返回:
        ``MessagePipelineResult``。命中黑名单时 ``accepted=False`` 并携带稳定停止原因；
        解析完成且存在有效文本时 ``ready_for_reply=True``。ready 结果会在返回前先进入
        群聊回复路径（只有接管并通过核验时才进入队列），但本结果仍不表示已经调用 LLM
        或发送回复，只表示解析出口已经为下一阶段准备好输入。
    """

    # ---- 第一步：消息守卫 ----
    # 守卫阶段只做"能不能继续"的判断，不解析正文、不调用 LLM。
    allowed = check_group_message_allowed(
        config=config,
        sender_id=sender_id,
        logger=logger,
    )
    if not allowed:
        _set_extra(event, "_chat_plus_skipped_by_blacklist", True)
        # 旧 accepted 标记在成功路径仍保持 True；停止路径显式写 False，便于只看 extra
        # 的旧调试工具区分“尚未运行”与“已经由守卫拒绝”。写入失败不会影响下方返回值。
        _set_extra(event, "_chat_plus_reply_accepted", False)
        _set_extra(event, "_chat_plus_message_parsing_completed", False)
        _set_extra(event, "_chat_plus_reply_ready", False)
        return MessagePipelineResult(
            accepted=False,
            parsed_message=None,
            stop_reason=_STOP_REASON_SENDER_BLACKLISTED,
        )

    # ---- 第二步：消息解析 ----
    # 进入完整消息解析子管线。它会结构化拼接外层元数据和系统说明，并按原槽位依次
    # 处理 Reply、At、Poke、成员加入 notice、Forward 及剩余图片/文件/语音/视频等
    # 通用组件。合并转发不是预留项；其内部嵌套组件由公共 Forward 解析核心负责。
    if collection is not None:
        # 回复正文和回执必须取自同一个快照，独立解析调用仍兼容原 prepared 参数。
        prepared = collection.parsed
    try:
        if prepared is None:
            log_detail(logger, "[ChatPlus] 无可复用结果，独立解析本次事件")
            parsed_text = await run_message_parsing_pipeline(
                event=event, config=config, self_id=self_id,
                trusted_member_join_event=trusted_member_join_event, logger=logger,
            )
        elif prepared.parsing_completed:
            log_detail(logger, "[ChatPlus] 已核实本次解析结果，直接复用正文")
            parsed_text = prepared.text
        else:
            # 收集入口已执行过真实解析，不能再消耗一次 API 预算。
            raise ValueError("本条消息在收集阶段未能完成解析")
    except Exception as exc:
        # 各组件解析器自身已有逐槽降级边界；这里是最后一道整条解析子管线保护。
        # 消息已经通过守卫，所以 accepted 仍为 True，但不能把未到达出口的状态误报为
        # parsing_completed/ready。异常不向后续 LLM 或发送阶段扩散，而以明确原因返回。
        result = _build_failed_parsing_result()
        _set_extra(event, "_chat_plus_reply_accepted", result.accepted)
        _set_extra(event, "_chat_plus_message_parsing_completed", False)
        _set_extra(event, "_chat_plus_reply_ready", False)
        if prepared is None:
            _log_pipeline_failed(logger, error=exc)
        else:
            # 已在采集端记录原始失败位置，无需对同一故障再次打印合成异常。
            log_detail(logger, "[ChatPlus] 采集阶段解析未完成，停止派发且不重复解析")
        return result
    result = _build_completed_result(parsed_text)

    # `_chat_plus_parsed_message` 继续保存纯字符串，保证旧的调试代码和后续临时代码无需
    # 立刻迁移到 dataclass。结构化真实返回值只通过函数返回，不塞入平台 extra。
    _set_extra(event, "_chat_plus_parsed_message", result.parsed_text)
    _set_extra(event, "_chat_plus_reply_accepted", result.accepted)
    _set_extra(
        event,
        "_chat_plus_message_parsing_completed",
        result.parsed_message.parsing_completed if result.parsed_message else False,
    )
    _set_extra(event, "_chat_plus_reply_ready", result.ready_for_reply)

    # 第三步只负责派发，是否收集由独立的历史入口决定。
    if result.ready_for_reply:
        reply_input = build_group_chat_reply_input(
            event,
            result=result,
            sender_id=sender_id,
            self_id=self_id,
            collection=collection,
            fact=trusted_member_join_event,
            logger=logger,
        )
        if reply_input is None:
            # build 内部对 ready 的防御性复核；正常情况下到这里必然可打包。若因
            # 未来新增校验而拒绝，只写观测标记，不伪造"已进入回复路径"的状态。
            _set_extra(event, "_chat_plus_reply_input_rejected", True)
            log_detail(logger, "[ChatPlus] 扁平化回复输入打包被拒绝，未进入回复路径")
        else:
            _set_extra(event, "_chat_plus_reply_dispatched", True)
            try:
                # 回复路径从这里开始只消费扁平化 GroupChatReplyInput，不再接触 event。
                await run_group_chat_reply(
                    reply_input,
                    config=config,
                    logger=logger,
                    **({"responder": responder} if responder is not None else {}),
                )
            except Exception as exc:
                # 回复路径是解析出口之后的业务边界；它内部的未预期异常不能反过来
                # 丢弃已经完成的解析结果。与解析子管线同样原则：记录并保留返回值。
                _set_extra(event, "_chat_plus_reply_stage_failed", True)
                _log_reply_stage_failed(logger, error=exc)

    _log_pipeline_completed(logger, ready_for_reply=result.ready_for_reply)
    return result


def _build_completed_result(parsed_text: str) -> MessagePipelineResult:
    """把旧字符串解析出口包装为公共、不可变的完成结果。"""

    parsed_message = ParsedMessageResult(
        text=parsed_text,
        parsing_completed=True,
    )
    return MessagePipelineResult(
        accepted=True,
        parsed_message=parsed_message,
        stop_reason=None,
    )


def _build_failed_parsing_result() -> MessagePipelineResult:
    """构造“已准入但解析未完成”的公共失败结果。"""

    return MessagePipelineResult(
        accepted=True,
        parsed_message=ParsedMessageResult(
            text="",
            parsing_completed=False,
        ),
        stop_reason=_STOP_REASON_MESSAGE_PARSING_FAILED,
    )


def _log_pipeline_completed(logger: Any, *, ready_for_reply: bool) -> None:
    """尽力记录解析完成状态，日志代理异常时不影响真实返回结果。"""

    # 正常完成属于流程观测，只在详细日志开启时输出，避免每条消息都刷一条。
    log_detail(
        logger,
        "[ChatPlus] 回复管线已完成消息解析（ready_for_reply=%s）",
        ready_for_reply,
    )


def _log_reply_stage_failed(logger: Any, *, error: Exception) -> None:
    """尽力记录回复路径异常，日志失败不改变已经保留的结构化解析结果。"""

    # 公共日志入口只保留异常类别和位置，避免输出原始异常链。
    log_safely(
        logger,
        "exception",
        "[ChatPlus] 群聊回复路径内部异常，已保留解析结果并跳过本次回复: %s",
        error,
    )


def _log_pipeline_failed(logger: Any, *, error: Exception) -> None:
    """尽力记录解析子管线异常，日志代理异常时保留结构化失败结果。"""

    # 传入异常对象供公共日志工具安全提取位置，不在此拼接异常文本。
    log_safely(
        logger,
        "exception",
        "[ChatPlus] 消息解析子管线异常，已返回未完成结果: %s",
        error,
    )


def _set_extra(event: Any, key: str, value: Any) -> None:
    """安全写入管线阶段标记。"""

    try:
        set_extra = getattr(event, "set_extra", None)
    except Exception:
        # extra 只用于阶段观测；动态代理属性异常不能让已经完成的解析结果丢失。
        return
    if callable(set_extra):
        try:
            set_extra(key, value)
        except Exception:
            # 不支持 extra 或调试存储失败时静默跳过，主流程仍以解析结果为准。
            return
