"""未安装 AstrBot 时，为离线入口测试提供公开 Plain 组件的最小替身。

真实公开模块可导入时直接使用它；只有 AstrBot 包路径本身缺失才安装替身，
不吞掉真实依赖内部的导入错误。这些测试不代表真实平台的加载或消息收发验证。
"""

from __future__ import annotations

import sys
import types


try:
    from astrbot.api.message_components import Plain
except ModuleNotFoundError as exc:
    if exc.name not in {"astrbot", "astrbot.api", "astrbot.api.message_components"}:
        raise

    class Plain:
        """只实现接收入口需要的类型标记和文本字段，不模拟平台行为。"""

        type = "Plain"

        def __init__(self, text: str = "") -> None:
            self.text = text

    # 保留已存在的包对象，仅补测试所需的公开路径，避免覆盖其他用例的模块状态。
    astrbot = sys.modules.setdefault("astrbot", types.ModuleType("astrbot"))
    api = sys.modules.setdefault("astrbot.api", types.ModuleType("astrbot.api"))
    components = types.ModuleType("astrbot.api.message_components")
    components.Plain = Plain
    astrbot.api = api
    api.message_components = components
    sys.modules[components.__name__] = components
