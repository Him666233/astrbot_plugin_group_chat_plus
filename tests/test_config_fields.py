"""统一入口的普通配置与日志边界，准入和历史清理另有专项用例。"""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from ..common.models.config import PluginConfig
from ..common.utils import logging
from ..common.utils.command_filter import CommandMessageStore
from ..common.utils.config_reader import load_plugin_config


class ConfigFieldTests(TestCase):
    def setUp(self) -> None:
        self.logger = self.enterContext(patch.object(logging, "_RUNTIME_LOGGER", Mock()))
        self.enterContext(patch.object(logging, "_DETAIL_ENABLED", False))

    def warnings(self) -> list[str]:
        return [call.args[0] % call.args[1:] for call in self.logger.warning.call_args_list]

    def test_integer_types_do_not_truncate_or_convert_switches(self) -> None:
        """所有旧数值字段以同一规则拒绝布尔、小数和非十进制表示。"""

        for value in (True, False, 1.9, -0.5, 0.0, "1e1", "1_0", None, "9" * 5000 + "x"):
            with self.subTest(value_type=type(value)):
                self.logger.reset_mock()
                config = load_plugin_config({
                    "private_chat": {"messages_per_group": value},
                    "group_chat": {
                        "messages_per_group": value,
                        "command_filter": {"marker_ttl_seconds": value},
                        "message_parsing": {"forward_message": {
                            "max_nesting_depth": value, "max_nodes": value,
                            "max_components_per_node": value, "max_rendered_chars": value,
                        }},
                    },
                })
                self.assertEqual(config, PluginConfig())
                self.assertEqual(len(self.warnings()), 7)
                self.assertTrue(any("private_chat.messages_per_group" in m for m in self.warnings()))
                self.assertTrue(any("group_chat.message_parsing.forward_message.max_nodes" in m
                                    for m in self.warnings()))

    def test_marker_lifetime_and_store_use_the_same_bounds(self) -> None:
        for raw, expected in ((-10, 1), ("0", 1), (300, 300), (301, 300), ("+8", 8)):
            with self.subTest(raw=raw):
                self.logger.reset_mock()
                current = load_plugin_config({"group_chat": {"command_filter": {"marker_ttl_seconds": raw}}})
                self.assertEqual(current.group_chat.command_filter.marker_ttl_seconds, expected)
                if int(raw) != expected:
                    self.assertIn("group_chat.command_filter.marker_ttl_seconds", self.warnings()[0])
                else:
                    self.logger.warning.assert_not_called()
        store = CommandMessageStore(10_000)
        store.mark("event", now=0)
        self.assertTrue(store.contains("event", now=300))
        self.assertFalse(store.contains("event", now=301))
        store.update_ttl(0)
        store.mark("next", now=310)
        self.assertTrue(store.contains("next", now=311))
        self.assertFalse(store.contains("next", now=312))

    def test_explicit_refresh_uses_only_the_corresponding_previous_field(self) -> None:
        old = load_plugin_config({
            "private_chat": {"messages_per_group": 7},
            "group_chat": {
                "messages_per_group": 12,
                "command_filter": {"prefixes": ["!"], "marker_ttl_seconds": 42},
                "message_parsing": {"include_timestamp": False, "forward_message": {"max_nodes": 37}},
            },
        })
        bad = {
            "private_chat": {"messages_per_group": -1},
            "group_chat": {
                "messages_per_group": False,
                "command_filter": {"prefixes": ["hidden-value", None], "marker_ttl_seconds": -1},
                "message_parsing": {"include_timestamp": "hidden-value", "forward_message": {"max_nodes": 0}},
            },
        }
        self.assertEqual(load_plugin_config(bad, previous=old), old)
        self.assertEqual(len(self.warnings()), 6)
        self.assertNotIn("hidden-value", str(self.logger.mock_calls))
        self.assertEqual(load_plugin_config({}, previous=old), PluginConfig())
        broken = replace(old, private_chat=replace(old.private_chat, messages_per_group=False))
        self.assertEqual(load_plugin_config(bad, previous=broken).private_chat.messages_per_group, 1)

    def test_list_and_switch_errors_are_reported_without_the_input(self) -> None:
        for enabled in (False, True):
            with patch.object(logging, "_DETAIL_ENABLED", enabled):
                self.logger.reset_mock()
                raw = {"group_chat": {"command_filter": {
                    "prefixes": ["hidden-value", {}], "enabled": "hidden-value",
                }}}
                self.assertEqual(load_plugin_config(raw), PluginConfig())
                self.assertEqual(len(self.warnings()), 2)
                self.assertNotIn("hidden-value", str(self.logger.mock_calls))
                self.assertTrue(any("group_chat.command_filter.prefixes" in m for m in self.warnings()))
                self.logger.debug.assert_not_called()
