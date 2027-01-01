"""检查真正格式化后的两档日志，以及接收器多回调、平台调用和历史失败路径。"""

from __future__ import annotations

import ast
import asyncio
from collections import OrderedDict
from io import StringIO
import logging
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

from ..common.models.config import GroupChatConfig, MessageHistoryConfig, MessageParsingConfig, PluginConfig, RuntimeConfig
from ..common.parsers.platform_api import call_action_safely
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils import log_alerts, logging as plugin_log
from ..common.utils.log_context import EventLog, current_event_log, event_log
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.prepend_message_metadata import prepend_message_metadata
from .test_group_chat_cache_wiring import _Event, _UMO


class LoggingModeTests(unittest.IsolatedAsyncioTestCase):
    """使用内存日志和临时库，任何模拟秘密都不得进入格式化输出。"""

    def setUp(self):
        self.output = StringIO()
        self.logger = logging.Logger("chat_plus_test", logging.DEBUG)
        handler = logging.StreamHandler(self.output)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        self.logger.addHandler(handler)
        self.enterContext(patch.object(plugin_log, "_RUNTIME_LOGGER", self.logger))
        self.enterContext(patch.object(plugin_log, "_DETAIL_ENABLED", False))
        self.enterContext(patch.object(log_alerts, "_alerts", OrderedDict()))
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = CacheMessageRepository(root=Path(root))
        self.receiver = GroupChatReceiver(PluginConfig(), self.logger, self.repo)
        self.addAsyncCleanup(self.receiver.close)

    def _logs(self):
        """按测试阶段消费日志，避免前一步输出混入下一步断言。"""

        logs = self.output.getvalue()
        self.output.seek(0)
        self.output.truncate()
        return logs

    async def _receive(self, event):
        await self.receiver.handle_command_filter(event)
        await self.receiver.collect_history(event)
        return await self.receiver.handle_message(event)

    async def test_hot_switch_and_fallback_key_do_not_disclose_content(self):
        for enabled in (False, True, False):
            self.receiver.update_config(PluginConfig(runtime=RuntimeConfig(debug_log=enabled)))
            self.assertIn("配置已更新", self._logs())
            event = _Event("模拟秘密正文", sender="模拟秘密账号", message_id="")
            result = await self._receive(event)
            self.assertIn("模拟秘密正文", result.parsed_text)
            await prepend_message_metadata(event, config=MessageParsingConfig(), body_text=event.text)
            logs = self._logs()
            if enabled:
                self.assertIn("INFO", logs)
                self.assertIn("history_status=written", logs)
                self.assertIn("复用正文", logs)
                self.assertIn("元数据拼接完成", logs)
                self.assertNotIn("模拟秘密", logs)
                self.assertNotIn("DEBUG", logs)
            else:
                self.assertEqual(logs, "")
        self.assertEqual(self.repo.count("group", _UMO), 3)

    def test_reused_logger_id_never_inherits_another_instances_alerts(self):
        """模拟两个日志对象先后获得同一个 id。新实例不能汇总或吞掉自己的首次告警。"""

        other = logging.Logger("old_instance")
        other.addHandler(logging.NullHandler())
        with patch.object(log_alerts, "id", create=True, return_value=123):
            log_alerts.log_degradation(other, "历史写入", _UMO, "旧故障")
            log_alerts.log_recovery(self.logger, "历史写入", _UMO)
            self.assertEqual(self._logs(), "")
            log_alerts.log_degradation(other, "历史写入", _UMO, "旧故障")
            log_alerts.log_degradation(None, "历史写入", _UMO, "新故障")
            self.assertIn("新故障", self._logs())
            log_alerts.log_recovery(self.logger, "历史写入", _UMO)
            self.assertIn("累计降级 1 次", self._logs())

    async def test_cleanup_only_reports_committed_count_in_detailed_mode(self):
        """只记录真实的一批。入口复用、重复投递和日志关闭都不能多记。"""

        for index in range(6):
            await self._receive(_Event("保留旧消息"))
        for enabled in (False, True, False):
            self.receiver.update_config(PluginConfig(
                runtime=RuntimeConfig(debug_log=enabled),
                group_chat=GroupChatConfig(history=MessageHistoryConfig(2, 2)),
            ))
            self._logs()
            event = _Event("模拟秘密正文")
            await self._receive(event)
            await self._receive(_Event("模拟秘密正文", message_id=event.message_obj.message_id))
            logs = self._logs()
            if enabled:
                self.assertEqual(logs.count("历史清理已提交"), 1)
                self.assertIn("阈值=2，每次=2，实际删除=2", logs)
                self.assertNotIn("模拟秘密", logs)
                self.assertNotIn(_UMO, logs)
            else:
                self.assertEqual(logs, "")

    async def test_command_and_concurrent_events_have_anonymous_independent_numbers(self):
        plugin_log.configure_logging(detail_enabled=True)
        await asyncio.gather(
            self._receive(_Event("/help 私密命令", message_id="")),
            self._receive(_Event("私密正文", session="qq2:GroupMessage:123", message_id="")),
        )
        logs = self._logs()
        self.assertNotIn("私密", logs)
        self.assertEqual(len(set(re.findall(r"\[事件 (\d+)\]", logs))), 2)
        stages = [line.split("]")[0] for line in logs.splitlines() if "群聊指令" in line]
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[0], stages[1])
        self.assertIsNone(current_event_log())

    async def test_same_source_conflict_only_warns_once_then_recovers(self):
        with event_log(EventLog()):
            for _ in range(3):
                plugin_log.log_always(None, "warning", "字段回退 %s", ValueError("私密值"))
            plugin_log.log_always(None, "warning", "另一个阶段")
        self.assertEqual(self._logs().count("WARNING"), 2)
        bad = _Event()
        bad.get_group_id = lambda: "456"
        await self._receive(bad)
        logs = self._logs()
        self.assertEqual(logs.count("WARNING"), 1)
        self.assertNotIn(_UMO, logs)
        await self._receive(_Event())
        self.assertIn("此前累计降级 1 次", self._logs())

    async def test_repeated_fault_summary_does_not_swallow_errors_or_other_sessions(self):
        with patch.object(log_alerts, "monotonic", return_value=0) as clock:
            for _ in range(101):
                log_alerts.log_degradation(self.logger, "资料查询", "甲", "读取失败")
            clock.return_value = 61
            log_alerts.log_degradation(self.logger, "资料查询", "甲", "读取失败")
            log_alerts.log_degradation(self.logger, "资料查询", "乙", "读取失败")
            for _ in range(3):
                plugin_log.log_always(None, "error", "最终失败")
        logs = self._logs()
        self.assertEqual(logs.count("WARNING"), 4)
        self.assertIn("新增 100 次", logs)
        self.assertIn("累计 102 次", logs)
        self.assertEqual(logs.count("ERROR"), 3)
        log_alerts.log_recovery(self.logger, "资料查询", "甲")
        log_alerts.log_recovery(self.logger, "资料查询", "甲")
        self.assertEqual(self._logs().count("已恢复"), 1)

    async def test_platform_errors_keep_detail_and_suppress_repeated_warnings(self):
        online = False

        async def action(*args, **kwargs):
            if not online:
                raise ValueError("私密错误")
            return "私密结果"

        plugin_log.configure_logging(detail_enabled=True)
        for _ in range(4):
            self.assertIsNone(await call_action_safely(action, "私密参数"))
        online = True
        self.assertEqual(await call_action_safely(action, "私密参数"), "私密结果")
        logs = self._logs()
        self.assertEqual(logs.count("WARNING"), 1)
        self.assertEqual(logs.count("ValueError"), 5)
        self.assertIn("已恢复", logs)
        self.assertNotIn("私密", logs)

    async def test_history_failure_and_logger_failure_do_not_replay_or_discard(self):
        with patch.object(self.repo, "append", side_effect=OSError("私密路径")):
            for _ in range(2):
                self.assertTrue((await self._receive(_Event())).ready_for_reply)
        logs = self._logs()
        self.assertEqual(logs.count("WARNING"), 1)
        self.assertIn("结果未知", logs)
        self.assertNotIn("私密", logs)
        self.logger.info = Mock(side_effect=RuntimeError("日志故障"))
        plugin_log.configure_logging(detail_enabled=True)
        with patch.object(self.repo, "append", wraps=self.repo.append) as write:
            self.assertTrue((await self._receive(_Event())).ready_for_reply)
            write.assert_called_once()
        self.assertEqual(self.repo.count("group", _UMO), 1)

    def test_no_raw_exception_chain_and_no_debug_escape(self):
        for enabled in (False, True):
            plugin_log.configure_logging(detail_enabled=enabled)
            try:
                try:
                    raise OSError("私密路径")
                except OSError as cause:
                    raise ValueError("私密令牌") from cause
            except ValueError as exc:
                plugin_log.log_always(None, "exception", "最终失败")
                plugin_log.log_safely(self.logger, "exception", "保留位置 %s", exc)
                plugin_log.log_detail(None, "备用失败 %s", exc)
            self.assertFalse(plugin_log.log_safely(self.logger, "debug", "禁止"))
            self.assertFalse(plugin_log.log_always(self.logger, "info", "禁止"))
            logs = self._logs()
            self.assertNotIn("私密", logs)
            self.assertNotIn("禁止", logs)
            self.assertNotIn("Traceback", logs)
            self.assertEqual(logs.count("ERROR"), 2)
            self.assertIn("ValueError @", logs)
            self.assertEqual("备用失败" in logs, enabled)

    def test_no_production_debug_or_direct_info_calls(self):
        root = Path(__file__).resolve().parents[1]
        for path in root.rglob("*.py"):
            if "tests" in path.relative_to(root).parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
                if isinstance(call.func, ast.Attribute):
                    self.assertNotIn(call.func.attr, ("debug", "info"), f"{path}:{call.lineno}")
                if isinstance(call.func, ast.Name) and call.func.id in ("log_safely", "log_always"):
                    level = call.args[1]
                    if isinstance(level, ast.Constant):
                        self.assertNotEqual(level.value, "debug", f"{path}:{call.lineno}")
