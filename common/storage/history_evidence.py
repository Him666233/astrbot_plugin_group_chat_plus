"""在已有会话事务内核实单条地址，只读取计数、块位置及该条投递归属。"""

import sqlite3
from dataclasses import replace

from ..models.cache_message import HistoryReceipt
from ..models.history_evidence import HistoryEvidence
from ..utils.history_address_validation import history_position
from .history_delivery import HistoryDeliveryConflict, delivery_identity
from .history_integrity import checked_history_range


def _stored_source(db: sqlite3.Connection, tables: set[str]) -> str:
    """旧库可能从未绑定来源。读路径不能调用会建表的 verify_source。"""

    if "history_source" not in tables:
        return ""
    row = db.execute("SELECT source_id FROM history_source WHERE id=1").fetchone()
    if row is None:
        return ""
    if type(row[0]) is not str or not row[0].strip():
        raise ValueError("历史来源绑定无效")
    return row[0]


# 仅供提交前核对本次目标，依次为原始发送者、原生 ID、去重键和是否重投。
# 只读复核没有这份输入，旧记录也可能没有索引，不能把当前调用者当作原始接收账号。
_DeliveryKey = tuple[str, str, str]
_ExpectedDelivery = tuple[str, str, _DeliveryKey | None, bool]


def _check_delivery_target(
    expected: _ExpectedDelivery, stored_sender: str, stored_native: str, indexed: _DeliveryKey | None,
) -> None:
    """把目标行与本次投递交叉核对。两条同账号记录可能各自自洽，不能只核对账号。"""

    sender, native, identity, duplicate = expected
    if indexed != identity or stored_sender != sender:
        raise HistoryDeliveryConflict("目标历史行的投递索引或发送者不匹配")
    if duplicate:
        # 投递查重使用去掉首尾空白的原生 ID，旧行仍保留首次收到的原值。
        if identity is None or delivery_identity(identity[0], sender, native) != identity:
            raise HistoryDeliveryConflict("重投消息与目标历史行的投递身份不符")
    elif stored_native != native:
        # 新增必须逐字一致。空 ID 与占位 ID 即使都不参与去重，也不能相互替换。
        raise HistoryDeliveryConflict("新增历史行的原生消息标识不匹配")


def _stored_bot(
    db: sqlite3.Connection, tables: set[str], sequence: int, expected: _ExpectedDelivery | None,
) -> str:
    """只取目标行的身份字段和可选索引。缺索引的历史行不能借用邻行账号。"""

    if "history_deliveries" in tables:
        row = db.execute("""
            SELECT m.sender_id, m.platform_message_id, d.bot, d.sender, d.native
            FROM messages AS m LEFT JOIN history_deliveries AS d ON d.seq=m.seq
            WHERE m.seq=?
        """, (sequence,)).fetchone()
    else:
        # 仅接收过无 ID 消息或来自旧版的库可能没有投递表。只读核对不创建新表。
        row = db.execute("""
            SELECT sender_id, platform_message_id, NULL, NULL, NULL FROM messages WHERE seq=?
        """, (sequence,)).fetchone()
    if row is None:
        raise HistoryDeliveryConflict("历史目标行缺失")
    stored_sender, stored_native, bot, sender, native = row
    indexed = None
    if bot is not None:
        indexed = (bot, sender, native)
        if (type(bot) is not str
                or delivery_identity(bot, stored_sender, stored_native) != indexed):
            raise HistoryDeliveryConflict("历史投递索引与消息身份不一致")
    if expected is not None:
        _check_delivery_target(expected, stored_sender, stored_native, indexed)
    return bot if bot is not None and bot.strip() else ""


def _check_neighbor(
    db: sqlite3.Connection, sequence: int, expected_start: int,
) -> None:
    """核实相邻物理块的交界。上块可能因配置变化提前结束，不要求写满。"""

    row = db.execute("""
        SELECT m.block_start, m.position, b.capacity
        FROM messages AS m JOIN blocks AS b ON b.start_seq=m.block_start WHERE m.seq=?
    """, (sequence,)).fetchone()
    if (row is None or row[0] != expected_start or row[1] != sequence - expected_start + 1
            or not 1 <= row[1] <= row[2] <= 200):
        raise ValueError("相邻历史块的交界位置不一致")


def _block_range(
    db: sqlite3.Connection, start: int, capacity: int, first: int, last: int,
) -> tuple[int, int]:
    """从物理相邻块与实际保留区间计算首末位置，逐个核对目标块的覆盖索引。"""

    if (type(start) is not int or not 1 <= start <= last
            or type(capacity) is not int or not 1 <= capacity <= 200):
        raise ValueError("历史块头无效")
    previous, following = db.execute("""
        SELECT (SELECT start_seq FROM blocks WHERE start_seq < ? ORDER BY start_seq DESC LIMIT 1),
               (SELECT start_seq FROM blocks WHERE start_seq > ? ORDER BY start_seq LIMIT 1)
    """, (start, start)).fetchone()
    if (previous is None) != (start <= first):
        raise ValueError("历史前块与保留首序不一致")
    if previous is not None:
        _check_neighbor(db, start - 1, previous)
    if following is not None:
        _check_neighbor(db, following, following)
    begin = max(1, first - start + 1)
    end = following - start if following is not None else last - start + 1
    if not 1 <= begin <= end <= capacity:
        raise ValueError("历史块头与保留范围不一致")

    # 仅用唯一索引 (block_start, position) 与其自带的整数主键。
    # 首尾吻合仍可能中间错位。容量上限 200，额外一行足以发现越界。
    rows = db.execute("""
        SELECT seq, position FROM messages WHERE block_start=? ORDER BY position LIMIT 201
    """, (start,))
    expected = begin
    for sequence, position in rows:
        if type(position) is not int or position != expected or sequence != start + expected - 1:
            raise ValueError("原块内位置与历史序号不一致")
        expected += 1
    if expected != end + 1:
        raise ValueError("原块内保留位置不完整")
    return begin, end


def read_history_evidence(
    db: sqlite3.Connection, scope: str, conversation_id: str, block_id: str, message_id: str,
    *, expected: _ExpectedDelivery | None = None,
) -> HistoryEvidence | None:
    """调用方已在同一事务核对 scope 和完整 UMO。缺失返回 None，矛盾拒绝交付。"""

    if (type(block_id) is not str or not block_id.strip()
            or type(message_id) is not str or not 1 <= len(message_id) <= 3
            or message_id[0] == "0" or not message_id.isascii() or not message_id.isdecimal()
            or int(message_id) > 200):
        return None
    bounds = checked_history_range(db)
    if bounds is None:
        return None
    last, retained = bounds
    first = last - retained + 1
    header = db.execute(
        "SELECT start_seq, capacity FROM blocks WHERE block_id=?", (block_id,)
    ).fetchone()
    if header is None:
        return None
    start, capacity = header
    begin, end = _block_range(db, start, capacity, first, last)
    position = int(message_id)
    if not begin <= position <= end:
        return None
    tables = {row[0] for row in db.execute("""
        SELECT name FROM sqlite_master WHERE type='table'
        AND name IN ('history_source', 'history_deliveries')
    """)}
    return HistoryEvidence(
        scope=scope, conversation_id=conversation_id, source_id=_stored_source(db, tables),
        bot_id=_stored_bot(db, tables, start + position - 1, expected),
        block_id=block_id, message_id=message_id, start_sequence=start, capacity=capacity,
        received_through=end, first_retained=begin, first_sequence=first,
        last_sequence=last, retained=retained,
    )


def attach_history_evidence(
    db: sqlite3.Connection, scope: str, conversation_id: str, receipt: HistoryReceipt,
    source_id: str, identity: _DeliveryKey | None, capacity: int,
    *, sender_id: str, platform_message_id: str,
) -> HistoryReceipt:
    """在写事务退出前校验原回执。提交、回滚和策略撤销仍由外层统一管理。"""

    evidence = read_history_evidence(
        db, scope, conversation_id, receipt.block_id, receipt.message_id,
        expected=(sender_id, platform_message_id, identity, receipt.duplicate),
    )
    # 写前已核实独立计数，当前投递也应仍在库内。只有新增才要求容量与本次配置相符。
    if evidence is None or evidence.source_id != source_id:
        raise HistoryDeliveryConflict("历史回执与本次事务的原地址或来源不符")
    if not receipt.duplicate and evidence.capacity != capacity:
        raise ValueError("历史回执与本次事务的容量不一致")
    result = replace(receipt, evidence=evidence)
    history_position(result)
    return result
