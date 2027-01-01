"""群聊同一事件的只读交接。身份、解析结果和本次写入结论共同传递，不持有平台对象。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from ..common.models.cache_message import HistoryReceipt, HistoryStatus
from ..common.models.message import ParsedMessageResult
from ..common.models.reception import ReceptionEvidence
from ..common.parsers.member_join_parser import (
    TrustedMemberJoinEvent, extract_trusted_member_join_event, is_verified_member_join_fact,
)
from ..common.utils.ids import get_platform_message_id
from ..common.utils.logging import log_always
from .history_origin import GroupHistorySource, resolve_history_source


@dataclass(frozen=True, slots=True)
class HistoryIdentity:
    """本次解析和入库共用的来源。原生 ID 可空，不用正文或指令关联键猜测投递。"""

    source: GroupHistorySource
    sender_id: str
    bot_id: str
    platform_message_id: str
    # 不保存 fact 本身，避免它的 _source_event 强引用阻止事件回收。
    notice: tuple[str, str, int] | None = None


@dataclass(frozen=True, slots=True)
class CollectedMessage:
    """有回执时以仓储事实为准。无回执时只记录有证据支持的结论。"""

    identity: HistoryIdentity
    parsed: ParsedMessageResult
    receipt: HistoryReceipt | None = None
    missing_status: Literal["not_collected", "failed", "unknown"] = "not_collected"
    # 解析后即建立。落库结果不明时仍可核对本次解析，不能据此补一个历史地址。
    reception: ReceptionEvidence | None = field(default=None, kw_only=True, repr=False)

    # 仅保留同事件的两个不可变引用。完整调换同一账号的两份有效回执也能被发现，
    # 无需保留额外正文、重查历史或把关联信息写入平台 extra。
    _confirmed: tuple[ReceptionEvidence | None, HistoryReceipt] | None = field(
        default=None, kw_only=True, repr=False, compare=False,
    )

    def with_receipt(self, receipt: HistoryReceipt) -> "CollectedMessage":
        """首次拿到提交结果后绑定本次接收。重投时关联原位置，不建立原记录的正文凭据。"""

        if self.receipt is not None or self._confirmed is not None or self.missing_status != "not_collected":
            raise ValueError("已有写入结论，不能再次绑定历史回执")
        return replace(self, receipt=receipt, _confirmed=(self.reception, receipt))

    def verify_binding(self) -> None:
        """只验证同一事件内的交接，旧接口直接构造的对象没有这项保证。"""

        if self.receipt is not None and self.missing_status != "not_collected":
            raise ValueError("未确认写入的消息不能携带历史地址")
        if self._confirmed is not None:
            original, confirmed = self._confirmed
            if self.reception is not original or self.receipt is not confirmed:
                raise ValueError("同次采集与确认回执不匹配")
        elif self.receipt is not None and self.reception is not None:
            # 老调用方可以直接构造无接收依据的只读输入。新采集结果必须经过首次绑定。
            raise ValueError("没有本次采集的确认，不能补挂历史地址")

    @property
    def status(self) -> HistoryStatus:
        """重复记录也可能在末位，不能根据 block_complete 判断新写入。"""

        if self.receipt is None:
            return self.missing_status
        return "duplicate" if self.receipt.duplicate else "written"


def read_history_identity(
    event: Any, fact: TrustedMemberJoinEvent | None, logger: Any,
) -> HistoryIdentity | None:
    """等待前后重新核验相同来源，避免另一个账号或投递继承旧正文和回执。"""

    source = resolve_history_source(event, logger)
    if source is None:
        return None
    notice = None
    if fact is not None:
        # token 证明事实来自本事件，无法证明等候期间事件内的账号和类型未被修改。
        if not is_verified_member_join_fact(fact, event=event) or extract_trusted_member_join_event(event) != fact:
            log_always(logger, "warning", "[ChatPlus] 成员加入事实已变化，放弃旧身份与回执")
            return None
        notice = (fact.sub_type, fact.operator_id, fact.timestamp)
    sender_id, bot_id = resolve_event_ids(event, fact)
    if ((source.verified_bot and bot_id and source.verified_bot != bot_id)
            or (source.verified_sender and sender_id and source.verified_sender != sender_id)):
        log_always(logger, "warning", "[ChatPlus] 账号读取结果不一致，放弃本次历史关联")
        return None
    return HistoryIdentity(source, sender_id, bot_id or source.verified_bot, get_platform_message_id(event), notice)


def resolve_event_ids(
    event: Any, resolved_member_join_event: TrustedMemberJoinEvent | None,
) -> tuple[str, str]:
    """收集与回复共用同一身份规则，只接受当前事件的可信加入事实。"""

    if not is_verified_member_join_fact(resolved_member_join_event, event=event):
        resolved_member_join_event = None
    # sender_id 在这里提前提取，是为了让 reply_pipeline 的守卫阶段不直接依赖
    # AstrBot event 方法。成员加入事件优先使用已通过 raw/event 冲突校验的 member_id；
    # 如果 getter 恰好缺失，黑名单仍能正确拦截该成员，且不会先触发资料 API。
    sender_id = (
        resolved_member_join_event.member_id
        if resolved_member_join_event is not None
        and resolved_member_join_event.member_id
        else _call(event, "get_sender_id")
    )
    # self_id 同样优先使用可信事件事实，保证多账号 API 路由不会因 getter 缺失退化。
    # 普通消息先读公开 getter。收集端如有独立核实的 OneBot 账号可再补齐缺失值。
    self_id = (
        resolved_member_join_event.self_id
        if resolved_member_join_event is not None
        and resolved_member_join_event.self_id
        else _call(event, "get_self_id")
    )
    return sender_id, self_id


def _call(event: Any, method_name: str) -> str:
    """安全调用事件取值方法并返回字符串。

    群聊身份核验只需要少量 event 字段，因此保留一个本地 helper，避免为了一个字段
    引入更重的事件适配层。未来提取字段增多时，可以把这类逻辑迁到 common.platform。
    """

    try:
        method = getattr(event, method_name, None)
    except Exception:
        # 动态代理可能在属性读取阶段抛错；入口参数按缺失字段降级，不中断整条事件。
        return ""
    if not callable(method):
        return ""
    try:
        return str(method() or "")
    except Exception:
        return ""
