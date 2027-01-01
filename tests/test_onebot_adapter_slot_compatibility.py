"""验证 AstrBot 4.30.4 的 aiocqhttp 转换规则与 OneBot 缺失槽位恢复。

用公开 Plain 组件或离线替身模拟适配器的输出，同时保留原始消息段。
只允许补回唯一可定位的 At/File，不改写已有正文，也不把被忽略的段放回消息链。
"""

from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from .astrbot_stub import Plain

# isort: split
# 先准备公开组件替身，避免组件归一化模块首次导入时找不到 Plain。
from ..common.models.config import PluginConfig
from ..common.parsers import onebot_message_reconciler
from ..common.parsers.onebot_message_reconciler import recover_onebot_message_chain
from ..group_chat.entry import GroupChatReceiver
from .onebot_event_stub import OneBotMessageEvent as _Event
from .onebot_event_stub import text_segment as _text


class OneBotAdapterSlotCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    """同时检查补槽函数和空消息守卫，防止适配器转换影响正常消息接收。"""

    def setUp(self) -> None:
        """每项测试独立构造原始消息段，避免共享可变字典。"""

        self.enterContext(patch.object(onebot_message_reconciler, "core_version", return_value="4.30.4"))
        self.at = {"type": "at", "data": {"qq": "222"}}
        self.file = {"type": "file", "data": {"file_id": "lost", "name": "note.txt"}}
        self.mface = {"type": "mface", "data": {"summary": "表情"}}
        self.keyboard = {"type": "inline_keyboard", "data": {"rows": []}}

    def test_markdown_preserves_each_plain_and_surrounding_spaces(self):
        """相邻 Markdown 各自转为 Plain，保留空白，且不与普通文本合并。"""
        raw = [
            _text(" left"),
            _text("! "),
            {"type": "markdown", "data": {"markdown": " **A** ", "content": "备用"}},
            {"type": "markdown", "data": {"content": " B "}},
            {"type": "markdown", "data": {"markdown": "", "content": " C "}},
            _text(" right "),
            self.at,
        ]
        wrapped = [Plain(text=s) for s in ("left!", " **A** ", " B ", " C ", "right")]
        original = copy.deepcopy(raw)
        before = list(wrapped)
        result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))

        self.assertEqual(result, [*before, self.at])
        self.assertEqual(raw, original)
        self.assertEqual(wrapped, before)
        self.assertEqual([s.text for s in wrapped], ["left!", " **A** ", " B ", " C ", "right"])
        for index, segment in enumerate(before):
            self.assertIs(result[index], segment)

    def test_ignored_segments_separate_text_runs_without_being_reinserted(self):
        """忽略的表情和键盘仍分隔相邻文本，缺失的 At 和文件按原位补回。"""
        for ignored in (self.mface, self.keyboard):
            with self.subTest(kind=ignored["type"]):
                raw = [self.at, _text(" a "), ignored, _text(" b "), self.file]
                wrapped = [Plain(text="a"), Plain(text="b")]
                original = copy.deepcopy(raw)
                result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
                self.assertEqual(result, [self.at, wrapped[0], wrapped[1], self.file])
                self.assertIs(result[1], wrapped[0])
                self.assertIs(result[2], wrapped[1])
                self.assertEqual(raw, original)
                self.assertEqual(len(wrapped), 2)

    async def test_empty_guard_accepts_lost_at_or_file_among_ignored_segments(self):
        """包装链为空时，只有存在真实可补回内容才允许继续解析。"""
        receiver = GroupChatReceiver(PluginConfig(), logger=None)
        for lost, expected in ((self.at, "[At:222|"), (self.file, "note.txt")):
            with self.subTest(kind=lost["type"]):
                event = _Event([self.mface, lost, self.keyboard], [])
                result = await receiver.handle_message(event)
                self.assertIsNotNone(result)
                self.assertTrue(result.ready_for_reply)
                self.assertIn(expected, result.parsed_text)
                self.assertEqual(event.get_messages(), [])
        self.assertIsNone(await receiver.handle_message(_Event([self.mface, self.keyboard], [])))

    def test_unmatched_markdown_or_other_segments_do_not_restore(self):
        """改文、去空白、缺少正文或跳过未知段时，不能推断丢失的 At。"""
        markdown = {"type": "markdown", "data": {"markdown": " A ", "content": "B"}}
        for raw, wrapped in (
            ([markdown, self.at], [Plain(text="B")]),
            ([markdown, self.at], [{"type": "markdown", "data": {"content": "edited"}}]),
            ([markdown, self.at], [Plain(text="A")]),
            ([markdown, self.at], []),
            ([markdown, {"type": "unknown", "data": {}}, self.at], [Plain(text=" A ")]),
            ([_text("a"), self.keyboard, _text("b"), self.at], [Plain(text="ab")]),
        ):
            with self.subTest(raw=raw, wrapped=wrapped):
                result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
                self.assertIs(result, wrapped)

    def test_raw_plain_uses_individual_components_like_the_adapter(self):
        """原始 plain 走组件构造分支，保留空白和位置，只有 text 会按组拼接。"""
        raw = [
            {"type": "plain", "data": {"text": " X "}},
            {"type": "plain", "data": {"text": "Y"}},
            self.at,
        ]
        wrapped = [Plain(text=" X "), Plain(text="Y")]
        result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertEqual(result, [*wrapped, self.at])
        edited = [Plain(text="X Y")]
        self.assertIs(recover_onebot_message_chain(edited, event=_Event(raw, edited)), edited)

    def test_explicitly_retained_components_stay_in_place(self):
        """兼容直接保留原类型的包装链，已存在的对象不能按新版默认转换规则丢掉。"""
        for retained in (self.mface, self.keyboard, {"type": "markdown", "data": {"content": "A"}}):
            with self.subTest(kind=retained["type"]):
                raw = [retained, self.at]
                wrapped = [copy.deepcopy(retained)]
                result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
                self.assertEqual(result, raw)
                self.assertIs(result[0], wrapped[0])

    def test_empty_markdown_requires_an_empty_plain_slot(self):
        """空 Markdown 会产生空 Plain，只有该位置也匹配时才能补回文件。"""
        raw = [{"type": "markdown", "data": {}}, self.file]
        wrapped = [Plain(text="")]
        result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertEqual(result, [wrapped[0], self.file])
        self.assertIs(result[0], wrapped[0])
        missing = []
        self.assertIs(recover_onebot_message_chain(missing, event=_Event(raw, missing)), missing)

    def test_non_text_markdown_does_not_match_coerced_text(self):
        """不能把非字符串字段强转为文本来制造匹配。"""
        for field in ("markdown", "content"):
            with self.subTest(field=field):
                raw = [{"type": "markdown", "data": {field: 123}}, self.at]
                wrapped = [Plain(text="123")]
                result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
                self.assertIs(result, wrapped)

    def test_ignored_segments_count_towards_raw_limit(self):
        """512 段上限在忽略表情之前检查，空包装链不能绕过原始长度限制。"""
        raw = [self.mface] * 511 + [self.at]
        wrapped = []
        self.assertEqual(recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped)), [self.at])
        over_limit = _Event([self.keyboard, *raw], wrapped)
        self.assertIs(recover_onebot_message_chain(wrapped, event=over_limit), wrapped)

    def test_ignored_segment_does_not_resolve_duplicate_target_ambiguity(self):
        """忽略表情后两个相同目标都能匹配已有 At，不能猜测缺失位置。"""
        raw = [self.at, self.mface, copy.deepcopy(self.at), self.file]
        wrapped = [{"type": "at", "data": {"qq": "222", "name": "Bob"}}]
        result = recover_onebot_message_chain(wrapped, event=_Event(raw, wrapped))
        self.assertIs(result, wrapped)
