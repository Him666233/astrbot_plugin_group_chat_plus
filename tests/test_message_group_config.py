"""消息分块条数的配置同步回归。

锁定同一个配置项在 schema、dataclass 默认值和读取器三处保持一致：面板能配置、模型能接收、
读取器能容错并夹紧。单会话的清理阈值和批量另由 ``test_history_config`` 验证。
"""

from __future__ import annotations

import json
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from ..common.models.config import GroupChatConfig, PluginConfig
from ..common.utils.config_reader import load_plugin_config


# 三处默认值必须一致：schema 面板默认、dataclass 默认、读取器缺失时回退值。
DEFAULT_MESSAGES_PER_GROUP = 10


class MessageGroupConfigTests(unittest.TestCase):
    def test_model_default_field_carries_the_documented_value(self) -> None:
        config = GroupChatConfig()
        self.assertEqual(config.messages_per_group, DEFAULT_MESSAGES_PER_GROUP)
        self.assertIsInstance(config.messages_per_group, int)

    def test_model_field_stays_immutable_and_slots_based(self) -> None:
        config = GroupChatConfig()
        self.assertFalse(hasattr(config, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            config.messages_per_group = 3  # type: ignore[misc]

    def test_schema_declares_matching_int_default(self) -> None:
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        field = schema["group_chat"]["items"]["messages_per_group"]
        self.assertEqual(field["type"], "int")
        self.assertEqual(field["default"], DEFAULT_MESSAGES_PER_GROUP)
        self.assertTrue(field["description"])
        self.assertTrue(field["hint"])

    def test_reader_uses_default_when_field_is_missing(self) -> None:
        config = load_plugin_config({"group_chat": {}})
        self.assertEqual(
            config.group_chat.messages_per_group, DEFAULT_MESSAGES_PER_GROUP
        )

    def test_reader_reads_explicit_value(self) -> None:
        config = load_plugin_config({"group_chat": {"messages_per_group": 25}})
        self.assertEqual(config.group_chat.messages_per_group, 25)

    def test_reader_accepts_numeric_string_from_config_panel(self) -> None:
        config = load_plugin_config({"group_chat": {"messages_per_group": "7"}})
        self.assertEqual(config.group_chat.messages_per_group, 7)

    def test_reader_clamps_zero_negative_and_oversized_values(self) -> None:
        # 0 和负数会让分组永远凑不满，必须在读取边界夹到最小 1 条。
        for value in (0, -20):
            config = load_plugin_config({"group_chat": {"messages_per_group": value}})
            self.assertEqual(config.group_chat.messages_per_group, 1)
        # 过大值夹到上限 200，避免一次吞掉整段历史。
        oversized = load_plugin_config({"group_chat": {"messages_per_group": 9999}})
        self.assertEqual(oversized.group_chat.messages_per_group, 200)

    def test_reader_falls_back_to_default_on_unparsable_value(self) -> None:
        for value in ("abc", None, [], {}):
            config = load_plugin_config({"group_chat": {"messages_per_group": value}})
            self.assertEqual(
                config.group_chat.messages_per_group, DEFAULT_MESSAGES_PER_GROUP
            )

    def test_reader_ignores_same_named_key_inside_message_parsing(self) -> None:
        # 分组条数属于 group_chat 顶层；message_parsing 子分区里的同名键不生效，
        # 避免误配置悄悄改变分组行为。
        config = load_plugin_config(
            {"group_chat": {"message_parsing": {"messages_per_group": 3}}}
        )
        self.assertEqual(
            config.group_chat.messages_per_group, DEFAULT_MESSAGES_PER_GROUP
        )

    def test_plugin_config_default_reuses_the_same_value(self) -> None:
        self.assertEqual(
            PluginConfig().group_chat.messages_per_group,
            DEFAULT_MESSAGES_PER_GROUP,
        )


if __name__ == "__main__":
    unittest.main()
