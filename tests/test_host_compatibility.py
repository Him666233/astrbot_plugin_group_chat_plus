"""两代 Core 的版本入口、可选内部接口及未知宿主的隔离回归。"""

import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from ..common.models.reply_config import ToolConfig
from ..common.platform import host_version, response_bridge, tool_catalog
from ..common.platform.persona_reader import Persona


class HostCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.api = ModuleType("astrbot.api")
        self.api.util = ModuleType("astrbot.api.util")
        self.host = ModuleType("astrbot")
        self.host.__version__ = "4.30.4"
        self.enterContext(patch.dict(sys.modules, {"astrbot": self.host, "astrbot.api": self.api}))

    def test_4304_uses_root_version_when_public_function_is_absent(self):
        self.assertEqual(host_version.core_version(), "4.30.4")
        self.assertTrue(host_version.supports_native_bridges())

    def test_4305_prefers_public_function_over_stale_module(self):
        read = Mock(return_value="4.30.5")
        self.api.util.get_astrbot_version = read
        self.assertEqual(host_version.core_version(), "4.30.5")
        read.assert_called_once_with()
        self.assertTrue(host_version.supports_native_bridges())

    def test_failing_public_query_does_not_fall_back_to_trusted_module(self):
        self.api.util.get_astrbot_version = Mock(side_effect=RuntimeError("unavailable"))
        self.assertIsNone(host_version.core_version())
        self.assertFalse(host_version.supports_native_bridges())

    def test_unknown_and_prerelease_do_not_activate_internal_apis(self):
        other = SimpleNamespace(resource_ref=SimpleNamespace(source="plugin", source_id="who/tool"))
        for version in ("4.30.50", "4.30.5-beta.1", "v4.30.5", "4.30.6", "5.0.0", "", None, 4305):
            with self.subTest(version=version):
                self.api.util.get_astrbot_version = Mock(return_value=version)
                self.assertIsNone(response_bridge._bridge())
                with self.assertRaises(ValueError):
                    tool_catalog.owner_scope(other)

    def test_unknown_host_only_offers_authorized_tools_without_plugin_scope(self):
        self.api.util.get_astrbot_version = lambda: "4.31.0"

        def tool(source):
            return SimpleNamespace(
                name=source,
                active=True,
                parameters={},
                call=Mock(),
                resource_ref=SimpleNamespace(
                    kind="tool", name=source, source=source, source_id="test/owner"
                ),
            )

        builtin, plugin = tool("astrbot"), tool("plugin")
        manager = SimpleNamespace(get_registered_tools=lambda: [builtin, plugin])
        ctx = SimpleNamespace(get_llm_tool_manager=lambda: manager)
        policy = ToolConfig(
            enable_platform_tools=True, enable_plugin_tools=True, allowed_tools=("astrbot", "plugin")
        )
        self.assertEqual(
            tool_catalog.available(ctx, object(), policy, Persona(), None), {"astrbot": builtin}
        )
        builtin.call.assert_not_called()
        plugin.call.assert_not_called()
