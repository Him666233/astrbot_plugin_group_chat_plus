"""私聊分块条数配置与私聊缓存的回归。

锁定私聊配置在 schema、dataclass、读取器三处同步，并且与群聊的同名配置各自独立读取；
同时验证私聊缓存适配器使用的是私聊阈值，而不是偷偷复用群聊的值。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from ..common.models.config import PluginConfig, PrivateChatConfig
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils.config_reader import load_plugin_config
from ..private_chat.cache_capture import PrivateChatMessageCache


DEFAULT_MESSAGES_PER_GROUP = 10


class PrivateChatConfigTests(unittest.TestCase):
    """验证私聊分块条数的配置同步与容错。"""

    def test_model_default_and_immutability(self) -> None:
        config = PrivateChatConfig()
        self.assertEqual(config.messages_per_group, DEFAULT_MESSAGES_PER_GROUP)
        self.assertFalse(hasattr(config, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            config.messages_per_group = 3  # type: ignore[misc]

    def test_plugin_config_carries_a_private_section(self) -> None:
        self.assertIsInstance(PluginConfig().private_chat, PrivateChatConfig)

    def test_schema_declares_private_chat_section(self) -> None:
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        field = schema["private_chat"]["items"]["messages_per_group"]

        self.assertEqual(field["type"], "int")
        self.assertEqual(field["default"], DEFAULT_MESSAGES_PER_GROUP)
        self.assertTrue(field["description"])
        self.assertTrue(field["hint"])

    def test_reader_uses_default_when_section_is_missing(self) -> None:
        config = load_plugin_config({})
        self.assertEqual(
            config.private_chat.messages_per_group, DEFAULT_MESSAGES_PER_GROUP
        )

    def test_reader_reads_explicit_value_and_numeric_string(self) -> None:
        self.assertEqual(
            load_plugin_config(
                {"private_chat": {"messages_per_group": 25}}
            ).private_chat.messages_per_group,
            25,
        )
        self.assertEqual(
            load_plugin_config(
                {"private_chat": {"messages_per_group": "7"}}
            ).private_chat.messages_per_group,
            7,
        )

    def test_reader_clamps_out_of_range_values(self) -> None:
        self.assertEqual(
            load_plugin_config(
                {"private_chat": {"messages_per_group": 0}}
            ).private_chat.messages_per_group,
            1,
        )
        self.assertEqual(
            load_plugin_config(
                {"private_chat": {"messages_per_group": 999}}
            ).private_chat.messages_per_group,
            200,
        )

    def test_group_and_private_thresholds_are_independent(self) -> None:
        config = load_plugin_config(
            {
                "group_chat": {"messages_per_group": 3},
                "private_chat": {"messages_per_group": 25},
            }
        )
        # 两侧各读自己的分区，任何一侧改动都不能影响另一侧。
        self.assertEqual(config.group_chat.messages_per_group, 3)
        self.assertEqual(config.private_chat.messages_per_group, 25)


class PrivateChatCacheTests(unittest.IsolatedAsyncioTestCase):
    """验证私聊缓存适配器使用私聊自己的阈值与归属。"""

    def test_threshold_comes_from_private_config(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        cache = PrivateChatMessageCache(
            PrivateChatConfig(messages_per_group=2),
            repository=CacheMessageRepository(root=Path(temp_dir.name)),
        )
        self.assertEqual(cache.messages_per_group, 2)

    async def test_private_block_is_tagged_as_private(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            repository = CacheMessageRepository(root=Path(temp_dir))
            cache = PrivateChatMessageCache(
                PrivateChatConfig(messages_per_group=2), repository=repository
            )

            # 第一条就能翻到，第二条填满同一块，已有条目的定位信息保持不变。
            session = "qq:FriendMessage:u1"
            first = await cache.capture_message(session, text="私聊 1")
            self.assertFalse(first.block_complete)
            partial = repository.find_block("private", session, first.block_id)
            self.assertEqual([m.text for m in partial.messages], ["私聊 1"])
            second = await cache.capture_message(session, text="私聊 2")
            self.assertTrue(second.block_complete)
            self.assertEqual(first.block_id, second.block_id)

            stored = repository.find_block("private", session, first.block_id)
            self.assertEqual(stored.scope, "private")
            self.assertEqual(stored.conversation_id, session)
            self.assertEqual([m.text for m in stored.messages], ["私聊 1", "私聊 2"])


if __name__ == "__main__":
    unittest.main()
