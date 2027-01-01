"""验证会话文件目录与 AstrBot 公开接口，不触碰真实框架的数据目录。"""

from __future__ import annotations

import sys
import unittest
from hashlib import sha256
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from ..common.storage.cache_ledger_path import (
    PLUGIN_DATA_NAME,
    history_path,
    resolve_history_root,
)


def _framework(star_tools: object, fallback: Mock) -> dict[str, ModuleType]:
    """提供最小公开导出，测试同一环境中主入口与备用入口的优先级。"""

    star = ModuleType("astrbot.api.star")
    if star_tools is not None:
        star.StarTools = star_tools
    util = ModuleType("astrbot.api.util")
    util.get_astrbot_plugin_data_path = fallback
    return {star.__name__: star, util.__name__: util}


class CacheLedgerPathTests(unittest.TestCase):
    """验证目录来源、会话文件名、跨平台兼容及插件名耦合。"""

    def test_offline_fallback_is_relative_without_drive_letter(self) -> None:
        # 测试套件可能已加载组件替身；显式模拟未安装框架，避免依赖执行顺序。
        absent = ModuleNotFoundError("No module named 'astrbot'", name="astrbot")
        with patch("builtins.__import__", side_effect=absent):
            path = resolve_history_root()
        self.assertEqual(path, Path("data") / "plugin_data" / PLUGIN_DATA_NAME / "full_history")
        self.assertFalse(path.is_absolute())
        self.assertNotIn(":", path.as_posix())

    def test_missing_dependency_is_not_an_offline_environment(self) -> None:
        broken = ModuleNotFoundError("No module named 'external'", name="external")
        with patch("builtins.__import__", side_effect=broken):
            with self.assertRaises(ModuleNotFoundError):
                resolve_history_root()

    def test_public_star_tools_has_priority(self) -> None:
        assigned = Path("平台数据") / "插件目录"
        getter = Mock(return_value=assigned)
        fallback = Mock()
        with patch.dict(sys.modules, _framework(SimpleNamespace(get_data_dir=getter), fallback)):
            self.assertEqual(resolve_history_root(), assigned / "full_history")
        getter.assert_called_once_with(PLUGIN_DATA_NAME)
        fallback.assert_not_called()

    def test_missing_star_tools_or_method_uses_public_plugin_data_path(self) -> None:
        for tools in (None, SimpleNamespace(), SimpleNamespace(get_data_dir=None)):
            with self.subTest(tools=tools):
                getter = Mock(return_value="插件数据目录")
                with patch.dict(sys.modules, _framework(tools, getter)):
                    root = resolve_history_root()
                self.assertEqual(root, Path("插件数据目录") / PLUGIN_DATA_NAME / "full_history")
                getter.assert_called_once_with()

    def test_unavailable_runtime_directory_does_not_redirect_history(self) -> None:
        for getter, error in (
            (Mock(side_effect=PermissionError), PermissionError),
            (Mock(return_value=""), ValueError),
            (Mock(return_value=None), ValueError),
        ):
            with self.subTest(error=error):
                fallback = Mock()
                tools = SimpleNamespace(get_data_dir=getter)
                with patch.dict(sys.modules, _framework(tools, fallback)):
                    with self.assertRaises(error):
                        resolve_history_root()
                fallback.assert_not_called()

    def test_umo_bytes_choose_name_without_unsafe_path_characters(self) -> None:
        root = Path("full_history")
        origin = r"平台:GroupMessage:../A/../CON:\*?<>|" + "群" * 1000
        digest = sha256(origin.encode("utf-8")).hexdigest()
        path = history_path(root, "group", origin)
        self.assertEqual(path, root / "group" / f"{digest}.sqlite3")
        self.assertRegex(path.name, r"^[0-9a-f]{64}\.sqlite3$")

    def test_platform_case_session_isolation_and_chat_type_remain_distinct(self) -> None:
        root = Path("full_history")
        groups = ("qq:GroupMessage:42", "QQ:GroupMessage:42", "qq:GroupMessage:7_42")
        paths = {history_path(root, "group", umo) for umo in groups}
        self.assertEqual(len(paths), len(groups))
        self.assertTrue(all(path.parent == root / "group" for path in paths))
        private = history_path(root, "private", "qq:FriendMessage:42")
        self.assertEqual(private.parent, root / "private")
        self.assertNotIn(private, paths)
        # 只有两个固定子目录，不能把未知归属当作目录名。
        for scope in ("..", "private", "", "group/test"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                history_path(root, scope, groups[0])

    def test_plugin_name_matches_metadata(self) -> None:
        metadata_path = Path(__file__).resolve().parents[1] / "metadata.yaml"
        metadata_name = ""
        for line in metadata_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("name:"):
                metadata_name = line.split(":", 1)[1].strip()
                break

        # AstrBot 按 metadata.name 创建插件数据目录；两处不一致会让数据落到另一个目录。
        self.assertEqual(metadata_name, PLUGIN_DATA_NAME)

    def test_source_contains_no_hardcoded_absolute_path(self) -> None:
        source_path = Path(__file__).resolve().parents[1] / "common" / "storage" / "cache_ledger_path.py"
        source = source_path.read_text(encoding="utf-8")

        for marker in ("C:\\", "D:\\", "/home/", "/Users/", "\\\\?\\"):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, source)


if __name__ == "__main__":
    unittest.main()
