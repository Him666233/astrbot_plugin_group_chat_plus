"""共用历史仓储。读写都必须指定 scope 与完整 UMO，没有隐式跨会话扫描。"""

from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from typing import Iterator

from ..models.cache_message import CachedMessage, CachedMessageBlock, HistoryBlockHeader, HistoryReceipt
from ..models.config import MAX_HISTORY_MESSAGES, MessageHistoryConfig
from ..models.history_evidence import HistoryEvidence
from .cache_ledger_path import history_path, resolve_history_root
from .cache_message_codec import decode_message, read_block
from .cache_message_ledger import history_transaction
from .history_delivery import delivery_identity, find_delivery, remember_delivery
from .history_evidence import attach_history_evidence, read_history_evidence
from .history_revision import check_revision
from .history_source import verify_source
from .history_write_attempt import HistoryWriteAttempt
from .history_writer import append_message


def _page_cursor(limit: int, before: int | None) -> int:
    """整块和目录使用相同的排他游标规则。"""

    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("每页必须读取 1 至 100 个小块")
    if before is not None and (type(before) is not int or not 1 <= before <= 2**63 - 1):
        raise ValueError("翻页游标必须是 64 位正整数块起始序号")
    return before if before is not None else 2**63 - 1


def _headers(db: sqlite3.Connection, cursor: int, limit: int) -> Iterator[sqlite3.Row]:
    """按整数主键倒查一页块头，再以从旧到新的顺序返回。"""

    rows = db.execute(
        "SELECT * FROM blocks WHERE start_seq < ? ORDER BY start_seq DESC LIMIT ?",
        (cursor, limit),
    )
    return reversed(list(rows))


class CacheMessageRepository:
    """同步 SQLite 操作；运行时由公共收集入口放到工作线程内执行。"""

    def __init__(self, root: Path | None = None) -> None:
        """测试可传独立根目录。实际使用时延迟解析框架目录，避免启动即创建文件。"""

        self._root = root

    def path_for(self, scope: str, conversation_id: str) -> Path:
        """返回一个会话文件的位置，不读取或遍历其他文件。"""

        root = self._root if self._root is not None else resolve_history_root()
        return history_path(root, scope, conversation_id)

    def append(
        self, scope: str, conversation_id: str, *, history: MessageHistoryConfig,
        messages_per_group: int, text: str, received_at: float,
        sender_id: str = "", platform_message_id: str = "", bot_id: str = "",
        source_id: str = "", revoked: Event | None = None,
        attempt: HistoryWriteAttempt | None = None,
    ) -> HistoryReceipt:
        """原子地写入一条，事务提交后才交付回执；非法参数不允许触发清理。"""

        limits = (messages_per_group, history.max_messages, history.trim_count)
        if (any(type(value) is not int for value in limits)
                or not 1 <= messages_per_group <= 200
                or not 1 <= history.max_messages <= MAX_HISTORY_MESSAGES
                or not 0 <= history.trim_count <= history.max_messages):
            raise ValueError("历史保留策略或分块条数无效")
        if not isinstance(text, str) or not text.strip() or not math.isfinite(received_at):
            raise ValueError("请提供有效历史正文和接收时间")
        if not isinstance(source_id, str) or (source_id and not source_id.strip()):
            raise ValueError("历史来源标识无效")
        check_revision(revoked)
        if attempt is not None:
            attempt.check_request(scope, conversation_id, source_id, bot_id, sender_id, platform_message_id)
        identity = delivery_identity(bot_id, sender_id, platform_message_id)
        path = self.path_for(scope, conversation_id)
        with history_transaction(path, scope, conversation_id, write=True) as db:
            # 等待线程池和数据库锁都可能跨过配置变更。去重必须早于容量清理。
            check_revision(revoked)
            verify_source(db, source_id)
            receipt = find_delivery(db, identity) if identity is not None else None
            if receipt is None:
                receipt = append_message(
                    db, history=history, capacity=messages_per_group, text=text,
                    sender_id=sender_id, platform_message_id=platform_message_id,
                    received_at=received_at,
                )
                if identity is not None:
                    remember_delivery(db, identity, receipt.sequence)
            # 重复投递取原位置与原容量，库尾及保留范围始终采用本次事务的实际状态。
            receipt = attach_history_evidence(
                db, scope, conversation_id, receipt, source_id, identity, messages_per_group,
                sender_id=sender_id, platform_message_id=platform_message_id,
            )
            # 大批量清理期间如已切换策略，撤销本次事务的全部操作。
            check_revision(revoked)
        # 退出事务才代表提交成功。为收集方单独保留同一回执的引用，不能在外层补登记。
        if attempt is not None:
            attempt.confirm(receipt)
        return receipt

    @contextmanager
    def _reader(self, scope: str, conversation_id: str) -> Iterator[sqlite3.Connection | None]:
        """不存在的会话返回空结果，损坏或归属冲突的库抛错，绝不自动重建。"""

        path = self.path_for(scope, conversation_id)
        if not path.exists():
            yield None
            return
        with history_transaction(path, scope, conversation_id, write=False) as db:
            yield db

    def find_evidence(
        self, scope: str, conversation_id: str, block_id: str, message_id: str,
    ) -> HistoryEvidence | None:
        """只读复核一个原地址。缺库、缺计数保护或没有该位置时不推测已裁剪。

        不读取正文，单次只核实目标块及其相邻边界。账号来自此条记录的投递索引，
        取用前业务还须独立核对本次来源、读取权限和快照时效。
        """

        with self._reader(scope, conversation_id) as db:
            if db is None:
                return None
            return read_history_evidence(db, scope, conversation_id, block_id, message_id)

    def count(self, scope: str, conversation_id: str) -> int:
        """从单行元数据取得保留数，不扫描消息表。"""

        with self._reader(scope, conversation_id) as db:
            if db is None:
                return 0
            return db.execute("SELECT retained FROM history WHERE id=1").fetchone()[0]

    def list_blocks(
        self, scope: str, conversation_id: str, *, limit: int = 20, before: int | None = None,
    ) -> tuple[CachedMessageBlock, ...]:
        """返回最近一页，页内从旧到新。向前翻页传上一页首块的 start_sequence。"""

        cursor = _page_cursor(limit, before)
        with self._reader(scope, conversation_id) as db:
            if db is None:
                return ()
            return tuple(
                read_block(db, header, scope, conversation_id)
                for header in _headers(db, cursor, limit)
            )

    def list_block_headers(
        self, scope: str, conversation_id: str, *, limit: int = 20, before: int | None = None,
    ) -> tuple[HistoryBlockHeader, ...]:
        """先浏览块目录和仍有效的块内编号范围，不查正文。按需再用 find_message 精确定位。"""

        cursor = _page_cursor(limit, before)
        with self._reader(scope, conversation_id) as db:
            if db is None:
                return ()
            # 仅从唯一索引两端取值。头部可能已被裁剪，末块也可能由于配置改变提前结束。
            result = []
            for row in _headers(db, cursor, limit):
                bounds = db.execute("""
                    SELECT
                        (SELECT position FROM messages WHERE block_start=?
                         ORDER BY position LIMIT 1),
                        (SELECT position FROM messages WHERE block_start=?
                         ORDER BY position DESC LIMIT 1)
                """, (row["start_seq"], row["start_seq"])).fetchone()
                result.append(HistoryBlockHeader(
                    block_id=row["block_id"], start_sequence=row["start_seq"],
                    created_at=row["created_at"], capacity=row["capacity"],
                    first_message_id=str(bounds[0]), last_message_id=str(bounds[1]),
                ))
            return tuple(result)

    def find_block(
        self, scope: str, conversation_id: str, block_id: str,
    ) -> CachedMessageBlock | None:
        """由块的唯一索引定位，无需从第一页开始翻找。"""

        if not isinstance(block_id, str) or not block_id:
            return None
        with self._reader(scope, conversation_id) as db:
            if db is None:
                return None
            header = db.execute("SELECT * FROM blocks WHERE block_id=?", (block_id,)).fetchone()
            return read_block(db, header, scope, conversation_id) if header else None

    def find_message(
        self, scope: str, conversation_id: str, block_id: str, message_id: str,
    ) -> CachedMessage | None:
        """通过两个唯一索引直接查一条，已淘汰的序号不能匹配到别的消息。"""

        if not isinstance(block_id, str) or not block_id:
            return None
        if (not isinstance(message_id, str) or not 1 <= len(message_id) <= 3
                or not message_id.isascii() or not message_id.isdecimal() or message_id[0] == "0"):
            return None
        with self._reader(scope, conversation_id) as db:
            if db is None:
                return None
            row = db.execute("""
                SELECT m.* FROM blocks AS b JOIN messages AS m ON b.start_seq=m.block_start
                WHERE b.block_id=? AND m.position=?
            """, (block_id, int(message_id))).fetchone()
            return decode_message(row) if row else None
