"""群聊回复阶段的扁平化只读输入模型与打包函数。

消息解析管线在 ``MessagePipelineResult`` 出口完成后，回复阶段不再直接面对 AstrBot
event：本模块一次性读取"AI 实际看到的完整最终文本"和最小会话上下文字段，打包成
不可变的 ``GroupChatReplyInput`` 向下传递。从回复路径开始，上下文构建、回复决策、
提示词生成等后续步骤都只消费这份扁平值对象，不再重复接触动态代理与平台差异，
也就无法绕过解析层已经完成的真实性与降级边界。

打包原则：
1. ``ai_visible_text`` 直接取解析管线的最终文本（系统前缀 + 系统说明 + 正文），
   本模块不做二次解释、改写或拼接；解析层保证的冒号边界与组件顺序原样保留。
2. 会话上下文字段（平台、群、发送者、机器人、消息标识）逐字段独立降级：某个
   getter 缺失或抛错只让该字段为空字符串，不会抹掉已经完成的解析产物。
3. 只有 ``ready_for_reply`` 的结果才允许打包；守卫停止、解析失败或空文本的消息
   不会被伪装成可回复输入。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..common.models.cache_message import HistoryReceipt
from ..common.models.message import MessagePipelineResult
from ..common.models.reception import ReceptionEvidence
from ..common.parsers.member_join_parser import TrustedMemberJoinEvent
from .history_handoff import CollectedMessage, HistoryStatus, read_history_identity
from .history_origin import get_group_history_origin
from .reception import verify_group_reception
from ..common.utils.ids import get_event_message_id
from ..common.utils.logging import log_always, log_detail


@dataclass(frozen=True, slots=True)
class GroupChatReplyInput:
    """群聊回复阶段的扁平化只读输入。

    字段语义：
    - ``ai_visible_text`` 是解析管线按原槽位顺序拼接系统前缀、系统说明和正文后的
      完整最终文本，也就是"这条消息实际呈现给 AI 的形式"；回复阶段不得再次解析
      或改写其中的冒号与组件标记。
    - 会话上下文字段都是一次性提取的扁平值；回复阶段不持有 event 引用，后续步骤
      需要平台能力时应通过 ``common/platform`` 的独立封装获取，避免把动态代理
      重新引入回复链。
    - ``message_id`` 是指令关联键，备用值可能含正文，禁止直接记录到日志。
    - ``history_receipt`` 只定位本次存储，与平台消息 ID、回复资格无关。
    """

    # AI 实际看到的完整最终文本（含元数据前缀与正文），来自 result.parsed_text。
    ai_visible_text: str

    # 平台标识；getter 缺失或抛错时降级为空字符串，不影响其余字段。
    platform_name: str

    # 当前群聊环境 ID；与 enabled_groups 白名单使用同一字符串形态。
    group_id: str

    # 当前消息发送者用户 ID；已在守卫阶段通过黑名单准入。
    sender_id: str

    # 接收本条消息的机器人账号 ID，用于多账号场景的日志与隔离。
    self_id: str

    # 与入口/指令过滤共用的关联键。
    message_id: str

    # 用于后续按需查找该会话，缺失时不退回裸群号，也不插入正文。
    unified_msg_origin: str = ""

    # 缺少回执时不伪造地址，也不能据此推断一定没有提交。
    history_status: HistoryStatus = "not_collected"
    history_receipt: HistoryReceipt | None = None
    # 只证明本次接收，不代表原始消息已写入。重复投递时不得用它替换旧记录的正文凭据。
    reception: ReceptionEvidence | None = field(default=None, kw_only=True, repr=False)

    @property
    def has_text(self) -> bool:
        """判断扁平输入是否仍包含非空白的 AI 可见文本。"""

        return bool(self.ai_visible_text.strip())


def build_group_chat_reply_input(
    event: Any,
    *,
    result: MessagePipelineResult,
    sender_id: str = "",
    self_id: str = "",
    collection: CollectedMessage | None = None,
    fact: TrustedMemberJoinEvent | None = None,
    logger: Any = None,
) -> GroupChatReplyInput | None:
    """把解析管线结果与会话上下文打包成扁平化回复输入。

    参数:
        event: 已通过守卫并完成解析的群聊事件。只核对本地字段和指令关联键，
            不向平台发请求，不查询历史正文。
        result: 回复管线前两步产出的结构化结果；本函数信任其 ``parsed_text``。
        sender_id: 管线入口已提取的发送者 ID。
        self_id: 本次接收所用机器人账号。
        collection: 携带回执时再核对一次来源，防止观测回调期间发生变化。
        fact: 已确认来自本事件的可选入群事实。
        logger: 可选的日志记录器；仅在拒绝打包时输出观测说明。

    返回:
        ``GroupChatReplyInput``：扁平化只读输入。当 ``result`` 未满足
        ``ready_for_reply``（守卫停止、解析失败或最终文本为空白）时返回 ``None``，
        保证未到达解析出口的消息不会被包装成可回复输入继续下传。
    """

    # ready_for_reply 同时校验准入、停止原因、解析完成和有效文本，是"可以交给回复
    # 阶段"的唯一判据。调用方通常已先检查过；这里再次防御，让本函数独立调用时也
    # 保持同一契约，测试可以直接锁定该边界。
    if not result.ready_for_reply:
        log_detail(
            logger,
            "[ChatPlus] 解析结果未满足回复条件，拒绝打包扁平回复输入",
        )
        return None

    # 会话上下文字段逐个安全提取：某个 getter 缺失、不可调用或在动态代理上抛错时，
    # 仅该字段降级为空字符串。不能因为群 ID 或平台名不可读就丢弃已经完成的消息解析。
    platform_name = _call(event, "get_platform_name")
    group_id = _call(event, "get_group_id")
    message_id = get_event_message_id(event)
    if collection is None:
        origin = get_group_history_origin(event, logger)
    else:
        # 平台代理即使在 set_extra 时也可能改写会话。此时不能把旧正文交给新来源。
        identity = read_history_identity(event, fact, logger)
        if (identity is None or identity != collection.identity or identity.sender_id != sender_id
                or identity.bot_id != self_id or (group_id and group_id != identity.source.group_id)
                or result.parsed_message != collection.parsed):
            log_always(logger, "warning", "[ChatPlus] 打包时消息来源或解析结果已变化，停止交接")
            return None
        try:
            verify_group_reception(collection)
        except Exception as exc:
            log_always(logger, "error", "[ChatPlus] 接收或仓储依据复核失败，停止派发，保留历史: %s", exc)
            return None
        log_detail(
            logger, "[ChatPlus] 同事件交接复核完成，接收依据=%s，仓储依据=%s",
            collection.reception is not None,
            collection.receipt is not None and collection.receipt.evidence is not None,
        )
        origin = identity.source.umo
    return GroupChatReplyInput(
        ai_visible_text=result.parsed_text,
        platform_name=platform_name,
        group_id=group_id,
        sender_id=sender_id,
        self_id=self_id,
        message_id=message_id,
        unified_msg_origin=origin,
        history_status=collection.status if collection else "not_collected",
        history_receipt=collection.receipt if collection else None,
        reception=collection.reception if collection else None,
    )


def _call(event: Any, method_name: str) -> str:
    """安全调用事件上的同步取值方法并返回字符串。

    与 pipeline_entry 保持同一模式：方法属性读取、可调用判断和真正调用分别位于
    独立异常边界内，任意一步失败都按"平台没有提供该字段"返回空字符串，让打包
    继续保留其余已确认的字段。
    """

    try:
        method = getattr(event, method_name, None)
    except Exception:
        # 动态代理可能在读取 getter 属性阶段就抛错；按字段缺失降级，不中断打包。
        return ""
    if not callable(method):
        # 方法不存在时返回空字符串；缺字段只降低上下文完整度，不应让回复输入构建失败。
        return ""
    try:
        return str(method() or "")
    except Exception:
        # getter 执行失败同样按缺失处理，保持与入口层一致的失败语义。
        return ""
