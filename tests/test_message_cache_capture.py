"""公共入口的逐条写入、错误隔离与文件路由测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ..common.models.config import MessageHistoryConfig
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.cache_message_capture import CacheMessageCapture

_GROUP = "qq:GroupMessage:123"
_PRIVATE = "qq:FriendMessage:123"


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    """使用独立临时数据根，不依赖 AstrBot 账号或安装位置。"""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = CacheMessageRepository(root=self.root)
        self.group = self._capture("group")

    def _capture(self, scope: str) -> CacheMessageCapture:
        return CacheMessageCapture(
            scope=scope, messages_per_group=2, history=MessageHistoryConfig(4, 2),
            repository=self.repo,
        )

    async def test_first_message_is_durable_and_restart_continues_the_block(self):
        one = await self.group.capture(_GROUP, text="第一条")
        self.assertFalse(one.block_complete)
        fresh_repo = CacheMessageRepository(root=self.root)
        self.assertEqual(fresh_repo.count("group", _GROUP), 1)
        two = await self._capture("group").capture(_GROUP, text="第二条")
        self.assertEqual(one.block_id, two.block_id)
        self.assertTrue(two.block_complete)
        self.assertEqual([one.message_id, two.message_id], ["1", "2"])

    async def test_metadata_and_text_round_trip(self):
        text = "  [发送者: Alice(ID:1)]: 你好\n第二行: 带冒号  "
        item = await self.group.capture(
            _GROUP, text=text, sender_id="甲", platform_message_id="42", received_at=1761876000,
        )
        stored = self.repo.find_message("group", _GROUP, item.block_id, item.message_id)
        self.assertEqual(stored.text, text)
        self.assertEqual((stored.sender_id, stored.platform_message_id), ("甲", "42"))
        self.assertEqual(stored.received_at, 1761876000)
        self.assertTrue(item.block_id.startswith("blk-1761876000000-"))

    async def test_group_and_private_store_in_different_files(self):
        await self.group.capture(_GROUP, text="群消息")
        await self._capture("private").capture(_PRIVATE, text="私聊 1")
        self.assertEqual(len(list(self.root.glob("*/*.sqlite3"))), 2)
        self.assertEqual(self.repo.list_blocks("private", _PRIVATE)[0].messages[0].text, "私聊 1")

    async def test_receipt_contains_removed_count_and_stable_sequence(self):
        receipts = [await self.group.capture(_GROUP, text=str(i)) for i in range(5)]
        self.assertEqual([item.removed_count for item in receipts], [0, 0, 0, 0, 2])
        self.assertEqual(receipts[-1].sequence, 5)
        self.assertEqual(self.repo.count("group", _GROUP), 3)

    async def test_invalid_session_keys_never_open_storage(self):
        for value in ("", "123", 123, None, _PRIVATE, "qq:GroupMessage:"):
            self.assertIsNone(await self.group.capture(value, text="不应保存"))
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_invalid_text_does_not_trigger_removal(self):
        for i in range(4):
            await self.group.capture(_GROUP, text=str(i))
        self.assertIsNone(await self.group.capture(_GROUP, text=" \t\n"))
        self.assertEqual(self.repo.count("group", _GROUP), 4)

    async def test_repository_failure_is_isolated(self):
        with patch.object(self.repo, "append", side_effect=OSError("模拟磁盘写入失败")):
            self.assertIsNone(await self.group.capture(_GROUP, text="一条"))
        self.assertFalse(self.repo.path_for("group", _GROUP).exists())

    async def test_nonfinite_clock_is_not_persisted(self):
        for value in (float("nan"), float("inf"), 10**500):
            item = await self.group.capture(_GROUP, text="一条", received_at=value)
            message = self.repo.find_message("group", _GROUP, item.block_id, item.message_id)
            self.assertEqual(message.received_at, 0.0)

    async def test_blocking_io_runs_off_event_loop(self):
        calls = []
        original = self.repo.append

        def observe(*args, **kwargs):
            calls.append(threading.get_ident())
            return original(*args, **kwargs)

        with patch.object(self.repo, "append", side_effect=observe):
            await self.group.capture(_GROUP, text="一条")
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0], threading.get_ident())

    async def test_cancellation_not_swallowed(self):
        with patch.object(self.repo, "append", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.group.capture(_GROUP, text="取消")
