"""将同一次群聊采集与独立的接收依据关联。平台身份由入口核实，这里不持有事件。"""

from typing import Any

from ..common.models.cache_message import CACHE_SCOPE_GROUP
from ..common.models.memory_message import MemorySource
from ..common.models.reception import ReceptionEvidence
from ..common.utils.history_address_validation import verify_receipt_origin
from ..common.utils.log_alerts import log_degradation, log_recovery
from ..common.utils.logging import log_detail
from ..common.utils.reception import capture_reception, matches_reception
from .history_handoff import CollectedMessage, HistoryIdentity


def group_memory_source(identity: HistoryIdentity) -> MemorySource:
    """同一身份用于接收依据和原块转换。OneBot 包装字段与已验证的原始事件不得冲突。"""

    source = identity.source
    if ((source.verified_bot and source.verified_bot != identity.bot_id)
            or (source.verified_sender and source.verified_sender != identity.sender_id)):
        raise ValueError("群聊采集身份不一致")
    return MemorySource(CACHE_SCOPE_GROUP, source.umo, identity.bot_id, source.group_id)


def record_group_reception(
    message: CollectedMessage, *, received_at: float, arrival_sequence: int,
    parse_revision: int, logger: Any,
) -> ReceptionEvidence | None:
    """只在首次解析成功后、尝试写入之前调用。缺少依据不应阻断独立的历史采集。"""

    identity = message.identity
    scope = identity.source.umo
    try:
        if not message.parsed.parsing_completed:
            raise ValueError("解析尚未完成")
        evidence = capture_reception(
            group_memory_source(identity), text=message.parsed.text,
            sender_id=identity.sender_id, platform_message_id=identity.platform_message_id,
            received_at=received_at, arrival_sequence=arrival_sequence, parse_revision=parse_revision,
        )
    except Exception as exc:
        log_degradation(logger, "群聊接收依据", scope, "本次无法核验接收副本，保留原采集流程: %s", exc)
        return None
    log_recovery(logger, "群聊接收依据", scope)
    log_detail(logger, "[ChatPlus] 接收依据已建立，到达序=%d，解析代次=%d", arrival_sequence, parse_revision)
    return evidence


def verify_group_reception(message: CollectedMessage) -> None:
    """交接时核对接收依据与本条身份。旧入口无凭据仍沿用旧契约，不能补造已验证状态。"""

    message.verify_binding()
    identity = message.identity
    if message.reception is not None:
        if not message.parsed.parsing_completed or not matches_reception(
            message.reception, group_memory_source(identity), text=message.parsed.text,
            sender_id=identity.sender_id, platform_message_id=identity.platform_message_id,
        ):
            raise ValueError("本次解析与接收依据不符")
    receipt = message.receipt
    if receipt is not None:
        verify_receipt_origin(
            receipt, scope=CACHE_SCOPE_GROUP, conversation_id=identity.source.umo,
            source_id=identity.source.group_id, bot_id=identity.bot_id,
        )
