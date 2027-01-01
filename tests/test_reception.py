"""先记录接收依据，再提交历史。通过临时库、真实管线和异常替身检查交接边界。"""

import asyncio
from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from io import StringIO
import logging
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import GroupChatConfig, MessageHistoryConfig, PluginConfig, RuntimeConfig
from ..common.models.memory_block import MemoryBlockKey
from ..common.models.memory_message import MemorySource
from ..common.utils.memory_slot import memory_slot
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.storage.history_revision import HistoryPolicyChanged
from ..common.utils import logging as plugin_log
from ..common.utils.reception import capture_reception, matches_reception
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.memory_message import group_memory_message
from ..group_chat.pipeline.message_parsing_pipeline import parse_group_event
from . import PLUGIN_PACKAGE
from .test_group_chat_cache_wiring import _Event, _PARSE, _REPLY, _UMO


class ReceptionTests(unittest.TestCase):
    def test_common_proof_binds_source_content_and_arrival(self):
        source = MemorySource("private", "qq:FriendMessage:42", "bot")
        fields = dict(sender_id="甲", platform_message_id="", text=" 正文\n")
        original = capture_reception(source, **fields, received_at=1.0, arrival_sequence=2, parse_revision=3)
        self.assertTrue(matches_reception(original, source, **fields))
        self.assertNotIn("正文", repr(original))
        with self.assertRaises(FrozenInstanceError):
            original.parse_revision = 99
        for bad in (replace(original, arrival_sequence=5), replace(original, received_at=5.0),
                    replace(original, parse_revision=6), replace(original, fingerprint=bytes(16))):
            self.assertFalse(matches_reception(bad, source, **fields))
        for field, value in (("text", "正文"), ("sender_id", "乙"), ("platform_message_id", "p")):
            self.assertFalse(matches_reception(original, source, **{**fields, field: value}))
        self.assertFalse(matches_reception(original, replace(source, bot_id="other"), **fields))
        for field, value in (("arrival_sequence", True), ("parse_revision", 0),
                             ("received_at", float("nan")), ("fingerprint", b"short")):
            with self.assertRaises(ValueError):
                replace(original, **{field: value})


class GroupReceptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = CacheMessageRepository(root=root)
        self.output = StringIO()
        self.logger = logging.Logger("test_reception", logging.INFO)
        self.logger.addHandler(logging.StreamHandler(self.output))
        self.enterContext(patch.object(plugin_log, "_RUNTIME_LOGGER", self.logger))
        self.enterContext(patch.object(plugin_log, "_DETAIL_ENABLED", False))
        self.receiver = GroupChatReceiver(PluginConfig(), self.logger, self.repo)
        self.addAsyncCleanup(self.receiver.close)
        self.reply = self.enterContext(patch(_REPLY, new_callable=AsyncMock))

    async def _dispatch(self, event):
        self.reply.reset_mock()
        await self.receiver.collect_history(event)
        await self.receiver.handle_message(event)
        self.reply.assert_awaited_once()
        return self.reply.await_args.args[0]

    async def test_same_event_uses_prewrite_proof_without_history_readback(self):
        event = _Event("测试正文")
        state = self.receiver._handoff.state_for(event)
        append = self.repo.append
        captured = []

        def observe(*args, **kwargs):
            captured.append(state.collection)
            return append(*args, **kwargs)

        with (patch.object(self.repo, "append", side_effect=observe) as write,
              patch.object(self.repo, "_reader", side_effect=AssertionError("不得查库")) as read):
            reply = await self._dispatch(event)
            write.assert_called_once()
            read.assert_not_called()
        self.assertEqual(captured[0].status, "unknown")
        self.assertIsNone(captured[0].receipt)
        self.assertIsNotNone(reply.reception)
        self.assertIs(captured[0].reception, reply.reception)
        self.assertEqual(reply.history_receipt.evidence.version, (1, 1))
        item = group_memory_message(state.collection)
        self.assertEqual((item.received_at, item.arrival_sequence),
                         (reply.reception.received_at, reply.reception.arrival_sequence))
        self.assertNotIn(reply.reception, event.extras.values())
        self.assertNotIn(reply.history_receipt.evidence, event.extras.values())
        self.assertEqual(self.output.getvalue(), "")

    async def test_lost_receipt_keeps_only_reception_and_never_retries(self):
        original = self.repo.append

        def lose(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("模拟秘密异常")

        with patch.object(self.repo, "append", side_effect=lose) as write:
            reply = await self._dispatch(_Event("模拟秘密正文", message_id=""))
            write.assert_called_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertIsNotNone(reply.reception)
        self.assertEqual(self.repo.count("group", _UMO), 1)
        self.assertNotIn("模拟秘密", self.output.getvalue())

    async def test_redelivery_does_not_replace_original_or_roll_back_tail(self):
        first = await self._dispatch(_Event("原文", message_id="1"))
        await self._dispatch(_Event("原文", message_id="2"))
        again = await self._dispatch(_Event("更改展示", message_id="1"))
        self.assertEqual(again.history_status, "duplicate")
        self.assertEqual((first.reception.arrival_sequence, again.reception.arrival_sequence), (1, 3))
        self.assertEqual((again.history_receipt.sequence, again.history_receipt.evidence.last_sequence), (1, 2))
        stored = self.repo.find_message("group", _UMO, first.history_receipt.block_id, "1")
        self.assertEqual(stored.text, first.ai_visible_text)
        self.assertNotEqual(stored.text, again.ai_visible_text)

    async def test_changed_content_and_mismatched_receipt_cannot_be_handed_off(self):
        event = _Event()
        await self.receiver.collect_history(event)
        state = self.receiver._handoff.state_for(event)
        message = state.collection
        receipt = message.receipt
        for invalid in (
            replace(message, parsed=replace(message.parsed, text="被替换")),
            replace(message, receipt=replace(receipt, message_id="2")),
            replace(message, receipt=replace(receipt, evidence=replace(receipt.evidence, bot_id="other"))),
            replace(message, reception=replace(message.reception, arrival_sequence=999)),
            replace(message, missing_status="failed"),
        ):
            state.collection = invalid
            with self.assertRaises(ValueError):
                group_memory_message(invalid)
            await self.receiver.handle_message(event)
            self.reply.assert_not_awaited()
        with self.assertRaises(ValueError):
            group_memory_message(message, received_at=0.0)
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_memory_slot_checks_original_capacity_and_known_account(self):
        event = _Event()
        await self.receiver.collect_history(event)
        item = group_memory_message(self.receiver._handoff.state_for(event).collection)
        receipt = item.history_receipt
        key = MemoryBlockKey(item.source, receipt.block_id, 1, receipt.evidence.capacity)
        self.assertEqual(memory_slot(key, item).position, 1)
        with self.assertRaises(ValueError):
            memory_slot(replace(key, capacity=5), item)
        with self.assertRaises(ValueError):
            replace(item, source=replace(item.source, bot_id="乙"))

    async def test_wrong_source_after_commit_is_unknown_without_replay(self):
        original = self.repo.append

        def wrong(*args, **kwargs):
            receipt = original(*args, **kwargs)
            return replace(receipt, evidence=replace(receipt.evidence, bot_id="其他账号"))

        with patch.object(self.repo, "append", side_effect=wrong) as write:
            reply = await self._dispatch(_Event("测试"))
            write.assert_called_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertIsNotNone(reply.reception)
        self.assertEqual(self.repo.count("group", _UMO), 1)
        self.assertNotIn("其他账号", self.output.getvalue())

    async def test_two_real_receipts_from_one_account_cannot_be_swapped(self):
        first, later = _Event("同文"), _Event("同文")
        await self.receiver.collect_history(first)
        await self.receiver.collect_history(later)
        state = self.receiver._handoff.state_for(first)
        other = self.receiver._handoff.state_for(later).collection
        with self.assertRaises(ValueError):
            state.collection.with_receipt(other.receipt)
        state.collection = replace(state.collection, receipt=other.receipt)
        await self.receiver.handle_message(first)
        self.reply.assert_not_awaited()
        self.assertEqual(self.repo.count("group", _UMO), 2)

    async def test_returning_earlier_receipt_before_binding_is_unknown(self):
        """同群同账号错交旧结果，包括无 ID、同文及合法重投返回了上次回执。"""

        append = self.repo.append
        first = await self._dispatch(_Event("同文", sender="甲", message_id="one"))
        old = first.history_receipt
        for sender, native in (("乙", "two"), ("甲", "one"), ("甲", "")):
            with self.subTest(sender=sender, native=native):
                def stale(*args, **kwargs):
                    append(*args, **kwargs)
                    return old

                event = _Event("同文", sender=sender, message_id=native)
                with patch.object(self.repo, "append", side_effect=stale) as write:
                    reply = await self._dispatch(event)
                    write.assert_called_once()
                self.assertEqual(reply.history_status, "unknown")
                self.assertIsNone(reply.history_receipt)
                self.assertIsNotNone(reply.reception)
                self.assertIn("同文", reply.ai_visible_text)
                self.assertNotIn("_chat_plus_history_block_id", event.extras)
        self.assertEqual(self.repo.count("group", _UMO), 3)
        self.assertIn("回执与本次写入不匹配", self.output.getvalue())
        self.assertNotIn("同文", self.output.getvalue())
        self.assertNotIn(_UMO, self.output.getvalue())
        again = await self._dispatch(_Event("新展示", sender="甲", message_id="one"))
        self.assertEqual((again.history_status, again.history_receipt.sequence), ("duplicate", 1))
        self.assertIn("会话历史写入确认 已恢复", self.output.getvalue())

    async def test_unknown_or_failed_collection_cannot_acquire_a_foreign_receipt(self):
        first = await self._dispatch(_Event())
        event = _Event()
        with patch.object(self.repo, "append", return_value=None):
            await self.receiver.collect_history(event)
        state = self.receiver._handoff.state_for(event)
        original = state.collection
        self.reply.reset_mock()
        for status in ("unknown", "failed", "not_collected"):
            state.collection = replace(original, missing_status=status, receipt=first.history_receipt)
            with self.assertRaises(ValueError):
                group_memory_message(state.collection)
            await self.receiver.handle_message(event)
            self.reply.assert_not_awaited()
        with self.assertRaises(ValueError):
            original.with_receipt(first.history_receipt)

    async def test_missing_block_rejects_redelivery_and_warns_without_replay(self):
        self.receiver.update_config(PluginConfig(group_chat=GroupChatConfig(
            history=MessageHistoryConfig(1, 1),
        )))
        await self._dispatch(_Event("保留原始记录", message_id="秘密编号"))
        path = self.repo.path_for("group", _UMO)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("DELETE FROM blocks")
            before = db.execute("SELECT * FROM messages").fetchall()
            for _ in range(2):
                event = _Event("秘密展示", message_id="秘密编号")
                with patch.object(self.repo, "append", wraps=self.repo.append) as write:
                    reply = await self._dispatch(event)
                    write.assert_called_once()
                self.assertEqual(reply.history_status, "failed")
                self.assertIsNone(reply.history_receipt)
                self.assertIsNotNone(reply.reception)
                self.assertNotIn("_chat_plus_history_block_id", event.extras)
            self.assertEqual(db.execute("SELECT * FROM messages").fetchall(), before)
        self.assertEqual(self.output.getvalue().count("投递索引关联记录缺失"), 1)
        self.assertNotIn("秘密", self.output.getvalue())
        self.assertNotIn(_UMO, self.output.getvalue())

    async def test_account_changes_during_parse_then_returns_before_reply(self):
        event = _Event("首次正文")

        async def switch(event, **kwargs):
            result = await parse_group_event(event, **kwargs)
            event.get_self_id = lambda: "不同账号"
            return result

        with patch(_PARSE, side_effect=switch):
            await self.receiver.collect_history(event)
        self.assertIsNone(self.receiver._handoff.state_for(event).collection)
        event.get_self_id = lambda: "bot1"
        event.message_obj.message[0]["data"]["text"] = event.text = "当前正文"
        reply = await self._dispatch(event)
        self.assertIn("当前正文", reply.ai_visible_text)
        self.assertNotIn("首次正文", reply.ai_visible_text)
        self.assertIsNone(reply.reception)
        self.assertIsNone(reply.history_receipt)
        self.assertEqual(self.repo.count("group", _UMO), 0)

    async def test_interleaving_and_config_refresh_keep_original_parse_revision(self):
        started, resume = asyncio.Event(), asyncio.Event()

        async def pause(event, **kwargs):
            if event.sender == "甲":
                started.set()
                await resume.wait()
            return await parse_group_event(event, **kwargs)

        first = _Event()
        second = _Event(session="qq2:GroupMessage:123", sender="乙")
        with patch(_PARSE, side_effect=pause):
            task = asyncio.create_task(self.receiver.collect_history(first))
            try:
                await asyncio.wait_for(started.wait(), 2)
                self.receiver.update_config(PluginConfig())
                newer = await self._dispatch(second)
            finally:
                resume.set()
                await task
            older = await self._dispatch(first)
        self.assertEqual((older.reception.arrival_sequence, newer.reception.arrival_sequence), (1, 2))
        self.assertEqual((older.reception.parse_revision, newer.reception.parse_revision), (1, 2))
        self.assertEqual(older.history_receipt.sequence, newer.history_receipt.sequence)

    async def test_legacy_receipt_and_failed_capture_do_not_repeat_insertion(self):
        receipt = HistoryReceipt("legacy", "1", 1, 0, False)

        def confirmed_legacy(*args, attempt, **kwargs):
            # 适配器可以只提供单条地址，但必须在本次提交成功后登记这份原回执。
            attempt.confirm(receipt)
            return receipt

        with (patch.object(self.repo, "append", side_effect=confirmed_legacy) as write,
              patch(f"{PLUGIN_PACKAGE}.group_chat.reception.capture_reception",
                    side_effect=ValueError("模拟秘密异常"))):
            reply = await self._dispatch(_Event("模拟秘密正文"))
            write.assert_called_once()
        self.assertIsNone(reply.reception)
        self.assertIs(reply.history_receipt, receipt)
        self.assertIn("无法核验接收副本", self.output.getvalue())
        self.assertIn("只有单条回执", self.output.getvalue())
        self.assertNotIn("模拟秘密", self.output.getvalue())
        await self._dispatch(_Event())
        self.assertIn("群聊接收依据 已恢复", self.output.getvalue())

    async def test_unconfirmed_or_substituted_legacy_receipt_has_no_authority(self):
        """不能通过去掉范围证据绕过本次写入校验。"""

        append = self.repo.append
        old = HistoryReceipt("legacy", "1", 1, 0, False)
        for committed in (False, True):
            def unconfirmed(*args, **kwargs):
                if committed:
                    append(*args, **kwargs)
                return old

            with patch.object(self.repo, "append", side_effect=unconfirmed) as write:
                reply = await self._dispatch(_Event(message_id=""))
                write.assert_called_once()
            self.assertEqual(reply.history_status, "unknown")
            self.assertIsNone(reply.history_receipt)
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_request_identity_substitution_never_reaches_cleanup(self):
        append = self.repo.append
        for field in ("sender_id", "platform_message_id", "source_id", "bot_id"):
            with self.subTest(field=field):
                def wrong_request(*args, **kwargs):
                    kwargs[field] = "秘密替换值"
                    return append(*args, **kwargs)

                with patch.object(self.repo, "append", side_effect=wrong_request) as write:
                    reply = await self._dispatch(_Event("不应写入"))
                    write.assert_called_once()
                self.assertEqual(reply.history_status, "unknown")
                self.assertIsNone(reply.history_receipt)
                self.assertFalse(self.repo.path_for("group", _UMO).exists())
        self.assertNotIn("秘密", self.output.getvalue())

    async def test_policy_exception_after_successful_commit_never_retries(self):
        append = self.repo.append

        def late_error(*args, **kwargs):
            append(*args, **kwargs)
            raise HistoryPolicyChanged()

        with patch.object(self.repo, "append", side_effect=late_error) as write:
            reply = await self._dispatch(_Event(message_id=""))
            write.assert_called_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_receipt_replaced_between_capture_and_first_binding_is_unknown(self):
        prior = await self._dispatch(_Event())
        cache = self.receiver._message_cache
        save = cache.save

        async def swap(*args, **kwargs):
            await save(*args, **kwargs)
            return prior.history_receipt

        event = _Event()
        with patch.object(cache, "save", side_effect=swap) as write:
            reply = await self._dispatch(event)
            write.assert_awaited_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertNotIn("_chat_plus_history_block_id", event.extras)
        self.assertEqual(self.repo.count("group", _UMO), 2)

    async def test_late_policy_error_in_group_adapter_does_not_replay_or_publish(self):
        """外层适配器也可能在提交之后报错。缺少原生 ID 时，误重试会多插入一行。"""

        cache = self.receiver._message_cache
        save = cache.save

        async def late_error(*args, **kwargs):
            await save(*args, **kwargs)
            raise HistoryPolicyChanged()

        event = _Event(message_id="")
        with patch.object(cache, "save", side_effect=late_error) as write:
            reply = await self._dispatch(event)
            write.assert_awaited_once()
        self.assertIsNone(reply.history_receipt)
        self.assertEqual(reply.history_status, "unknown")
        self.assertNotIn("_chat_plus_history_block_id", event.extras)
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_rejected_receipt_is_safe_with_broken_warning_and_detail_logging(self):
        prior = await self._dispatch(_Event("模拟秘密消息"))
        append = self.repo.append

        def stale(*args, **kwargs):
            append(*args, **kwargs)
            return prior.history_receipt

        for enabled in (False, True, False):
            self.receiver.update_config(PluginConfig(runtime=RuntimeConfig(debug_log=enabled)))
            self.output.seek(0)
            self.output.truncate()
            with (patch.object(self.logger, "warning", side_effect=OSError("秘密异常")),
                  patch.object(self.repo, "append", side_effect=stale) as write):
                reply = await self._dispatch(_Event("模拟秘密消息", message_id=""))
                write.assert_called_once()
            self.assertEqual(reply.history_status, "unknown")
            self.assertIsNone(reply.history_receipt)
            logs = self.output.getvalue()
            self.assertEqual("回执与本次写入不匹配" in logs, enabled)
            self.assertNotIn("秘密", logs)
            self.assertNotIn(_UMO, logs)
        self.assertEqual(self.repo.count("group", _UMO), 4)

    async def test_broken_logger_does_not_repeat_or_lose_confirmed_write(self):
        self.receiver.update_config(PluginConfig(runtime=RuntimeConfig(debug_log=True)))
        with (patch.object(self.logger, "info", side_effect=OSError("日志代理异常")),
              patch.object(self.repo, "append", wraps=self.repo.append) as write):
            reply = await self._dispatch(_Event("日志故障测试"))
            write.assert_called_once()
        self.assertIsNotNone(reply.reception)
        self.assertEqual(reply.history_receipt.evidence.version, (1, 1))
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_fictitious_deletion_is_not_confirmed(self):
        first = await self._dispatch(_Event())
        second = await self._dispatch(_Event())
        self.assertEqual(first.history_receipt.evidence.first_sequence, 1)
        event = _Event()
        receipt = replace(second.history_receipt, removed_count=1)
        with patch.object(self.repo, "append", return_value=receipt) as write:
            reply = await self._dispatch(event)
            write.assert_called_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertNotIn("_chat_plus_history_block_id", event.extras)

    async def test_logs_trace_only_when_enabled_without_private_values(self):
        for enabled in (False, True, False):
            self.receiver.update_config(PluginConfig(runtime=RuntimeConfig(debug_log=enabled)))
            self.output.seek(0)
            self.output.truncate()
            reply = await self._dispatch(_Event("秘密正文", sender="秘密账号"))
            logs = self.output.getvalue()
            for step in ("接收依据已建立", "仓储核验完成", "交接复核完成"):
                self.assertEqual(step in logs, enabled)
            for secret in ("秘密", _UMO, reply.reception.fingerprint.hex(), "bot1"):
                self.assertNotIn(secret, logs)
