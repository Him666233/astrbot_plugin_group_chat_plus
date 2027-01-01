"""根据 AstrBot 实际配置预留 Dashboard 端口，不发起网络连接或 DNS 查询。"""

import os
from collections.abc import Mapping
from ipaddress import IPv4Address, IPv6Address, ip_address


def _port_number(value) -> int | None:
    if type(value) not in (int, str):
        return None
    try:
        number = int(value)
    except ValueError:
        return None
    return number if 1 <= number <= 65535 else None


def _bind_address(host) -> IPv4Address | IPv6Address | str | None:
    if not isinstance(host, str):
        return None
    name = host.strip().removesuffix(".")
    if not name or "/" in name or any(c.isspace() or c == "\0" for c in name):
        return None
    if name.lower() == "localhost":
        return IPv4Address("127.0.0.1")
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    try:
        address = ip_address(name)
    except ValueError:
        return None if ":" in name else name
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def dashboard_port_conflict(context, host: str, port: int) -> bool:
    """判断插件先启动时，是否可能阻止平台 Dashboard 使用同一端口。"""
    try:
        # 无 UMO 时获得全局默认配置。桌面启动器已将监听设置传给后端环境。
        dashboard = context.get_config().get("dashboard", {})
    except (AttributeError, TypeError):
        dashboard = {}
    if not isinstance(dashboard, Mapping) or not dashboard.get("enable", True):
        return False

    # 与 AstrBotDashboard.run 的优先级一致，不依赖插件的桌面端识别结果。
    dashboard_port = _port_number(
        os.environ.get("DASHBOARD_PORT")
        or os.environ.get("ASTRBOT_DASHBOARD_PORT")
        or dashboard.get("port", 6185)
    )
    if dashboard_port is None or dashboard_port != _port_number(port):
        return False

    panel = _bind_address(host)
    if panel is None:
        return False
    # 平台总是先探测 127.0.0.1，即使 Dashboard 配置的是其他地址。
    # 未解析的插件主机名也可能指向此地址，同端口时优先保留管理入口。
    if isinstance(panel, str) or panel in (
        IPv4Address("127.0.0.1"),
        IPv4Address("0.0.0.0"),
    ):
        return True

    target = _bind_address(
        os.environ.get("DASHBOARD_HOST")
        or os.environ.get("ASTRBOT_DASHBOARD_HOST")
        or dashboard.get("host", "0.0.0.0")
    )
    if target is None:
        return False
    if isinstance(target, str):
        # Hypercorn 对非 IPv6 字面量使用 IPv4 套接字，无法排除同一 IPv4 绑定。
        return panel.version == 4
    if target.version != panel.version:
        # Hypercorn 的 :: 在部分系统上会同时绑定 IPv4。插件 aiohttp 的
        # IPv6 套接字由 asyncio 限定为 IPv6，不会占用平台的 IPv4 地址。
        return target.version == 6 and target.is_unspecified
    return target == panel or target.is_unspecified or panel.is_unspecified
