"""按已核实的原地址生成轻量位置凭据，不查询数据库，不持有正文。"""

from hashlib import blake2s
import json

from ..models.memory_block import MemoryBlockKey
from ..models.memory_block_index import MemorySlot
from ..models.memory_message import MemoryMessage
from .history_address_validation import history_position


def memory_slot(key: MemoryBlockKey, message: MemoryMessage) -> MemorySlot:
    """只接受原始写入记录。重复投递的本次展示可能已改变，不能覆盖旧正文。"""

    if message.source != key.source:
        raise ValueError("记录与原块的来源不一致")
    receipt = message.history_receipt
    if message.history_status != "written" or receipt is None:
        raise ValueError("只有原始写入消息可登记历史位置")
    position = history_position(receipt)
    if (receipt.block_id != key.block_id or position > key.capacity
            or receipt.sequence != key.start_sequence + position - 1
            or receipt.block_complete != (position == key.capacity)):
        raise ValueError("回执与原始历史块不匹配")
    if receipt.evidence is not None and receipt.evidence.capacity != key.capacity:
        raise ValueError("目录容量与写入时的原块不一致")
    # 绑定原位置、稳定身份和入库时的正文。接收端的临时到达序不能用作历史身份。
    # 将来从仓储恢复仍需单独证明来源，不能拿校验值查找其他账号或其他历史块。
    source = key.source
    identity = (
        source.scope, source.unified_msg_origin, source.bot_id, source.group_id,
        key.block_id, key.start_sequence, key.capacity, receipt.sequence, position,
        message.sender_id, message.platform_message_id, float(message.received_at) or 0.0,
    )
    digest = blake2s(digest_size=16)
    digest.update(json.dumps(identity, ensure_ascii=True).encode("ascii"))
    digest.update(message.text.encode("utf-8", errors="surrogatepass"))
    return MemorySlot(position, digest.digest())
