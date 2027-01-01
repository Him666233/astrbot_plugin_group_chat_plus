"""内存接收仓储地址前的严格校验。坏编号不能走历史展示用的容错格式化。"""

from ..models.cache_message import HistoryReceipt
from ..models.history_evidence import HistoryEvidence


def history_position(receipt: HistoryReceipt) -> int:
    """校验地址自身能证明的部分。原容量和起点要到对照独立块头时才能确认。"""

    if type(receipt) is not HistoryReceipt:
        raise ValueError("历史定位需要只读回执")
    if type(receipt.block_id) is not str or not receipt.block_id.strip():
        raise ValueError("历史块标识无效")
    value = receipt.message_id
    if (type(value) is not str or not 1 <= len(value) <= 3 or value[0] == "0"
            or not value.isascii() or not value.isdecimal() or int(value) > 200):
        raise ValueError("历史块内编号无效")
    position = int(value)
    if type(receipt.sequence) is not int or not position <= receipt.sequence < 2**63:
        raise ValueError("历史序号无法对应有效块起点")
    if (type(receipt.block_complete) is not bool or type(receipt.duplicate) is not bool
            or type(receipt.removed_count) is not int
            or not 0 <= receipt.removed_count < receipt.sequence
            or (receipt.duplicate and receipt.removed_count)):
        raise ValueError("历史回执的清理或末位信息无效")
    # 同版本原地址必须一致。新写入位于当时库尾，重复投递可指向较早的任意保留位置。
    evidence = receipt.evidence
    if evidence is not None and (
        type(evidence) is not HistoryEvidence or receipt.block_id != evidence.block_id
        or value != evidence.message_id or receipt.sequence != evidence.sequence
        or receipt.block_complete != (position == evidence.capacity)
        or receipt.removed_count >= evidence.first_sequence
        or (not receipt.duplicate and receipt.sequence != evidence.last_sequence)
    ):
        raise ValueError("历史回执与原块证据不一致")
    return position


def verify_receipt_origin(
    receipt: HistoryReceipt, *, scope: str, conversation_id: str, source_id: str, bot_id: str,
) -> None:
    """核对交给当前来源的原地址。旧回执无额外证明，索引未登记的账号保持未知。"""

    history_position(receipt)
    evidence = receipt.evidence
    if evidence is None:
        return
    if (evidence.scope != scope or evidence.conversation_id != conversation_id
            or evidence.source_id != source_id or (evidence.bot_id and evidence.bot_id != bot_id)):
        raise ValueError("本条仓储证据与消息来源不符")
