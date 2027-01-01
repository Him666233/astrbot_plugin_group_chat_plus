"""只测试显式传入成品消息的私聊存储接口，不规定私聊事件或标签的组装方式。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.config_reader import load_plugin_config
from ..private_chat.cache_capture import PrivateChatMessageCache


_SESSION = "qq:FriendMessage:100"


class PrivateHistoryTests(unittest.IsolatedAsyncioTestCase):
    """通过真实临时仓储验证私聊适配器的输入边界和独立配置。"""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repository = CacheMessageRepository(root=self.root)
        config = load_plugin_config({
            "group_chat": {
                "messages_per_group": 1,
                "history": {"max_messages": 1, "trim_count": 1},
            },
            "private_chat": {
                "messages_per_group": 3,
                "history": {"max_messages": 3, "trim_count": 2},
            },
        })
        self.cache = PrivateChatMessageCache(config.private_chat, repository=self.repository)

    async def test_preserves_supplied_text_and_metadata(self) -> None:
        """标签仅作透传样本，存储模块不应改写前缀、顺序、空白或正文。"""

        text = "  [自定义甲]第一行\n第二行[自定义乙]  "
        receipt = await self.cache.capture_message(
            _SESSION, text=text, sender_id="100", platform_message_id="501",
            received_at=1788883200.5,
        )
        stored = self.repository.find_message(
            "private", _SESSION, receipt.block_id, receipt.message_id
        )
        self.assertEqual(stored.text, text)
        self.assertEqual(stored.sender_id, "100")
        self.assertEqual(stored.platform_message_id, "501")
        self.assertEqual(stored.received_at, 1788883200.5)

    async def test_previous_receipt_after_real_commit_is_unknown_without_replay(self) -> None:
        """同账号同会话的上一条回执也不能代替这次提交。后续真实重投仍应命中原位置。"""

        identity = {"sender_id": "100", "bot_id": "bot"}
        first = await self.cache.capture_message(
            _SESSION, text="前条", platform_message_id="501", **identity,
        )
        self.assertIsNotNone(first.evidence)
        append = self.repository.append
        committed = []

        def return_previous(*args, **kwargs):
            committed.append(append(*args, **kwargs))
            return first

        with patch.object(self.repository, "append", side_effect=return_previous) as write:
            result = await self.cache.capture_message(
                _SESSION, text="本条", platform_message_id="502", **identity,
            )
            write.assert_called_once()
        self.assertEqual(committed[0].sequence, 2)
        self.assertIsNone(result)
        self.assertEqual(self.repository.count("private", _SESSION), 2)
        again = await self.cache.capture_message(
            _SESSION, text="重投展示已变化", platform_message_id="502", **identity,
        )
        self.assertTrue(again.duplicate)
        self.assertEqual((again.block_id, again.message_id, again.sequence, again.removed_count),
                         (committed[0].block_id, committed[0].message_id, 2, 0))
        self.assertEqual(self.repository.count("private", _SESSION), 2)
        self.assertEqual(self.repository.find_message(
            "private", _SESSION, again.block_id, again.message_id,
        ).text, "本条")

    async def test_redelivery_missing_block_header_preserves_original_at_limit_one(self) -> None:
        """投递索引存在但原块损坏时，1/1 策略也不能清掉旧消息再以新序号写入。"""

        config = load_plugin_config({"private_chat": {
            "messages_per_group": 1, "history": {"max_messages": 1, "trim_count": 1},
        }})
        cache = PrivateChatMessageCache(config.private_chat, repository=self.repository)
        identity = {"sender_id": "100", "bot_id": "bot", "platform_message_id": "501"}
        original = await cache.capture_message(_SESSION, text="原始正文", **identity)
        path = self.repository.path_for("private", _SESSION)
        # 仅在测试临时库模拟外部编辑。原块缺失后按块查询不可用，直接核对消息行和投递索引。
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            deleted = db.execute("DELETE FROM blocks WHERE block_id=?", (original.block_id,))
            self.assertEqual(deleted.rowcount, 1)
        with patch.object(self.repository, "append", wraps=self.repository.append) as write:
            result = await cache.capture_message(_SESSION, text="重投新展示", **identity)
            write.assert_called_once()
        self.assertIsNone(result)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT last_seq,retained FROM history").fetchall(), [(1, 1)])
            self.assertEqual(db.execute("SELECT seq,text FROM messages").fetchall(), [(1, "原始正文")])
            self.assertEqual(db.execute("SELECT seq,native FROM history_deliveries").fetchall(), [(1, "501")])
            self.assertIsNone(db.execute("SELECT 1 FROM blocks").fetchone())

    async def test_rejects_incomplete_or_group_origin_without_creating_files(self) -> None:
        """即使调用方已提供发送者，也不能据此猜测缺失或不属于私聊的会话。"""

        for origin in ("", "100", "qq:FriendMessage:", "qq:GroupMessage:100"):
            with self.subTest(origin=origin):
                result = await self.cache.capture_message(origin, text="成品", sender_id="100")
                self.assertIsNone(result)
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_private_policy_only_trims_the_target_session(self) -> None:
        """两个实例中用户编号一致，写满其中一个不会改动另一个会话的记录。"""

        other = "qq2:FriendMessage:100"
        saved = await self.cache.capture_message(other, text="独立记录")
        receipts = [
            await self.cache.capture_message(_SESSION, text=f"消息{i}") for i in range(1, 5)
        ]
        self.assertEqual([r.removed_count for r in receipts], [0, 0, 0, 2])
        first, second = self.repository.list_blocks("private", _SESSION)
        self.assertEqual(first.block_id, receipts[0].block_id)
        self.assertEqual([(m.message_id, m.text) for m in first.messages], [("3", "消息3")])
        self.assertEqual([(m.message_id, m.text) for m in second.messages], [("1", "消息4")])
        untouched = self.repository.find_message("private", other, saved.block_id, saved.message_id)
        self.assertEqual(untouched.text, "独立记录")

    async def test_private_backlog_only_trims_one_batch_when_cleanup_resumes(self) -> None:
        """私聊从只追加恢复清理，积压再多也只按私聊策略删除两条。"""

        config = load_plugin_config({"private_chat": {
            "messages_per_group": 3, "history": {"max_messages": 3, "trim_count": 0},
        }})
        paused = PrivateChatMessageCache(config.private_chat, repository=self.repository)
        saved = [await paused.capture_message(_SESSION, text=str(i)) for i in range(7)]
        receipt = await self.cache.capture_message(_SESSION, text="恢复")
        self.assertEqual((receipt.sequence, receipt.removed_count), (8, 2))
        self.assertEqual(self.repository.count("private", _SESSION), 6)
        first = self.repository.find_block("private", _SESSION, saved[0].block_id)
        self.assertEqual([(m.message_id, m.text) for m in first.messages], [("3", "2")])
