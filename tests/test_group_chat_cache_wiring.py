"""以真实的群聊接收器、解析器和临时 SQLite 验证收集与回复的独立性。"""

from __future__ import annotations

import asyncio
from itertools import count
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from . import PLUGIN_PACKAGE
from ..common.models.config import GroupChatConfig, MessageHistoryConfig, PluginConfig
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.message_parsing_pipeline import parse_group_event

_UMO = "qq1:GroupMessage:123"
_EVENT_IDS = count(2000)
_REPLY = f"{PLUGIN_PACKAGE}.group_chat.pipeline.reply_pipeline.run_group_chat_reply"
_PARSE = f"{PLUGIN_PACKAGE}.group_chat.cache_capture.parse_group_event"


class _Event:
    """带官方 UMO 的群消息替身。"""

    def __init__(self, text="正文", session=_UMO, sender="甲", message_id=None):
        self.extras = {}
        self.unified_msg_origin = session
        self.text = text
        self.sender = sender
        self._has_send_oper = False
        self.message_obj = SimpleNamespace(
            message_id=str(next(_EVENT_IDS)) if message_id is None else message_id, timestamp=1700000000,
            message=[{"type": "text", "data": {"text": text}}] if text else [],
        )

    def set_extra(self, key, value):
        self.extras[key] = value

    def get_sender_id(self):
        return self.sender

    def get_self_id(self):
        return "bot1"

    def get_group_id(self):
        return "123"

    def get_platform_name(self):
        return "test"

    def get_messages(self):
        return self.message_obj.message

    def get_message_str(self):
        return self.text

    def is_private_chat(self):
        return False


class GroupChatHistoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = CacheMessageRepository(root=self.root)
        self.receiver = GroupChatReceiver(
            PluginConfig(group_chat=GroupChatConfig(messages_per_group=2)),
            logger=None, repository=self.repo,
        )
        self.reply = self.enterContext(patch(_REPLY, new_callable=AsyncMock))

    async def _receive(self, event):
        await self.receiver.handle_command_filter(event)
        await self.receiver.collect_history(event)
        return await self.receiver.handle_message(event)

    def _messages(self, session=_UMO):
        return [m for b in self.repo.list_blocks("group", session) for m in b.messages]

    async def test_each_event_parsed_and_archived_once(self):
        first, second = _Event("一", message_id="1001"), _Event("二", sender="乙")
        with patch(_PARSE, wraps=parse_group_event) as parse:
            result = await self._receive(first)
            self.assertEqual(parse.await_count, 1)
            self.assertEqual(self.repo.count("group", _UMO), 1)
            self.assertEqual(self._messages()[0].text, result.parsed_text)
            self.assertEqual(self.reply.await_args.args[0].unified_msg_origin, _UMO)
            self.assertNotIn("_chat_plus_message_cache_block", first.extras)
            await self._receive(second)
            self.assertEqual(parse.await_count, 2)
        self.assertEqual(first.extras["_chat_plus_history_block_id"],
                         second.extras["_chat_plus_message_cache_block"])
        self.assertEqual(second.extras["_chat_plus_history_message_id"], "2")
        self.assertEqual([m.sender_id for m in self._messages()], ["甲", "乙"])
        self.assertEqual(self._messages()[0].platform_message_id, "1001")
        self.assertEqual(self.reply.await_count, 2)

    async def test_invalid_native_ids_cannot_merge_distinct_events(self):
        """只有有效的原生消息 ID 才能用于跨事件去重，不能将异常类型字符串化。"""

        for value in (True, 1.5, {"id": 1}, ["same"]):
            for label in ("甲", "乙"):
                event = _Event(label, message_id=value)
                await self.receiver.collect_history(event)
                self.assertNotIn("_chat_plus_history_duplicate", event.extras)
        self.assertEqual([m.platform_message_id for m in self._messages()], [""] * 8)

    async def test_private_event_never_enters_group_pipeline(self):
        """即使直接误投带群号的私聊，全部三处群聊入口也应在解析和存储之前退出。"""

        event = _Event("/help", session="qq1:FriendMessage:123")
        event.is_private_chat = lambda: True
        with patch(_PARSE, wraps=parse_group_event) as parse:
            self.assertIsNone(await self._receive(event))
            parse.assert_not_awaited()
        self.reply.assert_not_awaited()
        self.assertEqual(event.extras, {})
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_high_priority_alone_records_command_and_never_replies(self):
        event = _Event("/help")
        await self.receiver.handle_command_filter(event)
        await self.receiver.collect_history(event)
        self.assertIn("/help", self._messages()[0].text)
        self.receiver._command_store.prune(10**12)
        self.assertIsNone(await self.receiver.handle_message(event))
        self.assertTrue(event.extras["_chat_plus_skipped_by_command_filter"])
        self.assertEqual(len(self._messages()), 1)
        self.reply.assert_not_awaited()

    async def test_already_handled_message_is_still_collected(self):
        event = _Event()
        event._has_send_oper = True
        self.assertIsNone(await self._receive(event))
        self.assertEqual(len(self._messages()), 1)
        self.reply.assert_not_awaited()

    async def test_allowlist_blacklist_and_empty_event(self):
        for config in (
            GroupChatConfig(enabled=False),
            GroupChatConfig(enabled_groups=("456",)),
            GroupChatConfig(enable_user_blacklist=True, blacklist_user_ids=("甲",)),
        ):
            self.receiver.update_config(PluginConfig(group_chat=config))
            await self._receive(_Event())
        self.receiver.update_config(PluginConfig())
        await self._receive(_Event(""))
        self.assertFalse(list(self.root.iterdir()))
        self.reply.assert_not_awaited()

    async def test_missing_or_private_umo_never_falls_back_to_group_id(self):
        for session in ("", "123", "qq:FriendMessage:123"):
            result = await self._receive(_Event(session=session))
            self.assertTrue(result.ready_for_reply)
        self.assertFalse(list(self.root.iterdir()))

    async def test_same_group_id_different_umo_isolated(self):
        sessions = (_UMO, "qq2:GroupMessage:123", "qq1:GroupMessage:42_123")
        for session in sessions:
            await self._receive(_Event(session, session))
        self.assertEqual(len(list(self.root.glob("group/*.sqlite3"))), 3)
        for session in sessions:
            self.assertEqual(len(self._messages(session)), 1)
            self.assertIn(session, self._messages(session)[0].text)

    async def test_refresh_retention_without_block_size_change(self):
        for text in ("a", "b", "c", "d"):
            await self._receive(_Event(text))
        config = GroupChatConfig(messages_per_group=2, history=MessageHistoryConfig(2, 1))
        self.receiver.update_config(PluginConfig(group_chat=config))
        # 下调阈值后仍然每次只删 1 条。两路回调共享写入结果，重投也不再清理。
        await self._receive(_Event("e", message_id="repeat"))
        await self._receive(_Event("e", message_id="repeat"))
        self.assertEqual([m.sequence for m in self._messages()], [2, 3, 4, 5])
        # 显式改为每次删 2 条，积压才随新增逐步消化，保留原序号。
        config = GroupChatConfig(messages_per_group=2, history=MessageHistoryConfig(2, 2))
        self.receiver.update_config(PluginConfig(group_chat=config))
        await self._receive(_Event("f"))
        self.assertEqual([m.sequence for m in self._messages()], [4, 5, 6])
        await self._receive(_Event("g"))
        self.assertEqual([m.sequence for m in self._messages()], [6, 7])

    async def test_write_failure_does_not_affect_reply_or_duplicate_parsing(self):
        with patch.object(self.repo, "append", side_effect=OSError("磁盘满")) as write:
            event = _Event()
            result = await self._receive(event)
            write.assert_called_once()
        self.assertNotIn("_chat_plus_history_block_id", event.extras)
        self.assertTrue(result.ready_for_reply)
        self.reply.assert_awaited_once()

    async def test_parse_failure_does_not_retry_or_record(self):
        with patch(_PARSE, side_effect=ValueError("模拟解析失败")) as parse:
            result = await self._receive(_Event())
            parse.assert_awaited_once()
        self.assertEqual(result.stop_reason, "message_parsing_failed")
        self.assertEqual(len(self._messages()), 0)
        self.reply.assert_not_awaited()

    async def test_same_session_slow_parse_preserves_arrival_order(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(event, **kwargs):
            if event.text == "慢消息":
                started.set()
                await release.wait()
            return await parse_group_event(event, **kwargs)

        with patch(_PARSE, side_effect=slow):
            first = asyncio.create_task(self.receiver.collect_history(_Event("慢消息")))
            await asyncio.wait_for(started.wait(), 2)
            second = asyncio.create_task(self.receiver.collect_history(_Event("快消息")))
            other = _Event("其他群", "qq2:GroupMessage:321")
            other.get_group_id = lambda: "321"
            try:
                await asyncio.wait_for(self.receiver.collect_history(other), 3)
                self.assertFalse(second.done())
            finally:
                release.set()
                await asyncio.gather(first, second)
        self.assertIn("慢消息", self._messages()[0].text)

    async def test_completed_event_never_queues_behind_later_event(self):
        from ..common.utils.history_session import history_lock

        event = _Event()
        await self.receiver.collect_history(event)
        async with history_lock("group", _UMO):
            result = await asyncio.wait_for(self.receiver.handle_message(event), timeout=2)
        self.assertTrue(result.ready_for_reply)

    async def test_config_change_during_parse_rechecks_admission(self):
        for config in (
            GroupChatConfig(enabled=False),
            GroupChatConfig(enabled_groups=("456",)),
            GroupChatConfig(enable_user_blacklist=True, blacklist_user_ids=("甲",)),
        ):
            self.receiver.update_config(PluginConfig())

            async def changed(event, **kwargs):
                parsed = await parse_group_event(event, **kwargs)
                self.receiver.update_config(PluginConfig(group_chat=config))
                return parsed

            with patch(_PARSE, side_effect=changed):
                await self.receiver.collect_history(_Event())
        self.assertEqual(self._messages(), [])

    async def test_new_retention_applies_after_slow_parse(self):
        self.receiver.update_config(PluginConfig(group_chat=GroupChatConfig(
            history=MessageHistoryConfig(1, 1),
        )))
        await self.receiver.collect_history(_Event("仍须保留"))

        async def changed(event, **kwargs):
            parsed = await parse_group_event(event, **kwargs)
            self.receiver.update_config(PluginConfig())
            return parsed

        with patch(_PARSE, side_effect=changed):
            await self.receiver.collect_history(_Event("新消息"))
        self.assertEqual(len(self._messages()), 2)

    async def test_changed_session_during_parse_is_not_persisted(self):
        async def changed(event, **kwargs):
            parsed = await parse_group_event(event, **kwargs)
            event.unified_msg_origin = "qq2:GroupMessage:123"
            return parsed

        with patch(_PARSE, side_effect=changed):
            await self.receiver.collect_history(_Event())
        self.assertFalse(list(self.root.iterdir()))

    async def test_low_only_fallback_and_unreadable_extras(self):
        event = _Event()
        event.set_extra = None
        result = await self.receiver.handle_message(event)
        self.assertEqual(self._messages()[0].text, result.parsed_text)
        self.reply.assert_awaited_once()
