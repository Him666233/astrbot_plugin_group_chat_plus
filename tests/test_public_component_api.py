"""在隔离解释器中验证公开组件缺失、导出值无效和 AstrBot 整包缺失的降级行为。

逐类导入不能因某一个组件不可用而连带禁用其他公开类型；即使没有框架包，
字典、通用对象和纯文本指令检测也必须保留，不依赖上一个测试留下的导入缓存。
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest


_SCRIPT = r'''
import importlib
import importlib.util
from pathlib import Path
import sys
import types

root = Path(sys.argv[1])
mode = sys.argv[2]
if mode == "partial":
    # 故意只公开部分类型：未声明组件的读取会抛异常，File 则导出非类型值。
    # 两类失败都应逐组件隔离，不能让可用的 Node/Nodes/Poke 一起失效。
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    components = types.ModuleType("astrbot.api.message_components")

    class Plain:
        text = "body"

    class Node:
        uin = "123"
        name = "Sender"
        time = 1700000000
        content = [Plain()]

    class Nodes:
        nodes = [Node()]

    class Poke:
        """模拟公开 Poke 通过方法返回目标 ID 的组件形态。"""

        def target_id(self):
            return "456"

    def missing_component(name):
        """把缺少的组件访问变成异常，检验导入失败是否按单个类型隔离。"""
        raise RuntimeError("component unavailable: " + name)

    components.__getattr__ = missing_component
    components.Plain = Plain
    components.Node = Node
    components.Nodes = Nodes
    components.Poke = Poke
    components.File = None
    astrbot.api = api
    api.message_components = components
    sys.modules.update({
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.message_components": components,
    })
else:
    # 明确阻断 AstrBot 导入，不允许主机上偶然安装的框架掩盖整包缺失场景。
    sys.modules["astrbot"] = None

spec = importlib.util.spec_from_file_location(
    "plugin_under_test", root / "__init__.py",
    submodule_search_locations=[str(root)],
)
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
normalizer = importlib.import_module("plugin_under_test.common.parsers.component_normalizer")

if mode == "partial":
    assert normalizer.Node is Node
    assert normalizer.Nodes is Nodes
    assert normalizer.Poke is Poke
    assert normalizer.Json is normalizer._UnavailableComponent
    assert normalizer.File is normalizer._UnavailableComponent
    assert normalizer.normalize_segment(Plain()) == ("text", {"text": "body"})
    kind, data = normalizer.normalize_segment(Node())
    assert kind == "node" and data["user_id"] == "123" and data["nickname"] == "Sender"
    assert data["time"] == 1700000000 and data["content"][0].text == "body"
    assert normalizer.normalize_segment(Nodes())[1]["content"] == Nodes.nodes
    assert normalizer.normalize_segment(Poke()) == ("poke", {"target_id": "456"})

# 两种模式都执行通用恢复断言；字典归一化必须复制数据，保留源数据不变。
source = {"type": "file", "data": {"name": "report.txt", "file_id": "file-1"}}
kind, data = normalizer.normalize_segment(source)
assert kind == "file" and data == source["data"] and data is not source["data"]
assert normalizer.normalize_segment(types.SimpleNamespace(type="At", qq="789")) == (
    "at", {"qq": "789"},
)
# 公开 Plain 缺失或对象来自其他适配层时，空正文仍是一个有位置的槽位。
# 缺失字段与 None 没有提供正文，不能被当作空串匹配。
for kind in ("Plain", "text"):
    empty = types.SimpleNamespace(type=kind, text="")
    assert normalizer.normalize_segment(empty) == (kind.lower(), {"text": ""})
    for missing in (types.SimpleNamespace(type=kind), types.SimpleNamespace(type=kind, text=None)):
        assert "text" not in normalizer.normalize_segment(missing)[1]
assert normalizer.normalize_segment(types.SimpleNamespace(type="At", text="")) == ("at", {})
commands = importlib.import_module("plugin_under_test.common.utils.command_filter")
config = importlib.import_module("plugin_under_test.common.models.config")
event = types.SimpleNamespace(get_messages=lambda: [{"type": "text", "data": {"text": "/help"}}])
# 指令检测同样必须使用通用文本读取器，不能把是否存在公开 Plain 类当作前置条件。
assert commands.CommandDetector(config.CommandFilterConfig()).is_command_message(event)
print("component API variant passed")
'''


class PublicComponentApiTests(unittest.TestCase):
    """每种组件环境使用新解释器，防止模块级导入缓存影响降级结果。"""

    def _check_variant(self, mode: str) -> None:
        """运行指定缺失场景，并同时检查子进程退出状态和完整断言执行标记。"""
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _SCRIPT,
             str(Path(__file__).resolve().parents[1]), mode],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("component API variant passed", completed.stdout)

    def test_missing_or_invalid_component_preserves_other_public_types(self) -> None:
        """缺少类型或导出 None 时，只禁用对应识别分支，其余公开组件继续正常解析。"""
        self._check_variant("partial")

    def test_absent_astrbot_preserves_dictionary_and_object_fallbacks(self) -> None:
        """框架完全不可导入时，字典、通用 At 对象和纯文本指令仍能被正确识别。"""
        self._check_variant("absent")
