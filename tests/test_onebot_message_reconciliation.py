"""验证 OneBot 原始链中的 At/File 丢槽恢复，以及改文、STT、异常和平台边界。

只有原始链与当前包装链存在唯一可解释的顺序对齐时才补回遗漏槽位；
已有包装组件保持原对象，两个来源均不改写，存在歧义时直接保留现有包装链。
"""

from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from . import astrbot_stub

# isort: split
# 组件归一化在导入时解析公开类型，替身必须先装好。
from ..common.models.config import GroupChatConfig, MessageParsingConfig, PluginConfig
from ..common.parsers import onebot_message_reconciler
from ..common.parsers.current_message_orchestrator import parse_current_message
from ..common.parsers.onebot_message_reconciler import recover_onebot_message_chain
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.trigger_detector import top_level
from .onebot_event_stub import OneBotMessageEvent as _Event
from .onebot_event_stub import text_segment as _text


class CurrentOneBotTests(unittest.TestCase):
    """新版的昵称缺失不会再导致点名丢失，合法文件缺口仍可恢复。"""

    def test_removed_mention_stays_removed_in_new_or_unverified_host(self):
        chain = [astrbot_stub.Plain(text="提问")]
        event = _Event([{"type": "at", "data": {"qq": "999"}}, _text("提问")], chain)
        for version in ("4.30.5", "4.31.0", None):
            with self.subTest(version=version), patch.object(
                onebot_message_reconciler, "core_version", return_value=version
            ):
                self.assertIs(recover_onebot_message_chain(chain, event=event), chain)
                self.assertEqual(top_level(event, "999"), ("提问", False, False, False))

    def test_retained_mention_is_not_rebuilt_when_a_file_is_missing(self):
        mention = {"type": "at", "data": {"qq": "999", "name": ""}}
        file = {"type": "file", "data": {"file_id": "note"}}
        raw = [{"type": "at", "data": {"qq": 999}}, file, _text("文字")]
        chain = [mention, astrbot_stub.Plain(text="文字")]
        event = _Event(raw, chain)
        with patch.object(onebot_message_reconciler, "core_version", return_value="4.30.5"):
            result = recover_onebot_message_chain(chain, event=event)
            self.assertEqual(result, [mention, file, chain[1]])
            self.assertIs(result[0], mention)
            self.assertEqual(top_level(event, "999"), ("文字", True, False, False))
            self.assertEqual(len(chain), 2)


class OneBotMessageReconciliationTests(unittest.IsolatedAsyncioTestCase):
    """从单独恢复函数和真实接收入口两处锁定丢槽补全的可用性与保守边界。"""

    def setUp(self):
        """此组专测旧适配器丢槽恢复，独立于测试机上实际安装的版本。"""

        self.enterContext(patch.object(onebot_message_reconciler, "core_version", return_value="4.30.4"))

    async def test_lost_at_and_file_return_in_place_without_mutating_sources(self):
        """At 与文件按原始顺序补回，保留已有正文对象，并验证最终可读输出及来源不变。"""
        raw = [
            _text("before "),
            {"type": "at", "data": {"qq": "222"}},
            _text(" after"),
            {"type": "file", "data": {"file_id": "lost-file", "name": "note.txt"}},
        ]
        wrapped = [_text("before"), _text("after")]
        event = _Event(raw, wrapped)
        original = copy.deepcopy((raw, wrapped))
        recovered = recover_onebot_message_chain(wrapped, event=event)
        self.assertEqual([slot["type"] for slot in recovered], ["text", "at", "text", "file"])
        self.assertIs(recovered[0], wrapped[0])
        self.assertIs(recovered[2], wrapped[1])
        parsed = await parse_current_message(wrapped, event=event)
        self.assertIn("[At:222|", parsed.body_text)
        self.assertIn("note.txt", parsed.body_text)
        self.assertEqual((raw, wrapped), original)

    async def test_pure_lost_at_is_not_dropped_by_empty_guard(self):
        """包装链为空但 raw 仅有可恢复 At 时，接收器空消息守卫不得提前丢弃事件。"""
        event = _Event([{"type": "at", "data": {"qq": "222"}}], [])
        receiver = GroupChatReceiver(
            PluginConfig(group_chat=GroupChatConfig(message_parsing=MessageParsingConfig(
                include_sender=False, include_timestamp=False,
            ))),
            logger=None,
        )
        result = await receiver.handle_message(event)
        self.assertIsNotNone(result)
        self.assertTrue(result.ready_for_reply)
        self.assertIn("[At:222|", result.parsed_text)

    def test_retained_at_is_matched_by_target_not_occurrence(self):
        """通过目标 ID 匹配已保留的 At，不能把第二个不同目标误配为第一个槽位。"""
        raw = [
            {"type": "at", "data": {"qq": "222"}},
            {"type": "at", "data": {"qq": "333"}},
        ]
        wrapped = [{"type": "at", "data": {"qq": "333", "name": "Bob"}}]
        actual = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertEqual([s["data"]["qq"] for s in actual], ["222", "333"])
        self.assertIs(actual[1], wrapped[0])

    def test_stt_and_changed_text_keep_wrapped_chain(self):
        """音频转文本或上游改文导致正文无法对齐时，放弃恢复，保留当前处理结果。"""
        at = {"type": "at", "data": {"qq": "222"}}
        for raw, wrapped in (
            ([{"type": "record", "data": {"file": "audio.amr"}}, at], [_text("speech")]),
            ([_text("original"), at], [_text("edited")]),
        ):
            with self.subTest(raw=raw):
                self.assertIs(recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped)), wrapped)

    def test_adjacent_raw_text_is_compared_like_the_adapter(self):
        """相邻原始文本先按适配器规则合并和去首尾空白，再用于唯一对齐判断。"""
        raw = [_text(" a"), _text("b "), {"type": "at", "data": {"qq": "222"}}]
        wrapped = [_text("ab")]
        self.assertEqual(len(recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))), 2)

    def test_notice_other_platform_conflict_and_limits_do_not_restore(self):
        """通知、其他平台、账号冲突、超 512 槽位、未知类型或无效目标都不能触发补槽。"""
        raw = [{"type": "at", "data": {"qq": "222"}}]
        for case in ("notice", "platform", "identity", "limit", "unknown", "bad-id"):
            event = _Event(copy.deepcopy(raw), [])
            if case == "notice":
                event.message_obj.raw_message["post_type"] = "notice"
            elif case == "platform":
                event.get_platform_name = lambda: "telegram"
            elif case == "identity":
                event.message_obj.raw_message["self_id"] = "other"
            elif case == "limit":
                event.message_obj.raw_message["message"] = raw * 513
            elif case == "unknown":
                event.message_obj.raw_message["message"] = [{"type": "poke", "data": {"id": "222"}}]
            else:
                event.message_obj.raw_message["message"][0]["data"]["qq"] = "not-an-id"
            with self.subTest(case=case):
                self.assertIs(recover_onebot_message_chain(event.get_messages(), event=event), event.get_messages())

    def test_existing_file_matches_its_own_reference(self):
        """原始链包含不同文件时，只补缺失文件，保留已有文件对象和其附加 URL。"""
        raw = [
            {"type": "file", "data": {"name": "lost.txt"}},
            {"type": "file", "data": {"name": "kept.txt"}},
        ]
        wrapped = [{"type": "file", "data": {"name": "kept.txt", "url": "https://example.test/kept"}}]
        actual = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertEqual([s["data"]["name"] for s in actual], ["lost.txt", "kept.txt"])
        self.assertIs(actual[1], wrapped[0])

    def test_same_name_files_with_distinct_ids_or_urls_are_not_duplicated(self):
        """同名文件以可比较的 file_id 或 URL 区分，不能只按名称匹配造成重复补入。"""
        for key in ("file_id", "url"):
            raw = [
                {"type": "file", "data": {"name": "report.txt", key: "lost-A"}},
                {"type": "file", "data": {"name": "report.txt", key: "kept-B"}},
            ]
            wrapped = [copy.deepcopy(raw[1])]
            with self.subTest(key=key):
                actual = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
                self.assertEqual(actual, raw)
                self.assertIs(actual[1], wrapped[0])

    def test_ambiguous_same_name_or_same_target_keeps_wrapped_chain(self):
        """同名文件缺少共同引用依据或重复 At 存在多种对齐时，整次恢复保持原链。"""
        for raw, wrapped in (
            ([
                {"type": "file", "data": {"name": "report.txt", "file_id": "lost-A"}},
                {"type": "file", "data": {"name": "report.txt", "url": "kept-B"}},
             ], [{"type": "file", "data": {"name": "report.txt", "url": "kept-B"}}]),
            ([{"type": "at", "data": {"qq": "222"}}] * 2,
             [{"type": "at", "data": {"qq": "222", "name": "Name"}}]),
        ):
            with self.subTest(raw=raw):
                self.assertIs(recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped)), wrapped)

    def test_later_anchor_resolves_repeated_target_alignment(self):
        """重复目标并非一律拒绝：后续正文锚点使全链对齐唯一时，仍能补回正确 At。"""
        raw = [
            {"type": "at", "data": {"qq": "222"}},
            _text("anchor"),
            {"type": "at", "data": {"qq": "222"}},
        ]
        wrapped = [_text("anchor"), {"type": "at", "data": {"qq": "222", "name": "Name"}}]
        actual = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertEqual(len(actual), 3)
        self.assertEqual(actual[0], raw[0])
        self.assertIs(actual[1], wrapped[0])
        self.assertIs(actual[2], wrapped[1])

    def test_unreadable_container_does_not_escape_optional_recovery(self):
        """连容器长度都不可读时，可选补槽层应返回原输入，不能把异常抛给主解析链。"""
        class BrokenLength(list):
            def __len__(self):
                raise RuntimeError("container length unavailable")

        chain = BrokenLength([_text("kept")])
        self.assertIs(recover_onebot_message_chain(chain, event=_Event([], chain)), chain)
