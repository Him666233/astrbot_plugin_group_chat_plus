"""区分宿主与插件版本。可选内部接口只在实际核验过的 Core 上使用。"""

from ..utils.logging import log_detail

VERIFIED_HOSTS = frozenset({"4.30.4", "4.30.5"})


def core_version() -> str | None:
    """4.30.5 新增公开查询。旧版没有该函数，才读取根包原有的版本字段。

    不从目录名、WebUI 版本或字符串前缀猜测。公开接口失效时保守降级，
    不能用备用版本覆盖运行时报告的未知版本或预发行版。
    """

    try:
        from astrbot.api import util

        if hasattr(util, "get_astrbot_version"):
            value = util.get_astrbot_version()
        else:
            from astrbot import __version__

            value = __version__
        if type(value) is str and value.strip():
            return value.strip()
    except Exception as exc:
        log_detail(None, "[ChatPlus] 无法核实 AstrBot Core 版本，跳过内部适配，原因=%s", type(exc).__name__)
    return None


def supports_native_bridges() -> bool:
    """响应委托和插件工具身份使用同一份核验名单，调用点仍要检查所需能力。"""

    return core_version() in VERIFIED_HOSTS
