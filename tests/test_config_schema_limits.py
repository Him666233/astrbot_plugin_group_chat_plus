"""核对 AstrBot 数字表单和插件统一配置入口，全程不启动面板或写入配置。"""

import json
import unittest
from dataclasses import fields
from operator import attrgetter
from pathlib import Path

from ..common.models.config import PluginConfig
from ..common.utils.config_reader import load_plugin_config
from ..common.utils.reply_config_reader import SECTIONS


def _integer_fields(items: dict, prefix: str = "") -> dict:
    """按完整路径收集整数项，避免群聊和私聊的同名字段互相覆盖。"""

    result = {}
    for name, field in items.items():
        path = prefix + name
        if field["type"] == "object":
            result.update(_integer_fields(field["items"], path + "."))
        elif field["type"] == "int":
            result[path] = field
    return result


class ConfigSchemaLimitsTests(unittest.TestCase):
    """表单限制输入，插件仍要独立校验来自文件或其他接口的值。"""

    @classmethod
    def setUpClass(cls) -> None:
        """读取插件实际发布使用的表单定义。"""

        path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        cls.fields = _integer_fields(json.loads(path.read_text(encoding="utf-8-sig")))

    def test_required_integer_limits_and_defaults(self) -> None:
        """4.30.4 数字框单独读取 integer、min 和 max，单有 int 类型不限制小数。"""

        forward = "group_chat.message_parsing.forward_message."
        expected = {
            "group_chat.command_filter.marker_ttl_seconds": (1, 300),
            forward + "max_nesting_depth": (0, 10),
            forward + "max_nodes": (1, 200),
            forward + "max_components_per_node": (1, 500),
            forward + "max_rendered_chars": (1000, 100000),
        }
        for side in ("group_chat", "private_chat"):
            expected[side + ".messages_per_group"] = (1, 200)
            expected[side + ".default_history_blocks"] = (0, 20)
            expected[side + ".history.max_messages"] = (1, 2**53 - 1)
            expected[side + ".history.trim_count"] = (0, 2**53 - 1)
            for section in SECTIONS:
                for item in fields(getattr(getattr(PluginConfig(), side), section)):
                    if item.metadata["limits"]:
                        expected[f"{side}.{section}.{item.name}"] = item.metadata["limits"]

        self.assertEqual(self.fields.keys(), expected.keys())
        defaults = PluginConfig()
        for path, (minimum, maximum) in expected.items():
            with self.subTest(path=path):
                field = self.fields[path]
                self.assertIs(field["integer"], True)
                self.assertFalse(field.get("omit_when_empty"))
                self.assertIsNot(field.get("required"), False)
                for key in ("min", "max", "default"):
                    self.assertIs(type(field[key]), int)
                self.assertEqual((field["min"], field["max"]), (minimum, maximum))
                self.assertEqual(field["default"], attrgetter(path)(defaults))
                self.assertLessEqual(minimum, field["default"])
                self.assertLessEqual(field["default"], maximum)

    def test_reader_accepts_both_form_boundaries(self) -> None:
        """同侧阈值与清理量一同取下界或上界，避免组合出清理量超过阈值的非法输入。"""

        for bound in ("min", "max"):
            raw = {}
            for path, field in self.fields.items():
                *sections, name = path.split(".")
                target = raw
                for section in sections:
                    target = target.setdefault(section, {})
                target[name] = field[bound]
            config = load_plugin_config(raw)
            for path, field in self.fields.items():
                with self.subTest(path=path, bound=bound):
                    self.assertEqual(attrgetter(path)(config), field[bound])
