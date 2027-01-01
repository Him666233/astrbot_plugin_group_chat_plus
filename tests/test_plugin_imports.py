"""验证 AstrBot 标准插件命名空间中的导入与最小解析入口。

用独立解释器加载两个不同安装名，检查相对导入、实例隔离以及解析结果的交付；
公开框架类型由最小替身提供，因此这里只验证包边界，不表示完成 AstrBot 实机部署。
"""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
import unittest


_PLUGIN_ROOT = Path(__file__).resolve().parents[1]

# 将现有源码映射到 data.plugins.<安装名>，故意不把插件目录加入 sys.path。
# 两个安装实例只能通过各自包内相对导入获取模块，不能泄漏 common/group_chat 等顶层名。
_IMPORT_SMOKE_SCRIPT = r'''
import asyncio
import importlib.util
import logging
import tempfile
from pathlib import Path
import sys
import types

plugin_root = Path(sys.argv[1]).resolve()
original_sys_path = list(sys.path)
assert str(plugin_root) not in sys.path

# 在隔离子进程中搭建加载器命名空间与公开 API 替身，避免污染主测试进程。
for name in ("data", "data.plugins", "astrbot", "astrbot.api"):
    module = types.ModuleType(name)
    module.__path__ = []
    sys.modules[name] = module

api = sys.modules["astrbot.api"]
api.AstrBotConfig = dict
api.logger = logging.getLogger("chat_plus_import_smoke")

event_api = types.ModuleType("astrbot.api.event")
event_api.AstrMessageEvent = type("AstrMessageEvent", (), {})
def register_handler(kind, *, priority):
    """保留实际注册类型和优先级，使 ALL 或私聊监听误接时测试失败。"""
    def decorate(handler):
        handler.event_registration = (kind, priority)
        return handler
    return decorate

event_api.filter = types.SimpleNamespace(
    EventMessageType=types.SimpleNamespace(ALL=7, GROUP_MESSAGE=1, PRIVATE_MESSAGE=2),
    event_message_type=register_handler,
    after_message_sent=lambda **kwargs: lambda handler: handler,
)
sys.modules[event_api.__name__] = event_api

class Star:
    """提供插件基类初始化所需的最小上下文存储。"""

    def __init__(self, context):
        self.context = context

star_api = types.ModuleType("astrbot.api.star")
star_api.Context = object
star_api.Star = Star
sys.modules[star_api.__name__] = star_api

components = types.ModuleType("astrbot.api.message_components")
class Plain:
    """模拟公开文本组件；其他组件缺失时仍应允许包加载和纯文本解析。"""

    def __init__(self, text=""):
        self.text = text
components.Plain = Plain
api.message_components = components
sys.modules[components.__name__] = components

class Event:
    """提供群聊入口必需的可读字段，并记录只用于观测的解析结果标记。"""

    def __init__(self):
        self.message_obj = types.SimpleNamespace(
            message_id="smoke-message",
            timestamp=1788883200,
            message=[Plain("package import smoke")],
        )
        self.extras = {}
        self._has_send_oper = False
    def get_message_str(self): return "package import smoke"
    def get_messages(self): return self.message_obj.message
    def get_platform_name(self): return "test"
    def get_platform_id(self): return "test-instance"
    def get_group_id(self): return "group-1"
    def get_session_id(self): return "group-1"
    def get_sender_id(self): return "sender-1"
    def get_sender_name(self): return "Sender"
    def get_self_id(self): return "bot-1"
    def is_private_chat(self): return False
    def set_extra(self, key, value): self.extras[key] = value

async def check_installation(installed_name):
    """以给定安装名加载插件并走一次解析入口，返回接收器类型供隔离断言使用。"""
    package_name = "data.plugins." + installed_name
    spec = importlib.util.spec_from_file_location(
        package_name,
        plugin_root / "__init__.py",
        submodule_search_locations=[str(plugin_root)],
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = package
    spec.loader.exec_module(package)
    main = __import__(package_name + ".main", fromlist=["main"])
    # 在独立临时目录模拟公开 StarTools，核对生产路径和三个群聊回调。
    directory = tempfile.TemporaryDirectory()
    star_api.StarTools = types.SimpleNamespace(
        get_data_dir=lambda name: Path(directory.name) / name
    )
    # 即使配置中残留私聊开关，加载插件也不能构造私聊接收器或订阅私聊。
    plugin = main.ChatPlusPlugin(object(), {"private_chat": {"enabled": True}})
    registrations = {
        name: fn.event_registration for name, fn in vars(main.ChatPlusPlugin).items()
        if hasattr(fn, "event_registration")
    }
    group = event_api.filter.EventMessageType.GROUP_MESSAGE
    assert registrations == {
        "command_filter_handler": (group, sys.maxsize),
        "collect_group_history": (group, sys.maxsize - 2),
        "on_group_message": (group, -sys.maxsize),
    }, registrations
    assert not hasattr(plugin, "private_receiver")
    assert package_name + ".private_chat" not in sys.modules
    assert type(plugin.group_receiver).__module__ == package_name + ".group_chat.entry"
    event = Event()
    event.unified_msg_origin = "test-instance:GroupMessage:group-1"
    await plugin.command_filter_handler(event)
    assert await plugin.collect_group_history(event) is None
    assert [item async for item in plugin.on_group_message(event)] == []
    # ready 标记只证明解析已完成；本脚本没有连接 LLM，也没有执行平台发送。
    assert event.extras["_chat_plus_reply_ready"] is True
    assert "package import smoke" in event.extras["_chat_plus_parsed_message"]
    private = Event()
    private.unified_msg_origin = "test-instance:FriendMessage:sender-1"
    private.get_group_id = lambda: ""
    private.is_private_chat = lambda: True
    # 记录读取次数。平台回调会捕获异常，因此不能只靠抛错判断是否读过正文。
    reads = []
    def unexpected_read():
        reads.append(True)
        return ""
    private.get_messages = private.get_message_str = unexpected_read
    for name in registrations:
        # 低优先级回调由宿主按异步生成器消费，私聊不能产出任何回复。
        if name == "on_group_message":
            assert [item async for item in plugin.on_group_message(private)] == []
        else:
            assert await getattr(plugin, name)(private) is None
    assert not reads
    assert not private.extras
    module = __import__(package_name + ".common.storage.cache_message_repository",
                        fromlist=["CacheMessageRepository"])
    repo = module.CacheMessageRepository()
    assert repo.count("group", event.unified_msg_origin) == 1
    assert repo.count("private", private.unified_msg_origin) == 0
    assert not repo.path_for("private", private.unified_msg_origin).parent.exists()
    assert len(list(Path(directory.name).glob("*/full_history/*/*.sqlite3"))) == 1
    await plugin.terminate()
    directory.cleanup()
    return type(plugin.group_receiver)

async def main():
    """同一源码加载为两个安装包，类型必须各自归属，不能共享顶层模块缓存。"""
    first = await check_installation("renamed_chat_plus")
    second = await check_installation("another_chat_plus")
    assert first is not second

asyncio.run(main())
assert sys.path == original_sys_path
assert not any(name in sys.modules for name in ("common", "group_chat", "private_chat"))
print("package import smoke: 2 isolated installations passed")
'''


class PluginImportTests(unittest.TestCase):
    """同时验证实际导入流程和源码中不得重新引入的绝对导入模式。"""

    def test_standard_loader_imports_arbitrary_installation_names(self) -> None:
        """隔离运行两种安装名，确认入口可解析且没有 sys.path 修改或顶层模块泄漏。"""
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _IMPORT_SMOKE_SCRIPT, str(_PLUGIN_ROOT)],
            cwd=_PLUGIN_ROOT.parent,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        self.assertIn("2 isolated installations passed", completed.stdout)

    def test_production_imports_stay_inside_plugin_package(self) -> None:
        """扫描生产 AST，禁止包内顶层绝对导入。内部兼容仅允许响应和工具身份两处已核验委托。"""
        internal_roots = {"common", "group_chat", "private_chat"}
        for path in _PLUGIN_ROOT.rglob("*.py"):
            if path.relative_to(_PLUGIN_ROOT).parts[0] == "tests":
                continue
            with self.subTest(module=str(path.relative_to(_PLUGIN_ROOT))):
                tree = ast.parse(path.read_text(encoding="utf-8-sig"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.level == 0:
                        self.assertNotIn((node.module or "").split(".")[0], internal_roots)
                        if (node.module or "").startswith("astrbot.core"):
                            approved = {
                                "common/platform/response_bridge.py": (
                                    "astrbot.core.astr_agent_runtime.hooks", ["MainAgentHooks"]),
                                "common/platform/tool_catalog.py": (
                                    "astrbot.core.utils.plugin_scope", ["plugin_scope"]),
                            }
                            self.assertEqual(approved.get(path.relative_to(_PLUGIN_ROOT).as_posix()),
                                             (node.module, [name.name for name in node.names]))
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn(alias.name.split(".")[0], internal_roots)
                            self.assertFalse(alias.name.startswith("astrbot.core"))
