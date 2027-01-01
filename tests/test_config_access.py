"""从统一配置入口回放群聊准入，防止坏开关、坏名单意外放开监听。"""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ..common.models.cache_message import HistoryReceipt
from ..common.models.config import PluginConfig
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.utils import logging
from ..common.utils.config_reader import load_plugin_config
from ..group_chat.entry import GroupChatReceiver
from ..group_chat.pipeline.message_parsing_pipeline import parse_group_event
from .test_group_chat_cache_wiring import _Event, _PARSE, _REPLY


class ConfigAccessTests(unittest.TestCase):
    def setUp(self):
        self.logger = self.enterContext(patch.object(logging, "_RUNTIME_LOGGER", Mock()))
        self.enterContext(patch.object(logging, "_DETAIL_ENABLED", False))

    def test_mapping_has_priority_over_config_attribute(self):
        """4.30.4 的 AstrBotConfig 本身是 dict，只有非映射包装器才读 .config。"""

        class Config(dict):
            config = {"runtime": {"enabled": True}}

        raw = Config(runtime={"enabled": False})
        self.assertFalse(load_plugin_config(raw).runtime.enabled)
        self.assertFalse(load_plugin_config(SimpleNamespace(config=raw)).runtime.enabled)
        self.assertEqual(load_plugin_config({}), PluginConfig())
        self.logger.warning.assert_not_called()

    def test_malformed_root_or_access_section_cannot_reopen_access(self):
        for bad in (None, 0, -1, [], "invalid"):
            with self.subTest(value=bad):
                self.assertFalse(load_plugin_config(bad).runtime.enabled)
                self.assertFalse(load_plugin_config({"runtime": bad}).runtime.enabled)
                self.assertFalse(load_plugin_config({"group_chat": bad}).group_chat.enabled)

    def test_switches_accept_explicit_values_and_reject_ambiguous_numbers(self):
        for expected, values in (
            (False, (False, 0, "0", "off", "NO", " false ")),
            (True, (True, 1, "1", "on", "YES", " true ")),
        ):
            for value in values:
                with self.subTest(value=value):
                    config = load_plugin_config({
                        "runtime": {"enabled": value},
                        "group_chat": {"enabled": value, "enable_user_blacklist": value},
                    })
                    self.assertIs(config.runtime.enabled, expected)
                    self.assertIs(config.group_chat.enabled, expected)
                    self.assertIs(config.group_chat.enable_user_blacklist, expected)
        for value in (-1, 2, 0.0, 1.0, "bad", {}, [], None):
            with self.subTest(invalid=value):
                for name in ("runtime", "group_chat"):
                    config = load_plugin_config({name: {"enabled": value}}, previous=PluginConfig())
                    self.assertFalse(getattr(config, name).enabled)
                config = load_plugin_config({"group_chat": {"enable_user_blacklist": value}})
                self.assertFalse(config.group_chat.enabled)

    def test_valid_empty_and_platform_specific_ids(self):
        """保留明确的空名单以及带负号的群号和字符串用户 ID。"""

        for ids, expected in (([], ()), (" 甲 ", ("甲",)), ([-123, 0, " 001 "], ("-123", "0", "001"))):
            with self.subTest(ids=ids):
                access = load_plugin_config({"group_chat": {
                    "enabled_groups": ids, "enable_user_blacklist": True, "blacklist_user_ids": ids,
                }}).group_chat
                self.assertTrue(access.enabled)
                self.assertEqual(access.enabled_groups, expected)
                self.assertEqual(access.blacklist_user_ids, expected)
        self.logger.warning.assert_not_called()

    def test_malformed_lists_never_become_an_unrestricted_policy(self):
        """不可丢弃坏项后仅保留部分黑名单，也不可回退到原先放行全部群的策略。"""

        for bad in (0, -1, True, None, " ", {}, ["123", ""], [True], [1.5], [None], [{}], [[]]):
            for key in ("enabled_groups", "blacklist_user_ids"):
                with self.subTest(field=key, value=bad):
                    raw = {"group_chat": {key: bad, "enable_user_blacklist": True}}
                    before = deepcopy(raw)
                    self.assertFalse(load_plugin_config(raw).group_chat.enabled)
                    self.assertFalse(load_plugin_config(raw, previous=PluginConfig()).group_chat.enabled)
                    self.assertEqual(raw, before)

    def test_access_warnings_identify_fields_without_logging_values(self):
        """未启用的损坏黑名单只告警。任何档位都不能输出名单或非法值。"""

        for detail in (False, True):
            with self.subTest(detail=detail), patch.object(logging, "_DETAIL_ENABLED", detail):
                for key, bad in (
                    ("runtime.enabled", "模拟秘密开关"),
                    ("group_chat.enabled", "模拟秘密开关"),
                    ("group_chat.enable_user_blacklist", "模拟秘密开关"),
                    ("group_chat.enabled_groups", ["模拟秘密群号", {}]),
                    ("group_chat.blacklist_user_ids", ["模拟秘密账号", False]),
                ):
                    section, name = key.split(".")
                    self.logger.reset_mock()
                    config = load_plugin_config({section: {name: bad}})
                    if name == "blacklist_user_ids":
                        self.assertTrue(config.group_chat.enabled)
                    messages = [c.args[0] % c.args[1:] for c in self.logger.warning.call_args_list]
                    self.assertIn(key, "\n".join(messages))
                    self.assertNotIn("模拟秘密", str(self.logger.mock_calls))
                    self.logger.debug.assert_not_called()

    def test_logger_failure_does_not_reopen_access(self):
        self.logger.warning.side_effect = RuntimeError("日志不可用")
        self.assertFalse(load_plugin_config({"group_chat": {"enabled_groups": -1}}).group_chat.enabled)


class GroupAccessReloadTests(unittest.IsolatedAsyncioTestCase):
    """真实接收器负责指令、历史和回复，仓储与最终回复使用替身。"""

    def setUp(self):
        self.enterContext(patch.object(logging, "_RUNTIME_LOGGER", Mock()))
        self.enterContext(patch.object(logging, "_DETAIL_ENABLED", False))
        self.repo = Mock(spec=CacheMessageRepository)
        self.repo.append.return_value = HistoryReceipt("1", "1", 1, 0, False)
        self.receiver = GroupChatReceiver(PluginConfig(), logger=None, repository=self.repo)
        self.addAsyncCleanup(self.receiver.close)
        self.parse = self.enterContext(patch(_PARSE, wraps=parse_group_event))
        self.reply = self.enterContext(patch(_REPLY))

    async def _receive(self, event):
        await self.receiver.handle_command_filter(event)
        await self.receiver.collect_history(event)
        return await self.receiver.handle_message(event)

    async def test_invalid_reload_stops_all_three_handlers_until_repaired(self):
        for raw in (
            {"runtime": {"enabled": 0}},
            {"group_chat": {"enabled": -1}},
            {"group_chat": {"enabled_groups": 0}},
            {"group_chat": {"enable_user_blacklist": -1}},
            {"group_chat": {"enable_user_blacklist": True, "blacklist_user_ids": [False]}},
        ):
            with self.subTest(raw=raw):
                self.receiver.update_config(load_plugin_config(raw, previous=PluginConfig()))
                for text in ("/help", "普通消息"):
                    event = _Event(text)
                    self.assertIsNone(await self._receive(event))
                    self.assertEqual(event.extras, {})
                self.parse.assert_not_awaited()
                self.repo.append.assert_not_called()
                self.reply.assert_not_awaited()

        self.receiver.update_config(load_plugin_config({"group_chat": {"enabled_groups": [123]}}))
        self.assertTrue((await self._receive(_Event())).ready_for_reply)
        self.parse.assert_awaited_once()
        self.repo.append.assert_called_once()
        self.reply.assert_awaited_once()

    async def test_bad_allowlist_during_parse_blocks_storage_and_reply(self):
        async def change_during_parse(event, **kwargs):
            parsed = await parse_group_event(event, **kwargs)
            self.receiver.update_config(load_plugin_config({"group_chat": {"enabled_groups": -1}}))
            return parsed

        self.parse.side_effect = change_during_parse
        self.assertIsNone(await self.receiver.handle_message(_Event()))
        self.parse.assert_awaited_once()
        self.repo.append.assert_not_called()
        self.reply.assert_not_awaited()
