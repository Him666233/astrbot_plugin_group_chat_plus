"""群聊与私聊各自配置默认回看块数。只验证配置入口，不启动事件或模型。"""

import json
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import Mock, patch

from ..common.models.config import PluginConfig
from ..common.utils import logging
from ..common.utils.config_reader import load_plugin_config
from ..common.utils.history_block_config import validate_default_history_blocks


class DefaultHistoryBlocksTests(unittest.TestCase):
    def test_schema_model_and_missing_field_agree(self) -> None:
        """旧配置缺字段补 2，原有分块条数保持不变，统一读取器不回写。"""

        path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(path.read_text(encoding="utf-8-sig"))
        for name in ("group_chat", "private_chat"):
            with self.subTest(module=name):
                field = schema[name]["items"]["default_history_blocks"]
                self.assertEqual((field["type"], field["default"]), ("int", 2))
                self.assertEqual(field["slider"], {"min": 0, "max": 20, "step": 1})
                self.assertEqual(getattr(PluginConfig(), name).default_history_blocks, 2)
                raw = {name: {"messages_per_group": 7}}
                module = getattr(load_plugin_config(raw), name)
                self.assertEqual((module.messages_per_group, module.default_history_blocks), (7, 2))
                self.assertNotIn("default_history_blocks", raw[name])
                with self.assertRaises(FrozenInstanceError):
                    module.default_history_blocks = 9  # type: ignore[misc]

    def test_valid_values_are_independent_of_storage_and_each_other(self) -> None:
        """显式 0 只关闭对应模块的默认回看。允许表单提供十进制整数字符串。"""

        for group, private in ((0, " +20 "), ("0", 20), (20, 0), (4, "11")):
            with self.subTest(group=group, private=private):
                raw = {
                    "group_chat": {"default_history_blocks": group},
                    "private_chat": {"default_history_blocks": private},
                }
                with patch.object(logging, "_RUNTIME_LOGGER", Mock()) as logger:
                    config = load_plugin_config(raw)
                logger.warning.assert_not_called()
                defaults = PluginConfig()
                self.assertEqual(
                    config.group_chat, replace(defaults.group_chat, default_history_blocks=int(group))
                )
                self.assertEqual(
                    config.private_chat, replace(defaults.private_chat, default_history_blocks=int(private))
                )

    def test_invalid_explicit_value_warns_and_disables_only_that_side(self) -> None:
        """直接输入的非法字段不能夹到 20、截断小数或套用缺字段的初值。"""

        for name in ("group_chat", "private_chat"):
            other = "private_chat" if name == "group_chat" else "group_chat"
            for value in (-1, 21, "999", True, False, 2.0, 0.5, "1e1", "", None, [], {}):
                with self.subTest(module=name, value=value):
                    with self.assertRaisesRegex(ValueError, "default_history_blocks"):
                        validate_default_history_blocks(value)
                    logger = Mock()
                    with patch.object(logging, "_RUNTIME_LOGGER", logger):
                        config = load_plugin_config({name: {"default_history_blocks": value}})
                    self.assertEqual(getattr(config, name).default_history_blocks, 0)
                    self.assertEqual(getattr(config, other).default_history_blocks, 2)
                    logger.warning.assert_called_once()
                    args = logger.warning.call_args.args
                    self.assertIn(f"{name}.default_history_blocks", args[0] % args[1:])

    def test_explicit_refresh_reuses_only_same_side_valid_value(self) -> None:
        """传入旧配置才可沿用旧值。缺字段仍按初值加载，合法改动直接生效。"""

        old = load_plugin_config({
            "group_chat": {"default_history_blocks": 0},
            "private_chat": {"default_history_blocks": 9},
        })
        invalid = {name: {"default_history_blocks": -1} for name in ("group_chat", "private_chat")}
        self.assertEqual(load_plugin_config(invalid, previous=old), old)
        self.assertEqual(load_plugin_config({}), PluginConfig())
        self.assertEqual(load_plugin_config({}, previous=old), PluginConfig())
        raw = {"group_chat": {"default_history_blocks": 6}, "private_chat": invalid["private_chat"]}
        updated = load_plugin_config(raw, previous=old)
        self.assertEqual(updated.group_chat.default_history_blocks, 6)
        self.assertEqual(updated.private_chat.default_history_blocks, 9)
        self.assertEqual(load_plugin_config(raw).private_chat.default_history_blocks, 0)
        broken = replace(old, private_chat=replace(old.private_chat, default_history_blocks=21))
        self.assertEqual(load_plugin_config(raw, previous=broken).private_chat.default_history_blocks, 0)

    def test_log_modes_hide_bad_input_and_logger_failure_preserves_fallback(self) -> None:
        """两档均只报告字段、约束和生效值。日志不可用也不能放宽回看。"""

        secret = "sensitive-placeholder"
        raw = {"group_chat": {"default_history_blocks": secret}}
        for detailed in (False, True, False):
            logger = Mock()
            with (
                patch.object(logging, "_RUNTIME_LOGGER", logger),
                patch.object(logging, "_DETAIL_ENABLED", detailed),
            ):
                self.assertEqual(load_plugin_config(raw).group_chat.default_history_blocks, 0)
                logger.warning.assert_called_once()
                self.assertNotIn(secret, str(logger.mock_calls))
                logger.warning.side_effect = RuntimeError(secret)
                self.assertEqual(load_plugin_config(raw).group_chat.default_history_blocks, 0)
