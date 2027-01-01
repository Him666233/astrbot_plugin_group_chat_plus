"""普通历史原地址、独立 AI 大块的校验、保留策略以及私聊显式接口。"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from uuid import UUID

from ..common.models.memory_message import MemoryMessage, MemorySource
from ..common.models.reply_round import Candidate
from ..common.storage.ai_history import AIHistory
from ..common.storage.ai_snapshot import make_snapshot, validate_snapshot
from ..common.storage.reply_history import verify_candidates
from ..common.utils.reception import capture_reception
from ..private_chat.cache_capture import PrivateChatMessageCache
from ..private_chat.reply_history import PrivateReplyHistory
from .reply_harness import Event, ReplyCase, answer, payload, send, until


class ReplyHistoryTests(ReplyCase):
    async def turn(self, i):
        self.ctx.plan = [send("答" + str(i)), answer()]
        event = Event("问题" + str(i))
        pending = await self.start(event)
        self.assertIsNotNone(pending)
        self.assertIsNotNone(await self.deliver(event))
        await until(lambda: not self.receiver._sessions.busy)
        return pending.view

    def db(self):
        return closing(sqlite3.connect(self.archive.path_for(self.source), isolation_level=None))

    async def test_extra_blocks_exclude_current_and_reindex_only_the_copy(self):
        self.configure(default_history_blocks=1, ai_history={"default_rounds": 0})
        for i in range(5):
            await self.run_event(Event(f"普通{i}", at=False))
        view = await self.turn(5)
        selected = payload(self.ctx.calls[0])
        self.assertEqual(len(selected["本会话原始小块"]), 2)
        original = self.repo.list_blocks("group", self.source.unified_msg_origin)
        self.assertEqual([b.key for b in view.blocks], [b.block_id for b in original[-2:]])
        self.assertEqual([m.position for m in view.blocks[-1].messages], ["1", "2"])
        self.assertEqual(selected["本轮可选消息"][0]["原编号"], "2")
        snapshot = self.recent()[0]
        self.assertEqual(UUID(hex=snapshot["大块"]).hex, view.round_id)
        self.assertEqual([b["小块"] for b in snapshot["历史"]], ["B1", "B2"])
        copied = [m for b in snapshot["历史"] for m in b["消息"]]
        self.assertEqual([m["编号"] for m in copied], ["M1", "M2", "M3", "M4"])
        self.assertEqual([m["内容"] for m in copied], [m.text for b in view.blocks for m in b.messages])
        self.assertEqual(snapshot["选中"], "M4")
        self.assertEqual(snapshot["助手"]["编号"], "M5")
        self.assertNotIn("普通0", str(snapshot))
        self.assertNotIn("普通1", str(snapshot))
        self.assertNotIn("原块", str(snapshot))
        self.assertNotEqual(
            self.archive.path_for(self.source), self.repo.path_for("group", self.source.unified_msg_origin)
        )

    async def test_zero_ordinary_blocks_keeps_current_background_and_one_ai_round(self):
        self.configure(default_history_blocks=0, ai_history={"default_rounds": 1})
        views = [await self.turn(i) for i in range(4)]
        self.assertEqual(len(views[-1].blocks), 1)
        self.assertEqual(len(views[-1].blocks[0].messages), 2)
        self.assertEqual(len(views[-1].previous), 1)
        self.assertEqual(views[-1].previous[0]["大块"], views[-2].round_id)
        self.assertEqual(len({v.round_id for v in views}), 4)
        self.assertNotIn(views[0].round_id, str(self.recent()[-1]))
        self.assertNotIn(views[-2].round_id, str(self.recent()[-1]))
        self.assertEqual(len(self.recent(0)), 0)

    async def test_retention_one_batch_and_duplicate_confirmation_is_idempotent(self):
        self.configure(ai_history={"max_rounds": 3, "trim_count": 2})
        views = [await self.turn(i) for i in range(4)]
        self.assertEqual([r["大块"] for r in self.recent()], [v.round_id for v in views[2:]])
        cfg = self.receiver._config.group_chat.ai_history
        self.assertFalse(self.archive.confirm(views[-1], 1, "答3", cfg))
        with self.assertRaises(ValueError):
            self.archive.confirm(views[-1], 1, "另一个结果", cfg)
        with self.assertRaises(ValueError):
            self.archive.confirm(replace(views[-1], blocks=()), 1, "答3", cfg)
        with self.assertRaises(ValueError):
            self.archive.confirm(views[-1], True, "答3", cfg)
        self.assertFalse(AIHistory(self.archive.root).begin(views[-1]))
        self.assertEqual(len(self.recent()), 2)
        self.assertEqual(self.repo.count("group", self.source.unified_msg_origin), 4)

    async def test_zero_or_bad_trim_preserves_backlog_then_single_batch(self):
        self.configure(ai_history={"max_rounds": 1, "trim_count": 0})
        for i in range(3):
            await self.turn(i)
        self.configure(ai_history={"max_rounds": 1, "trim_count": 4})
        await self.turn(3)
        self.assertEqual(len(self.recent()), 4)
        self.configure(ai_history={"max_rounds": 2, "trim_count": 2})
        await self.turn(4)
        self.assertEqual([v["助手"]["公开回复"] for v in self.recent()], ["答2", "答3", "答4"])

    async def test_corrupt_oldest_cannot_be_deleted_or_used_as_context(self):
        self.configure(ai_history={"max_rounds": 1, "trim_count": 1})
        await self.turn(0)
        with self.db() as db:
            db.execute("UPDATE replies SET body='{}'")
        with self.assertRaises(ValueError):
            self.recent()
        self.ctx.plan = [send("已交付"), answer()]
        event = Event(message_id="8991")
        self.assertEqual(await self.run_event(event), "已交付")
        self.assertEqual(payload(self.ctx.calls[-2])["往轮已公开回复大块"], [])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT body FROM replies").fetchall(), [("{}",)])
            self.assertEqual(
                db.execute("SELECT state FROM actions ORDER BY serial").fetchall(),
                [("sent",), ("unknown",)],
            )
        self.assertIsNone(await self.run_event(Event(message_id="8991")))
        self.assertEqual(len(self.ctx.calls), 4)

    async def test_missing_index_or_changed_owner_rejected_and_never_recreated(self):
        view = await self.turn(0)
        with self.db() as db:
            db.execute("UPDATE owner SET umo='wrong'")
        with self.assertRaises(ValueError):
            self.recent()
        with self.db() as db:
            db.execute("UPDATE owner SET umo=?", (self.source.unified_msg_origin,))
            db.execute("DELETE FROM inputs")
        with self.assertRaises(ValueError):
            self.archive.begin(view)
        with self.assertRaises(ValueError):
            self.recent()

    async def test_sibling_session_account_and_wrong_group_are_isolated(self):
        await self.turn(1)
        self.assertEqual(self.archive.recent(replace(self.source, bot_id="other"), 2), ())
        self.assertEqual(
            self.archive.recent(replace(self.source, unified_msg_origin="qq:GroupMessage:123"), 2), ()
        )
        with self.assertRaises(ValueError):
            self.archive.recent(replace(self.source, group_id="999"), 2)
        for invalid in (-1, 21, 1.0, True):
            with self.assertRaises(ValueError):
                self.archive.recent(self.source, invalid)

    async def test_body_recovery_from_exact_address_and_pruned_candidate_rejected(self):
        self.configure(history={"max_messages": 1, "trim_count": 1})
        view = await self.turn(1)
        candidate = view.candidates[0]
        bad = replace(candidate, message=replace(candidate.message, text="被替换"))
        self.assertEqual(verify_candidates(self.repo, (bad,)), (candidate,))
        await self.turn(2)
        with self.assertRaises(ValueError):
            verify_candidates(self.repo, (candidate,))
        self.assertEqual(len(self.recent()), 2)

    async def test_snapshot_rejects_wrong_origin_local_numbers_and_unexpected_fields(self):
        view = await self.turn(1)
        copied = make_snapshot(view, 1, "答", 5.0)
        copied["历史"][0]["消息"][0]["编号"] = "M2"
        with self.assertRaises(ValueError):
            validate_snapshot(copied, view.round_id)
        with self.assertRaises(ValueError):
            validate_snapshot({**self.recent()[0], "旧记录": {}}, view.round_id)
        first = view.blocks[0]
        with self.assertRaises(ValueError):
            make_snapshot(replace(view, blocks=(replace(first, key="错块"),)), 1, "答", 5.0)

    async def test_new_blacklist_excludes_previous_ai_copy_and_raw_sender(self):
        await self.turn(0)
        self.configure(enable_user_blacklist=True, blacklist_user_ids=["甲"])
        self.ctx.plan = [send(), answer()]
        await self.run_event(Event("新问题", sender="乙"))
        material = payload(self.ctx.calls[-2])
        self.assertFalse(material["往轮已公开回复大块"])
        self.assertNotIn("问题0", str(material))

    async def test_private_explicit_access_only(self):
        cfg = self.receiver._config.private_chat
        reader = PrivateReplyHistory(cfg, archive=self.archive)
        cache = PrivateChatMessageCache(cfg, repository=self.repo)
        source = MemorySource("private", "qq1:FriendMessage:uid", "bot1")
        text = "私聊原文"
        receipt = await cache.capture_message(
            source.unified_msg_origin,
            text=text,
            sender_id="uid",
            platform_message_id="777",
            bot_id="bot1",
            received_at=1.0,
        )
        message = MemoryMessage(source, 1, 1.0, text, "uid", "777", "written", receipt)
        evidence = capture_reception(
            source,
            text=text,
            sender_id="uid",
            platform_message_id="777",
            received_at=1.0,
            arrival_sequence=1,
            parse_revision=1,
        )
        blocks = await reader.visible_blocks(self.repo, Candidate(message, evidence, text))
        self.assertEqual(blocks[0].messages[0].text, text)
        self.assertEqual(await reader.recent_replies(source.unified_msg_origin, "bot1"), ())
        self.assertFalse(self.archive.path_for(source).exists())
        with self.assertRaises(ValueError):
            await reader.recent_replies("qq1:GroupMessage:uid", "bot1")
        self.assertFalse(self.ctx.calls)
