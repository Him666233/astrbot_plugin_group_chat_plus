"""历史收集配置的模块边界、默认值和清理条数约束。"""

from __future__ import annotations

import json
import unittest
from dataclasses import FrozenInstanceError, asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ..common.models.config import MAX_HISTORY_MESSAGES, MessageHistoryConfig, PluginConfig, PrivateChatConfig
from ..common.utils import config_reader, logging
from ..common.utils.config_reader import load_plugin_config


class HistoryConfigTests(unittest.TestCase):
    """群聊和私聊使用同一种策略，各自的值由统一配置入口确定。"""

    def test_schema_model_and_reader_agree(self) -> None:
        """表单中的两个子分区应与对应的模型和缺省读取结果一致。"""

        path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(path.read_text(encoding="utf-8-sig"))
        defaults = PluginConfig()
        self.assertEqual(load_plugin_config({}), defaults)
        for name in ("group_chat", "private_chat"):
            with self.subTest(module=name):
                model = getattr(defaults, name).history
                self.assertEqual((model.max_messages, model.trim_count), (500, 1))
                history = schema[name]["items"]["history"]
                self.assertEqual(history["type"], "object")
                self.assertEqual(set(history["items"]), set(asdict(model)))
                hint = history["items"]["trim_count"]["hint"]
                for term in ("填 0", "不自动删除", "磁盘", "改回正数"):
                    self.assertIn(term, hint)
                for key, value in asdict(model).items():
                    item = history["items"][key]
                    self.assertEqual(item["type"], "int")
                    self.assertEqual(item["default"], value)
                    self.assertTrue(item["hint"])
        private_fields = {
            "messages_per_group", "history", "default_history_blocks", "takeover", "reply", "queue",
            "scoring", "ai1", "ai2", "compression", "ai_history", "tools", "compatibility",
        }
        self.assertEqual(set(schema["private_chat"]["items"]), private_fields)
        self.assertEqual(set(asdict(defaults.private_chat)), private_fields)

    def test_old_private_switch_cannot_enable_collection(self) -> None:
        """旧配置遗留的 enabled 不会启用私聊采集。"""

        for value in (True, "ON", False, "off"):
            with self.subTest(value=value):
                config = load_plugin_config({
                    "group_chat": {"enabled": False},
                    "private_chat": {"enabled": value, "messages_per_group": 4},
                })
                self.assertEqual(config.private_chat, PrivateChatConfig(4))
                self.assertFalse(config.group_chat.enabled)

    def test_each_module_reads_its_own_policy(self) -> None:
        """模拟带 config 属性的框架配置，数字字符串也应按所属模块读取。"""

        raw = SimpleNamespace(config={
            "group_chat": {
                "messages_per_group": 7,
                "history": {"max_messages": "31", "trim_count": 11},
            },
            "private_chat": {
                "messages_per_group": 17,
                "history": {"max_messages": 5, "trim_count": "2"},
            },
        })
        config = load_plugin_config(raw)
        self.assertEqual(config.group_chat.history, MessageHistoryConfig(31, 11))
        self.assertEqual(config.private_chat.history, MessageHistoryConfig(5, 2))
        # 保留条数可以小于一个块，清理不按块大小取整。
        self.assertEqual(config.group_chat.messages_per_group, 7)
        self.assertEqual(config.private_chat.messages_per_group, 17)
        self.assertEqual(raw.config["group_chat"]["history"]["max_messages"], "31")

    def test_history_stays_immutable(self) -> None:
        """运行模块不能就地覆盖一个会话或其他模块的保留策略。"""

        history = load_plugin_config({}).private_chat.history
        self.assertFalse(hasattr(history, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            history.trim_count = 1  # type: ignore[misc]

    def test_invalid_policy_pauses_deletion(self) -> None:
        """显式错误不能启用自动删除。尤其不能把错误阈值配上原先的大清理量。"""

        for maximum, trim, expected in (
            (0, 100, (500, 0)),
            (-2, -1, (500, 0)),
            (0, 501, (500, 0)),
            ("-1", "500", (500, 0)),
            (8, 0, (8, 0)),
            (0, "0", (500, 0)),
            (-2, 0, (500, 0)),
            (None, 0, (500, 0)),
            (8, 8, (8, 8)),
            (8, 9, (8, 0)),
            (3, None, (3, 0)),
            (3, True, (3, 0)),
            (4, 0.5, (4, 0)),
            (MAX_HISTORY_MESSAGES, 1, (MAX_HISTORY_MESSAGES, 1)),
            (MAX_HISTORY_MESSAGES + 1, 1, (500, 0)),
            (999_000_000, 888_000_000, (999_000_000, 888_000_000)),
        ):
            for name in ("group_chat", "private_chat"):
                with self.subTest(module=name, maximum=maximum, trim=trim):
                    values = {"max_messages": maximum, "trim_count": trim}
                    config = load_plugin_config({name: {"history": values}})
                    self.assertEqual(getattr(config, name).history, MessageHistoryConfig(*expected))
                    self.assertEqual(values, {"max_messages": maximum, "trim_count": trim})

    def test_missing_batch_and_explicit_zero_are_distinct(self) -> None:
        """省略清理量采用 1，显式给 0 关闭自动删除，两种合法配置都不应告警。"""

        raw = {
            "group_chat": {"history": {"max_messages": 5}},
            "private_chat": {"history": {"max_messages": 5, "trim_count": 0}},
        }
        with patch.object(config_reader, "log_always") as warning:
            config = load_plugin_config(raw)
        self.assertEqual(config.group_chat.history, MessageHistoryConfig(5, 1))
        self.assertEqual(config.private_chat.history, MessageHistoryConfig(5, 0))
        warning.assert_not_called()

    def test_invalid_history_cannot_restore_positive_cleanup(self) -> None:
        """误放的字段、类型错误和非整数不能悄悄把保留上限变成 1。"""

        for section in (
            None, [], "100",
            {"max_messages": False, "trim_count": True},
            {"max_messages": float("inf"), "trim_count": 0.01},
            {"max_messages": "bad", "trim_count": []},
        ):
            with self.subTest(section=section):
                raw = {
                    "history": {"max_messages": 1},
                    "group_chat": {"max_messages": 2, "history": section},
                    "private_chat": {"trim_count": 3, "history": section},
                }
                config = load_plugin_config(raw)
                self.assertEqual(config.group_chat.history, MessageHistoryConfig(500, 0))
                self.assertEqual(config.private_chat.history, MessageHistoryConfig(500, 0))

    def test_previous_limit_never_authorizes_a_new_invalid_deletion(self) -> None:
        """可复用原阈值用于诊断，不可从旧策略沿用正数清理量。修复后只采用新值。"""

        for bad in (None, [], False, -1):
            private = load_plugin_config({"private_chat": bad}).private_chat
            self.assertEqual(private.history, MessageHistoryConfig(500, 0))
            self.assertEqual(private.default_history_blocks, 0)

        old = load_plugin_config({
            "group_chat": {"history": {"max_messages": 12, "trim_count": 11}},
            "private_chat": {"history": {"max_messages": 38, "trim_count": 23}},
        })
        failed = load_plugin_config({
            "group_chat": {"history": {"max_messages": 0}},
            "private_chat": {"history": "invalid"},
        }, previous=old)
        self.assertEqual(failed.group_chat.history, MessageHistoryConfig(12, 0))
        self.assertEqual(failed.private_chat.history, MessageHistoryConfig(38, 0))
        repaired = load_plugin_config({
            "group_chat": {"history": {"max_messages": 3, "trim_count": 2}},
        }, previous=failed)
        self.assertEqual(repaired.group_chat.history, MessageHistoryConfig(3, 2))
        self.assertEqual(repaired.private_chat.history, MessageHistoryConfig())

    def test_registered_platform_logger_receives_each_correction(self) -> None:
        """关闭详细日志时仍须通过平台 warning 指明模块、字段、原因和纠正值。"""

        raw = {
            "group_chat": {"history": {"max_messages": 0, "trim_count": 501}},
            "private_chat": {"history": {"max_messages": -2, "trim_count": -5}},
        }
        logger = Mock()
        with patch.object(logging, "_RUNTIME_LOGGER", logger), patch.object(logging, "_DETAIL_ENABLED", False):
            config = load_plugin_config(raw)
        self.assertEqual(config.group_chat.history, MessageHistoryConfig(500, 0))
        self.assertEqual(config.private_chat.history, MessageHistoryConfig(500, 0))
        messages = [call.args[0] % call.args[1:] for call in logger.warning.call_args_list]
        self.assertEqual(len(messages), 4)
        for name, reason in (("group_chat", "不能超过"), ("private_chat", "不能为负数")):
            self.assertTrue(any(f"{name}.history.max_messages" in m and "500" in m for m in messages))
            self.assertTrue(any(
                f"{name}.history.trim_count" in m and reason in m and "暂停自动清理" in m
                for m in messages
            ))

    def test_correction_of_maximum_preserves_zero_even_when_logger_fails(self) -> None:
        """日志后端异常不能将只追加模式改成自动删除。"""

        logger = Mock()
        logger.warning.side_effect = RuntimeError("logger offline")
        with patch.object(logging, "_RUNTIME_LOGGER", logger):
            config = load_plugin_config({"group_chat": {"history": {
                "max_messages": "bad", "trim_count": "0",
            }}})
        self.assertEqual(config.group_chat.history, MessageHistoryConfig(500, 0))
        logger.warning.assert_called_once()
