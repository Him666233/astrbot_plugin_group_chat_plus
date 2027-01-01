"""单次群聊采集结果的纯转换。供有界窗口使用，不在这里重新读事件或查库。"""

from ..common.models.memory_message import MemoryMessage
from .history_handoff import CollectedMessage
from .reception import group_memory_source, verify_group_reception


def group_memory_message(
    collection: CollectedMessage, *, received_at: float | None = None, arrival_sequence: int | None = None,
) -> MemoryMessage:
    """接收调用方已经复核的同次采集、接收时间和本地到达序，拒绝不完整身份。

    只使用解析出口原文，未知写入不补地址。若来源冲突则抛出固定错误，由调用方
    放弃跨事件保留，不改变既有单事件处理。时钟与顺序均不得从关联 ID 推算。
    """

    identity = collection.identity
    if not collection.parsed.parsing_completed or not collection.parsed.has_text:
        raise ValueError("没有可交接的群聊解析正文")
    verify_group_reception(collection)
    # 旧调用方仍可显式传入时序。已有依据时禁止覆盖，尤其不能用重投时刻冒充原记录。
    evidence = collection.reception
    if evidence is not None:
        if arrival_sequence is not None and (
            type(arrival_sequence) is not int or arrival_sequence != evidence.arrival_sequence
        ):
            raise ValueError("到达顺序与接收依据不符")
        if received_at is not None and (
            type(received_at) not in (int, float) or received_at != evidence.received_at
        ):
            raise ValueError("接收时间与接收依据不符")
        received_at, arrival_sequence = evidence.received_at, evidence.arrival_sequence
    if received_at is None or arrival_sequence is None:
        raise ValueError("缺少接收时序")
    return MemoryMessage(
        source=group_memory_source(identity),
        arrival_sequence=arrival_sequence,
        received_at=received_at,
        sender_id=identity.sender_id,
        platform_message_id=identity.platform_message_id,
        text=collection.parsed.text,
        history_status=collection.status,
        history_receipt=collection.receipt,
    )
