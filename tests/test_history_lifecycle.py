"""用实际 SQLite 事务和可控的线程等待复现配置切换、取消和重载。"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ..common.models.config import GroupChatConfig, MessageHistoryConfig, PluginConfig, PrivateChatConfig
from ..common.storage import cache_message_repository
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.message_parsing_pipeline import parse_group_event
from ..private_chat.cache_capture import PrivateChatMessageCache
from .test_group_chat_cache_wiring import _Event, _PARSE, _UMO


def _config(limit=1, trim=1, enabled=True):
    """提供会立即触发淘汰的小上限。"""

    return PluginConfig(group_chat=GroupChatConfig(
        enabled=enabled, history=MessageHistoryConfig(limit, trim),
    ))


class PausedWriter(CacheMessageRepository):
    """只阻塞指定消息，允许其他会话真正落盘。"""

    def __init__(self, root):
        super().__init__(root)
        self.started = threading.Event()
        self.release = threading.Event()
        self.later = threading.Event()

    def append(self, *args, **kwargs):
        if kwargs["platform_message_id"] == "A":
            self.started.set()
            if not self.release.wait(5):
                raise TimeoutError("测试未放行写入")
        if kwargs["platform_message_id"] == "B":
            self.later.set()
        return super().append(*args, **kwargs)


class HistoryLifecycleTests(unittest.IsolatedAsyncioTestCase):
    """同步点由事件控制，避免依靠磁盘写入速度决定测试顺序。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = PausedWriter(self.root)
        self.addCleanup(self.repo.release.set)
        self.receiver = GroupChatReceiver(_config(), None, self.repo)

    def ids(self):
        return [m.platform_message_id for b in self.repo.list_blocks("group", _UMO)
                for m in b.messages]

    async def collect(self, tag):
        await self.receiver.collect_history(_Event(tag, message_id=tag))

    async def pending_write(self):
        task = asyncio.create_task(self.collect("A"))
        self.assertTrue(await asyncio.to_thread(self.repo.started.wait, 2))
        return task

    async def test_double_cancel_does_not_release_order_before_sql_finishes(self):
        first = await self.pending_write()
        try:
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            second = asyncio.create_task(self.collect("B"))
            # 不同 UMO 仍能使用各自工作线程，B 必须排在 A 后面。
            other = _Event("other", session="qq2:GroupMessage:123", message_id="other")
            await asyncio.wait_for(self.receiver.collect_history(other), 2)
            self.assertIn("_chat_plus_history_block_id", other.extras)
            self.assertFalse(self.repo.later.is_set())
            self.assertFalse(first.done())
        finally:
            self.repo.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await second
        self.assertEqual(self.ids(), ["B"])
        self.assertEqual(self.repo.list_blocks("group", _UMO)[0].messages[0].sequence, 2)

    async def test_cancelled_callback_cannot_replay_after_newer_message_evicted_it(self):
        event = _Event("first", message_id="A")
        with patch(_PARSE, wraps=parse_group_event) as parse:
            first = asyncio.create_task(self.receiver.collect_history(event))
            self.assertTrue(await asyncio.to_thread(self.repo.started.wait, 2))
            first.cancel()
            self.repo.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertEqual(self.ids(), ["A"])
            await self.collect("B")
            await self.receiver.handle_message(event)
            self.assertEqual(self.ids(), ["B"])
            self.assertEqual(parse.await_count, 2)

    async def test_mutated_event_cannot_reenter_via_another_session_lock(self):
        event = _Event("original", message_id="A")
        first = asyncio.create_task(self.receiver.collect_history(event))
        self.assertTrue(await asyncio.to_thread(self.repo.started.wait, 2))
        try:
            event.unified_msg_origin = "qq2:GroupMessage:123"
            await asyncio.wait_for(self.receiver.collect_history(event), 1)
        finally:
            self.repo.release.set()
            await first
        self.assertEqual(self.ids(), ["A"])
        self.assertEqual(self.repo.count("group", event.unified_msg_origin), 0)

    async def test_pending_write_rechecks_policy_after_thread_pool_wait(self):
        await self.collect("P")
        first = await self.pending_write()
        self.receiver.update_config(_config(10, 1))
        self.repo.release.set()
        await first
        self.assertEqual(self.ids(), ["P", "A"])

    async def test_change_to_zero_during_sql_rolls_back_before_retry(self):
        await self.collect("P")
        started = threading.Event()
        release = threading.Event()
        original = cache_message_repository.append_message

        def pause_after_sql(*args, **kwargs):
            result = original(*args, **kwargs)
            started.set()
            if not release.wait(5):
                raise TimeoutError("没有恢复事务")
            return result

        with patch.object(cache_message_repository, "append_message", side_effect=pause_after_sql):
            first = asyncio.create_task(self.collect("C"))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.receiver.update_config(_config(1, 0))
            finally:
                release.set()
            await first
        self.assertEqual(self.ids(), ["P", "C"])

    async def test_disable_rescinds_uncommitted_write_and_retains_old_records(self):
        await self.collect("P")
        first = await self.pending_write()
        self.receiver.update_config(_config(enabled=False))
        self.repo.release.set()
        await first
        self.assertEqual(self.ids(), ["P"])

    async def test_close_waits_for_worker_and_rejects_new_and_queued_events(self):
        await self.collect("P")
        first = await self.pending_write()
        second = asyncio.create_task(self.collect("B"))
        closing = asyncio.create_task(self.receiver.close())
        try:
            await asyncio.sleep(0)
            self.assertFalse(closing.done())
        finally:
            self.repo.release.set()
        await asyncio.gather(first, second, closing)
        self.receiver.update_config(_config())
        await self.collect("C")
        self.assertFalse(self.repo.later.is_set())
        self.assertEqual(self.ids(), ["P"])

    async def test_new_instance_cannot_be_trimmed_by_retired_parser(self):
        await self.collect("P")
        started, release = asyncio.Event(), asyncio.Event()

        async def pause(event, **kwargs):
            if event.text == "slow":
                started.set()
                await release.wait()
            return await parse_group_event(event, **kwargs)

        with patch(_PARSE, side_effect=pause):
            old = asyncio.create_task(self.collect("slow"))
            await asyncio.wait_for(started.wait(), 2)
            await self.receiver.close()
            fresh = GroupChatReceiver(_config(10, 1), None, self.repo)
            release.set()
            await asyncio.gather(old, fresh.collect_history(_Event("new", message_id="new")))
        self.assertEqual(self.ids(), ["P", "new"])

    async def test_private_storage_calls_share_order_without_a_receiver(self):
        cfg = PrivateChatConfig(history=MessageHistoryConfig(1, 1))
        session = "qq1:FriendMessage:123"

        async def save(tag):
            cache = PrivateChatMessageCache(cfg, repository=self.repo)
            return await cache.capture_message(session, text=tag, platform_message_id=tag)

        first = asyncio.create_task(save("A"))
        self.assertTrue(await asyncio.to_thread(self.repo.started.wait, 2))
        second = asyncio.create_task(save("B"))
        try:
            await self.collect("same number in group")
            self.assertFalse(self.repo.later.is_set())
        finally:
            self.repo.release.set()
        a, b = await asyncio.gather(first, second)
        self.assertEqual((a.sequence, b.sequence), (1, 2))
        self.assertEqual(self.repo.list_blocks("private", session)[0].messages[0].text, "B")
        self.assertEqual(self.ids(), ["same number in group"])

    async def test_different_group_borrowing_umo_cannot_trigger_cleanup(self):
        await self.collect("P")
        bad = _Event("bad", message_id="bad")
        bad.get_platform_name = lambda: "aiocqhttp"
        bad.get_platform_id = lambda: "qq1"
        bad.get_group_id = lambda: "456"
        bad.get_session_id = lambda: "123"
        bad.message_obj.group_id = "456"
        bad.message_obj.raw_message = {"group_id": 456}
        await self.receiver.collect_history(bad)
        self.assertEqual(self.ids(), ["P"])
        self.assertNotIn("_chat_plus_history_block_id", bad.extras)
        # 自定义会话无法从 UMO 反推群号，故需库内已绑定的群号独立拒绝冲突。
        bad.get_platform_name = lambda: "other"
        await self.receiver.collect_history(bad)
        self.assertEqual(self.ids(), ["P"])

    async def test_redelivered_group_event_reuses_original_address(self):
        first = _Event("original", message_id="77")
        again = _Event("updated nickname", message_id="77")
        await self.receiver.collect_history(first)
        await self.receiver.collect_history(again)
        self.assertTrue(again.extras["_chat_plus_history_duplicate"])
        for key in ("_chat_plus_history_block_id", "_chat_plus_history_message_id"):
            self.assertEqual(first.extras[key], again.extras[key])
        self.assertEqual(self.ids(), ["77"])
