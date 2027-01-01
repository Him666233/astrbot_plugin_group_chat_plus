"""沿群聊真实收集和回复入口验证回执。异常用例在写入、观测和取消边界注入故障。"""

from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import GroupChatConfig, PluginConfig
from ..common.storage.history_revision import HistoryPolicyChanged
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.message_parsing_pipeline import parse_group_event
from .test_group_chat_cache_wiring import _Event, _PARSE, _REPLY, _UMO
from .test_history_lifecycle import PausedWriter
from .test_member_join_parsing import _Event as JoinEvent, _join_raw, _parsing_config


class GroupHistoryHandoffTests(unittest.IsolatedAsyncioTestCase):
    """用临时 SQLite 核对回复入口看到的地址和真实提交结果。"""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = PausedWriter(root)
        self.receiver = GroupChatReceiver(
            PluginConfig(group_chat=GroupChatConfig(messages_per_group=2)),
            logger=None, repository=self.repo,
        )
        self.addAsyncCleanup(self.receiver.close)
        self.addCleanup(self.repo.release.set)
        self.reply = self.enterContext(patch(_REPLY, new_callable=AsyncMock))

    async def _dispatch(self, event):
        """执行低优先级入口，读取业务参数，不从平台 extra 推断状态。"""

        self.reply.reset_mock()
        result = await self.receiver.handle_message(event)
        self.reply.assert_awaited_once()
        reply = self.reply.await_args.args[0]
        self.assertEqual(reply.ai_visible_text, result.parsed_text)
        return reply

    async def test_two_callbacks_share_one_parse_and_write_without_readback(self):
        event = _Event("本条消息")
        # 仓储的所有历史查询均经过 _reader，正常交接不能重新开查询连接。
        with (
            patch.object(self.repo, "_reader", side_effect=AssertionError("回读历史")) as read,
            patch.object(self.repo, "append", wraps=self.repo.append) as write,
            patch(_PARSE, wraps=parse_group_event) as parse,
        ):
            await self.receiver.collect_history(event)
            reply = await self._dispatch(event)
            parse.assert_awaited_once()
            write.assert_called_once()
            read.assert_not_called()
        self.assertEqual(reply.history_status, "written")
        receipt = reply.history_receipt
        self.assertIsInstance(receipt, HistoryReceipt)
        self.assertEqual((receipt.sequence, receipt.message_id, receipt.block_complete), (1, "1", False))
        self.assertEqual(reply.unified_msg_origin, _UMO)
        stored = self.repo.find_message("group", _UMO, receipt.block_id, receipt.message_id)
        self.assertEqual(stored.text, reply.ai_visible_text)
        with self.assertRaises(FrozenInstanceError):
            receipt.sequence = 7

    async def test_same_text_distinct_ids_and_redelivery_of_last_position(self):
        first = await self._dispatch(_Event("复读", message_id="11"))
        second = await self._dispatch(_Event("复读", message_id="12"))
        again = await self._dispatch(_Event("本次展示变化", message_id="12"))
        self.assertEqual([first.history_status, second.history_status, again.history_status],
                         ["written", "written", "duplicate"])
        a, b, c = (item.history_receipt for item in (first, second, again))
        self.assertEqual((a.sequence, b.sequence, c.sequence), (1, 2, 2))
        self.assertEqual((a.block_id, b.block_id), (c.block_id, c.block_id))
        self.assertEqual((b.message_id, c.message_id), ("2", "2"))
        self.assertTrue(c.duplicate and c.block_complete)
        self.assertIn("本次展示变化", again.ai_visible_text)
        self.assertEqual(self.repo.count("group", _UMO), 2)

    async def test_extra_failure_and_forged_observations_do_not_replace_receipt(self):
        event = _Event()
        event.set_extra = None
        await self.receiver.collect_history(event)
        event.extras.update(
            _chat_plus_history_block_id="fake",
            _chat_plus_history_message_id="99",
            _chat_plus_history_duplicate=True,
        )
        event.get_extra = event.extras.get
        reply = await self._dispatch(event)
        self.assertEqual(reply.history_status, "written")
        block, = self.repo.list_blocks("group", _UMO)
        self.assertEqual(reply.history_receipt.block_id, block.block_id)
        self.assertEqual(reply.history_receipt.message_id, "1")

    async def test_missing_origin_cannot_claim_forged_address(self):
        event = _Event(session="")
        event.extras.update(_chat_plus_history_block_id="fake", _chat_plus_history_message_id="1")
        event.get_extra = event.extras.get
        with patch.object(self.repo, "append") as write:
            reply = await self._dispatch(event)
            write.assert_not_called()
        self.assertEqual(reply.history_status, "not_collected")
        self.assertIsNone(reply.history_receipt)

    async def test_changed_identity_never_receives_old_address_or_text(self):
        for field, new_value in (
            ("unified_msg_origin", "qq2:GroupMessage:123"),
            ("get_self_id", lambda: "bot2"),
            ("sender", "乙"),
            ("message_id", "new-delivery"),
        ):
            with self.subTest(field=field):
                event = _Event("原事件正文")
                await self.receiver.collect_history(event)
                self.assertIn("_chat_plus_history_block_id", event.extras)
                target = event.message_obj if field == "message_id" else event
                setattr(target, field, new_value)
                event.text = "变更后正文"
                event.message_obj.message[0]["data"]["text"] = event.text
                with patch.object(self.repo, "append") as write:
                    reply = await self._dispatch(event)
                    write.assert_not_called()
                self.assertIsNone(reply.history_receipt)
                self.assertEqual(reply.history_status, "not_collected")
                self.assertIn("变更后正文", reply.ai_visible_text)
                self.assertNotIn("原事件正文", reply.ai_visible_text)

    async def test_bot_changed_during_parse_cannot_store_old_result(self):
        async def change_bot(event, **kwargs):
            result = await parse_group_event(event, **kwargs)
            event.get_self_id = lambda: "bot2"
            return result

        event = _Event()
        with patch(_PARSE, side_effect=change_bot), patch.object(self.repo, "append") as write:
            await self.receiver.collect_history(event)
            reply = await self._dispatch(event)
            write.assert_not_called()
        self.assertEqual(reply.self_id, "bot2")
        self.assertEqual(reply.history_status, "not_collected")
        self.assertIsNone(reply.history_receipt)

    async def test_onebot_raw_only_bot_is_rechecked_and_isolates_deliveries(self):
        event = _Event("普通消息", sender="42", message_id="101")
        event.get_platform_name = lambda: "aiocqhttp"
        event.get_self_id = lambda: ""
        event.message_obj.raw_message = {"group_id": 123, "self_id": 700, "user_id": 42}
        await self.receiver.collect_history(event)
        event.message_obj.raw_message["self_id"] = 701
        changed = await self._dispatch(event)
        self.assertIsNone(changed.history_receipt)
        # 同一原生 ID 在另一机器人账号下也是新投递。
        fresh = _Event("另一个账号", sender="42", message_id="101")
        fresh.get_platform_name = event.get_platform_name
        fresh.get_self_id = event.get_self_id
        fresh.message_obj.raw_message = event.message_obj.raw_message
        reply = await self._dispatch(fresh)
        self.assertEqual((reply.self_id, reply.history_status), ("701", "written"))
        self.assertEqual(self.repo.count("group", _UMO), 2)

    async def test_join_fact_cannot_bind_a_previous_account_after_parse(self):
        self.receiver.update_config(PluginConfig(group_chat=GroupChatConfig(
            message_parsing=_parsing_config(),
        )))
        event = JoinEvent(raw_message=_join_raw())
        event.unified_msg_origin = "qq1:GroupMessage:777"

        async def switch_account(event, **kwargs):
            result = await parse_group_event(event, **kwargs)
            event._self_id = "888"
            event.message_obj.raw_message["self_id"] = "888"
            return result

        with patch(_PARSE, side_effect=switch_account), patch.object(self.repo, "append") as write:
            await self.receiver.collect_history(event)
            reply = await self._dispatch(event)
            write.assert_not_called()
        self.assertIsNone(reply.history_receipt)
        self.assertEqual(reply.self_id, "888")

    async def test_session_changed_by_extra_during_dispatch_stops_handoff(self):
        event = _Event()
        await self.receiver.collect_history(event)

        def change_session(key, value):
            # 管线已选中本次解析，打包前观测代理又切换了会话。
            event.extras[key] = value
            if key == "_chat_plus_reply_ready":
                event.unified_msg_origin = "qq2:GroupMessage:123"

        event.set_extra = change_session
        result = await self.receiver.handle_message(event)
        self.assertTrue(result.ready_for_reply)
        self.reply.assert_not_awaited()
        self.assertEqual(self.repo.count("group", _UMO), 1)
        self.assertEqual(self.repo.count("group", event.unified_msg_origin), 0)

    async def test_missing_confirmation_after_commit_never_retries(self):
        append = self.repo.append
        for failure in (None, OSError("提交后丢失结果")):
            with self.subTest(failure=failure):
                def lose_receipt(*args, **kwargs):
                    append(*args, **kwargs)
                    if failure is not None:
                        raise failure
                    return None

                # 无原生 ID 时重放会真实多写一条，不能指望投递去重兜底。
                event = _Event("保留本轮解析", message_id="")
                with patch.object(self.repo, "append", side_effect=lose_receipt) as write:
                    await self.receiver.collect_history(event)
                    reply = await self._dispatch(event)
                    write.assert_called_once()
                self.assertIn("保留本轮解析", reply.ai_visible_text)
                self.assertEqual(reply.history_status, "unknown")
                self.assertIsNone(reply.history_receipt)
        self.assertEqual(self.repo.count("group", _UMO), 2)

    async def test_policy_revoked_twice_fails_without_third_attempt(self):
        event = _Event("保留本轮解析")
        with patch.object(self.repo, "append", side_effect=HistoryPolicyChanged) as write:
            await self.receiver.collect_history(event)
            reply = await self._dispatch(event)
            self.assertEqual(write.call_count, 2)
        self.assertEqual(reply.history_status, "failed")
        self.assertIsNone(reply.history_receipt)
        self.assertIn("保留本轮解析", reply.ai_visible_text)
        self.assertEqual(self.repo.count("group", _UMO), 0)

    async def test_revoked_first_attempt_passes_only_committed_receipt(self):
        append = self.repo.append

        def revoke_once(*args, **kwargs):
            if write.call_count == 1:
                raise HistoryPolicyChanged()
            return append(*args, **kwargs)

        with patch.object(self.repo, "append", side_effect=revoke_once) as write:
            reply = await self._dispatch(_Event())
            self.assertEqual(write.call_count, 2)
        self.assertEqual(reply.history_status, "written")
        self.assertEqual(reply.history_receipt.sequence, 1)
        self.assertEqual(self.repo.count("group", _UMO), 1)

    async def test_cancellation_while_worker_commits_preserves_text_without_replay(self):
        # PausedWriter 让消息 A 停在写入线程中。取消回调后仍须等待真实事务结束。
        event = _Event("取消前已解析", message_id="A")
        with (
            patch.object(self.repo, "append", wraps=self.repo.append) as write,
            patch(_PARSE, wraps=parse_group_event) as parse,
        ):
            task = asyncio.create_task(self.receiver.collect_history(event))
            try:
                if not await asyncio.to_thread(self.repo.started.wait, 2):
                    await task
                    self.fail("写入线程未收到本条消息")
                task.cancel()
            finally:
                self.repo.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            reply = await self._dispatch(event)
            write.assert_called_once()
            parse.assert_awaited_once()
        self.assertEqual(reply.history_status, "unknown")
        self.assertIsNone(reply.history_receipt)
        self.assertIn("取消前已解析", reply.ai_visible_text)
        self.assertIsNotNone(reply.reception)
        self.assertEqual(reply.reception.platform_message_id, "A")
        self.assertEqual(self.repo.count("group", _UMO), 1)
