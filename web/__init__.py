"""Web 模块入口。依赖异常在加载可选的 Web 服务前即可使用。"""


class WebDependencyError(RuntimeError):
    """只报告已知依赖名和修复方法，不展开异常堆栈中的配置或凭据。"""

    def __init__(self, package: str):
        if package.startswith("argon2-cffi"):
            desktop_hint = f"桌面版请在 AstrBot 控制台的“安装 pip 库”中填写 {package}。"
        else:
            desktop_hint = "桌面打包版已内置此平台依赖，请修复或更新内置 Python 运行环境。"
        super().__init__(
            f"缺少或无法加载 {package}。{desktop_hint}"
            f'普通部署请在运行 AstrBot 的 Python 环境执行 python -m pip install "{package}"。'
            "完成后重载 Chat Plus，无需删除面板认证数据。"
        )


class WebAuthDataError(RuntimeError):
    """凭据记录损坏。固定提示，避免把数据文件内容带入日志。"""

    def __init__(self):
        super().__init__("Web 密码记录无法读取或格式无效，请核对插件数据目录 web_data/auth.json 及备份。")
