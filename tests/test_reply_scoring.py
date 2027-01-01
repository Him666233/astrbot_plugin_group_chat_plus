"""本地打分只认顶层真实方向，重复发言按投递而非正文区分。"""

import unittest
from dataclasses import replace
from types import SimpleNamespace

from ..common.models.config import GroupChatConfig
from ..group_chat.decision_gate import allow_analysis, rank_window
from ..group_chat.trigger_detector import top_level
from ..group_chat.user_state import SessionState
from .reply_harness import Event, ReplyCase, answer, payload, send


def question(text="内容", *, who="甲", received=100, at=False, quoted=False, other=False):
    return SimpleNamespace(
        plain=text,
        mentioned=at,
        quoted=quoted,
        other=other,
        message=SimpleNamespace(sender_id=who, received_at=received),
    )


class ScoringTests(unittest.TestCase):
    def test_at_all_other_mention_and_display_text_never_become_a_real_mention(self):
        event = Event("[At:bot1] @bot1", at=False)
        event.message_obj.message.extend(
            [
                {"type": "at", "data": {"qq": "all"}},
                {"type": "forward", "data": {"content": [{"type": "at", "data": {"qq": "bot1"}}]}},
            ]
        )
        self.assertEqual(top_level(event, "bot1"), (event.text, False, False, False))
        event.message_obj.message.append({"type": "at", "data": {"qq": "other"}})
        self.assertEqual(top_level(event, "bot1")[1:], (False, False, True))
        event.message_obj.message.append({"type": "reply", "data": {"id": "1", "sender_id": "bot1"}})
        self.assertEqual(top_level(event, "bot1")[1:], (False, True, True))

    def test_threshold_name_mention_quote_resolution_and_clamping(self):
        cfg = GroupChatConfig()
        cfg = replace(cfg, scoring=replace(cfg.scoring, names=("小助理",)))
        for item, score in (
            (question("小助理你好"), 40),
            (question("叫一下小助理"), 5),
            (question("请问怎么处理？"), 25),
            (question(quoted=True), 60),
            (question("解决了", at=True), 30),
            (question("不用了", other=True), 0),
            (question("几点？", at=True, quoted=True, other=True), 100),
        ):
            with self.subTest(text=item.plain):
                grades = rank_window((item,), SessionState(), cfg, 50)
                self.assertEqual(grades[0].score, score)
                self.assertEqual(allow_analysis(grades, cfg), score >= 40)

    def test_cooldown_is_session_scoped_zero_disables_and_direct_mentions_bypass(self):
        cfg = GroupChatConfig()
        state = SessionState()
        state.answered("甲", 10)
        item = question("请问", who="乙")
        self.assertEqual(rank_window((item,), state, cfg, 11)[0].score, 10)
        self.assertEqual(rank_window((question(at=True),), state, cfg, 12)[0].score, 70)
        cfg = replace(cfg, reply=replace(cfg.reply, cooldown_seconds=0))
        self.assertEqual(rank_window((item,), state, cfg, 13)[0].score, 25)

    def test_followup_is_consecutive_within_fifteen_seconds_and_user_window_is_bounded(self):
        state = SessionState()
        messages = [
            question().message,
            question(received=115).message,
            question(received=131).message,
            question(who="乙", received=132).message,
            question(received=133).message,
        ]
        self.assertEqual([state.observe(m) for m in messages], [False, True, False, False, False])
        self.assertEqual(state.users["甲"].messages, 4)
        for number in range(257):
            state.observe(question(who=str(number)).message)
        self.assertEqual(len(state.users), 256)
        self.assertNotIn("甲", state.users)


class ScoringIntegrationTests(ReplyCase):
    async def test_same_text_different_delivery_ids_stay_separate_when_scored(self):
        self.ctx.plan = [send("一"), answer(), send("二"), answer()]
        for item in ("1", "2"):
            await self.run_event(Event("同一问题？", message_id=item))
        self.assertEqual(len(self.recent()), 2)
        second = payload(self.ctx.calls[2])
        candidates = second["本轮可选消息"]
        self.assertEqual(len(candidates), 1)
        self.assertIn("补充", candidates[0]["证据"])
        self.assertEqual(str(second["本会话原始小块"]).count("同一问题？"), 2)
        self.assertEqual(len(self.ctx.pairs), 2)
