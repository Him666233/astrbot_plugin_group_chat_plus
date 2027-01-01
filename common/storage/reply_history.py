"""从完整入站库冻结本轮可见范围。复用原事务和投递索引，不另猜路径、不迁库。"""

from dataclasses import replace
from math import isfinite

from ..models.reply_round import Candidate, VisibleBlock, VisibleMessage
from ..utils.history_address_validation import verify_receipt_origin
from ..utils.reception import matches_reception
from .history_delivery import delivery_identity
from .history_evidence import read_history_evidence


def _check_candidate(db, item: Candidate) -> Candidate:
    """先查独立地址及保留证据。内存命中不重读正文，异常仅允许原址复核一次。"""

    msg, original = item.message, item.reception
    source, receipt = msg.source, msg.history_receipt
    if (
        not receipt
        or receipt.duplicate
        or msg.history_status != "written"
        or not receipt.evidence
        or source != original.source
        or msg.sender_id != original.sender_id
        or msg.platform_message_id != original.platform_message_id
        or msg.received_at != original.received_at
        or msg.arrival_sequence != original.arrival_sequence
        or not msg.sender_id.strip()
        or msg.sender_id == source.bot_id
    ):
        raise ValueError("不能把不确定的来源用作候选")
    delivery = delivery_identity(source.bot_id, msg.sender_id, msg.platform_message_id)
    if not delivery:
        raise ValueError("无法核实原生投递")
    verify_receipt_origin(
        receipt,
        scope=source.scope,
        conversation_id=source.unified_msg_origin,
        source_id=source.group_id,
        bot_id=source.bot_id,
    )
    prior = receipt.evidence
    current = read_history_evidence(
        db,
        source.scope,
        source.unified_msg_origin,
        receipt.block_id,
        receipt.message_id,
        expected=(msg.sender_id, msg.platform_message_id, delivery, False),
    )
    if (
        current is None
        or current.sequence != receipt.sequence
        or prior.bot_id != source.bot_id
        or current.source_id != source.group_id
        or current.bot_id != source.bot_id
        or current.capacity != prior.capacity
        or current.last_sequence < prior.last_sequence
        or current.first_sequence < prior.first_sequence
    ):
        raise ValueError("候选已裁剪、归属冲突或历史回退")
    if matches_reception(
        original,
        source,
        text=msg.text,
        sender_id=msg.sender_id,
        platform_message_id=msg.platform_message_id,
    ):
        return item
    row = db.execute("SELECT text,received_at FROM messages WHERE seq=?", (item.sequence,)).fetchone()
    if (
        not row
        or row["received_at"] != msg.received_at
        or not matches_reception(
            original,
            source,
            text=row["text"],
            sender_id=msg.sender_id,
            platform_message_id=msg.platform_message_id,
        )
    ):
        raise ValueError("原地址正文无法复验")
    return replace(item, message=replace(msg, text=row["text"]))


def verify_candidates(repository, candidates: tuple[Candidate, ...]) -> tuple[Candidate, ...]:
    """核对整批再评分，同会话按库序排序，不用配置上限推断被裁剪位置。"""

    source = candidates[0].message.source
    if any(item.message.source != source for item in candidates) or len(
        {item.sequence for item in candidates}
    ) != len(candidates):
        raise ValueError("跨来源或重复的候选")
    with repository._reader(source.scope, source.unified_msg_origin) as db:
        if db is None:
            raise ValueError("缺少入站库")
        return tuple(_check_candidate(db, item) for item in sorted(candidates, key=lambda c: c.sequence))


def _visible(db, source, header, cutoff, chosen, deny):
    """编号不重排。未知账号、已撤销可见性及其他账号的消息均不加入模型材料。"""

    key, start = header["block_id"], header["start_seq"]
    rows = db.execute(
        """SELECT m.seq, m.position, m.sender_id, m.received_at, m.platform_message_id,
        d.bot, d.sender, d.native FROM messages m LEFT JOIN history_deliveries d ON m.seq=d.seq
        WHERE m.block_start=? AND m.seq<=? ORDER BY m.position""",
        (start, cutoff),
    ).fetchall()
    if not rows:
        raise ValueError("历史块缺失")
    evidence = read_history_evidence(
        db, source.scope, source.unified_msg_origin, key, str(rows[0]["position"])
    )
    if (
        not evidence
        or evidence.source_id != source.group_id
        or len(rows) != min(cutoff - start + 1, evidence.received_through) - evidence.first_retained + 1
    ):
        raise ValueError("块边界异常")
    values = []
    for offset, row in enumerate(rows, evidence.first_retained):
        seq, sender = row["seq"], row["sender_id"]
        if row["position"] != offset or seq != start + offset - 1:
            raise ValueError("消息编号不连续")
        if row["bot"] != source.bot_id or sender in deny or not sender:
            continue
        if delivery_identity(row["bot"], sender, row["platform_message_id"]) != (
            row["bot"],
            row["sender"],
            row["native"],
        ):
            raise ValueError("历史投递归属不一致")
        if seq in chosen:
            number, candidate = chosen[seq]
            text = candidate.message.text
        else:
            number = 0
            text = db.execute("SELECT text FROM messages WHERE seq=?", (seq,)).fetchone()[0]
        if not isinstance(text, str) or not text.strip() or not isfinite(row["received_at"]):
            raise ValueError("历史正文或接收时间损坏")
        values.append(VisibleMessage(str(offset), text, sender, row["received_at"], number))
    return VisibleBlock(key, tuple(values))


def read_visible_blocks(repository, candidates, previous_count: int, deny=()):
    """在同一只读事务核实全部候选和旧块。N 排除本轮所有块，缺失不会用更早块补齐。"""

    if type(previous_count) is not int or not 0 <= previous_count <= 20:
        raise ValueError("回看块数越界")
    source = candidates[0].message.source
    chosen = {item.sequence: (i, item) for i, item in enumerate(candidates, 1)}
    starts = sorted({item.message.history_receipt.evidence.start_sequence for item in candidates})
    with repository._reader(source.scope, source.unified_msg_origin) as db:
        if not db or any(
            item.message.source != source or _check_candidate(db, item) != item for item in candidates
        ):
            raise ValueError("窗口冻结后候选状态变化")
        old = list(
            db.execute(
                "SELECT * FROM blocks WHERE start_seq<? ORDER BY start_seq DESC LIMIT ?",
                (starts[0], previous_count),
            )
        )
        batch = [*reversed(old)]
        for start in starts:
            row = db.execute("SELECT * FROM blocks WHERE start_seq=?", (start,)).fetchone()
            if not row:
                raise ValueError("本轮原始块缺失")
            batch.append(row)
        blocks = tuple(_visible(db, source, row, max(chosen), chosen, deny) for row in batch)
        if sum(bool(m.candidate) for b in blocks for m in b.messages) != len(candidates):
            raise ValueError("无法证明全部候选可见")
        return tuple(b for b in blocks if b.messages)
