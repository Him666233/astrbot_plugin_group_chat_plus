"""按轮登记防重、提交和实际结果。只有已确认的公开文字生成可回看的大块。"""

import hashlib
import json
import time
from pathlib import Path
from threading import Lock
from weakref import WeakValueDictionary

from ..models.memory_message import MemorySource
from ..models.reply_config import AIHistoryConfig
from ..models.reply_round import RoundView
from .ai_ledger import ai_transaction
from .ai_snapshot import checksum, compact, make_snapshot, validate_snapshot
from .cache_ledger_path import history_path, resolve_ai_history_root
from .history_delivery import delivery_identity


def _decode(row, source):
    if row["bot"] != source.bot_id or row["checksum"] != checksum(source, row["round_id"], row["body"]):
        raise ValueError("AI 回合校验失败")
    data = json.loads(row["body"])
    validate_snapshot(data, row["round_id"])
    return data


def _keys(view):
    """投递凭据和历史序号分开，保留同文不同 ID。重启后不重播未决动作。"""

    tokens = []
    for candidate in view.candidates:
        msg = candidate.message
        identity = delivery_identity(msg.source.bot_id, msg.sender_id, msg.platform_message_id)
        if msg.source != view.source or not identity or not msg.sender_id.strip():
            raise ValueError("回合投递身份不完整")
        tokens.append(hashlib.sha256(compact(identity).encode("utf-8")).hexdigest())
    if not tokens or len(set(tokens)) != len(tokens):
        raise ValueError("重复或空的候选投递")
    return tokens


def _make_room(db, source, policy: AIHistoryConfig):
    """只在新回合确认成功时检查一批。先逐个验证原大块，再删除，不追删积压。"""

    maximum, trim = policy.max_rounds, policy.trim_count
    if type(maximum) is not int or type(trim) is not int or not 1 <= trim <= maximum <= 2**53 - 1:
        return
    bot = source.bot_id
    total = db.execute("SELECT retained FROM totals WHERE bot=?", (bot,)).fetchone()
    if not total or total[0] < maximum:
        return
    ids = []
    for row in db.execute("SELECT * FROM replies WHERE bot=? ORDER BY serial LIMIT ?", (bot, trim)):
        _decode(row, source)
        ids.append(row["round_id"])
    if len(ids) != trim:
        raise ValueError("清理批次缺失")
    for key in ids:
        if db.execute("DELETE FROM replies WHERE bot=? AND round_id=?", (bot, key)).rowcount != 1:
            raise ValueError("清理对象变化")
        if (
            db.execute(
                "DELETE FROM actions WHERE bot=? AND round_id=? AND state='sent'", (bot, key)
            ).rowcount
            != 1
        ):
            raise ValueError("清理回合状态不一致")
    db.execute("UPDATE totals SET retained=retained-? WHERE bot=?", (trim, bot))


class AIHistory:
    """读写只接受已核验来源。同步接口可由私聊单独调用，无事件依赖。"""

    def __init__(self, root: Path | None = None):
        self.root = root
        # 同一次登记只接受原始、冻结的回合对象。弱引用不额外留存完整消息，
        # 重载后旧事件没有继续提交的能力。现有 SQLite 文件无须改表。
        self._active = WeakValueDictionary()
        self._lock = Lock()

    def _require_original(self, view):
        with self._lock:
            if self._active.get((view.source, view.round_id)) is not view:
                raise ValueError("回合与当前实例登记的原始输入不一致")

    def path_for(self, source: MemorySource) -> Path:
        return history_path(self.root or resolve_ai_history_root(), source.scope, source.unified_msg_origin)

    def _transaction(self, source, *, write=True):
        return ai_transaction(self.path_for(source), source, write=write)

    def recent(self, source: MemorySource, count: int) -> tuple[dict, ...]:
        """倒序限量，正序展示。有损坏时不向前越界凑数。"""

        if type(count) is not int or not 0 <= count <= 20:
            raise ValueError("回合回看个数须为 0～20")
        if not count or not self.path_for(source).exists():
            return ()
        with self._transaction(source, write=False) as db:
            rows = db.execute(
                """SELECT r.*, a.state, a.bot AS owner_bot FROM replies r
                LEFT JOIN actions a ON a.round_id=r.round_id
                WHERE r.bot=? ORDER BY r.serial DESC LIMIT ?""",
                (source.bot_id, count),
            )
            result = []
            for row in rows:
                if row["state"] != "sent" or row["owner_bot"] != source.bot_id:
                    raise ValueError("回合归属或交付状态不一致")
                result.append(_decode(row, source))
            return tuple(reversed(result))

    def begin(self, view: RoundView) -> bool:
        """先占用全部候选投递再允许计费。冲突时整轮不重复执行。"""

        tokens, bot = _keys(view), view.source.bot_id
        with self._transaction(view.source) as db:
            if any(db.execute("SELECT 1 FROM inputs WHERE token=?", (key,)).fetchone() for key in tokens):
                return False
            db.execute(
                "INSERT INTO actions(round_id,bot,state,created) VALUES(?,?,'running',?)",
                (view.round_id, bot, time.time()),
            )
            db.executemany("INSERT INTO inputs VALUES(?,?)", ((key, view.round_id) for key in tokens))
            # 无正文的沉默/拒绝摘要只留近期 1000 次。不会裁剪未决动作和已发送的大块。
            db.execute(
                """DELETE FROM actions WHERE serial IN (
                SELECT serial FROM actions WHERE bot=? AND state IN ('silent','failed')
                ORDER BY serial DESC LIMIT -1 OFFSET 1000)""",
                (bot,),
            )
        with self._lock:
            self._active[view.source, view.round_id] = view
        return True

    def transition(self, view: RoundView, state: str, center=None):
        """只接受单向迁移。不从结果未知恢复成待发送。"""

        if state not in {"submitted", "silent", "failed", "unknown"}:
            raise ValueError("非法回合状态")
        if state == "submitted" and (type(center) is not int or not 1 <= center <= len(view.candidates)):
            raise ValueError("提交缺少合法中心")
        self._require_original(view)
        if state != "submitted" and center is not None:
            raise ValueError("不得重写原提交中心")
        before = "submitted" if state == "unknown" else "running"
        with self._transaction(view.source) as db:
            changed = db.execute(
                """UPDATE actions SET state=?,center=coalesce(?, center)
                WHERE round_id=? AND bot=? AND state=?""",
                (state, center, view.round_id, view.source.bot_id, before),
            )
            if changed.rowcount != 1:
                raise ValueError("回合已结束或未登记")

    def confirm(self, view: RoundView, center: int, public: str, policy: AIHistoryConfig) -> bool:
        """提交结果与大块同事务确认。重复确认不触发清理，回执错交时回滚。"""

        self._require_original(view)
        source, key = view.source, view.round_id
        body = compact(make_snapshot(view, center, public, time.time()))
        with self._transaction(source) as db:
            row = db.execute(
                "SELECT state,center FROM actions WHERE round_id=? AND bot=?", (key, source.bot_id)
            ).fetchone()
            if not row or row["center"] != center:
                raise ValueError("未找到原发送动作")
            tokens = {r[0] for r in db.execute("SELECT token FROM inputs WHERE round_id=?", (key,))}
            if tokens != set(_keys(view)):
                raise ValueError("交付来源不匹配")
            if row["state"] == "sent":
                prior = db.execute("SELECT * FROM replies WHERE round_id=?", (key,)).fetchone()
                if not prior or _decode(prior, source)["助手"]["公开回复"] != public:
                    raise ValueError("重复交付回执冲突")
                return False
            if row["state"] != "submitted":
                raise ValueError("没有待确认的发送动作")
            _make_room(db, source, policy)
            db.execute(
                "INSERT INTO replies(round_id,bot,body,checksum) VALUES(?,?,?,?)",
                (key, source.bot_id, body, checksum(source, key, body)),
            )
            db.execute(
                """INSERT INTO totals VALUES(?,1)
                ON CONFLICT(bot) DO UPDATE SET retained=retained+1""",
                (source.bot_id,),
            )
            db.execute("UPDATE actions SET state='sent' WHERE round_id=?", (key,))
            return True

    def record_sync(self, view: RoundView, outcome: str):
        """平台同步单独结算，失败不改变已经发言的事实。"""

        self._require_original(view)
        with self._transaction(view.source) as db:
            db.execute(
                "UPDATE actions SET sync=? WHERE round_id=? AND bot=? AND state='sent'",
                (outcome, view.round_id, view.source.bot_id),
            )
