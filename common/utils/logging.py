"""跨解析与处理管线复用的日志辅助工具。

日志只用于观测，不能成为消息解析正确性的依赖。测试代理、关闭中的 handler 或第三方
logger 既可能在读取 logger.info 属性时抛错，也可能在真正写入时抛错；本模块把这两个
边界统一隔离。后续若增加统一前缀、结构化字段或调试开关包装，也应继续放在这里，
避免群聊、私聊与公共解析器各自维护重叠且不完整的日志工具。

级别配比约定（全项目统一，新增日志必须遵守）:

1. warning / error / exception 表示真实报错、可恢复降级或最终兜底失败，
   必须始终可见。exception 仅提取安全的调用位置并以 error 发送，不附原始异常链。
2. 启停、配置生效和恢复汇总始终使用 info。逐条流程、良性回退与逐槽降级使用 info，只有开启
   runtime.debug_log（详细日志开关）时才输出，避免默认运行时的日志污染。
3. 全项目不使用 debug 级别：AstrBot 平台对 debug 级别的展示不稳定，因此详细
   日志统一走 info。
"""

from __future__ import annotations

import sys
from typing import Any

from .log_context import current_event_log

_DETAIL_ENABLED = False
"""详细日志开关；由入口在初始化/热更新时通过 configure_logging 同步。"""

_RUNTIME_LOGGER: Any = None
"""运行期 logger；公共解析层没有 logger 参数时使用它作为回退目标。"""


def configure_logging(*, detail_enabled: bool = False, logger: Any = None) -> None:
    """同步详细日志开关并注册运行期 logger。

    入口应在插件初始化与配置热更新时调用；公共解析层的 log_detail /
    log_always 在调用方没有显式 logger 时会回退到这里的注册值。

    参数:
        detail_enabled: runtime.debug_log 的当前值。
        logger: 插件运行期 logger；为 None 时保留已注册值，避免测试替身互相覆盖。
    """

    global _DETAIL_ENABLED, _RUNTIME_LOGGER
    _DETAIL_ENABLED = bool(detail_enabled)
    if logger is not None:
        _RUNTIME_LOGGER = logger


def detail_logging_enabled() -> bool:
    """返回当前详细日志开关状态。"""

    return _DETAIL_ENABLED


def _resolve_logger(logger: Any) -> Any:
    """显式 logger 缺省时回退到入口注册的运行期 logger。"""

    return logger if logger is not None else _RUNTIME_LOGGER


def log_summary(logger: Any, message: str, *args: Any) -> bool:
    """只给启停、配置生效与恢复汇总使用。逐条正常流程必须使用 log_detail。"""

    return log_safely(logger, "info", message, *args)


def _error_location(error: BaseException, *, location: bool) -> str:
    """普通告警只显示异常类别。详细过程和最终失败另带末端函数行号。"""

    kind = type(error).__name__
    frame = error.__traceback__
    if not location or frame is None:
        return kind
    while frame.tb_next is not None:
        frame = frame.tb_next
    return f"{kind} @ {frame.tb_frame.f_code.co_name}:{frame.tb_lineno}"


def log_safely(
    logger: Any,
    level: str,
    message: str,
    *args: Any,
) -> bool:
    """尽力写一条日志；任何 logger 代理异常都返回 False 而不影响业务结果。

    模板与字段由调用方选择，异常对象统一转为安全位置。标准 logger.exception 会自动
    附加异常链，故在此转换为 error。仅接受明确列出的级别，禁止动态绕到 DEBUG。
    """

    if level not in ("info", "warning", "error", "exception"):
        return False
    try:
        trace = current_event_log()
        if trace is not None:
            message = f"[事件 {trace.number}] {message}"
        if level == "exception":
            level = "error"
            error = sys.exception()
            if error is not None and not any(isinstance(arg, BaseException) for arg in args):
                message += " (%s)"
                args = (*args, error)
        args = tuple(
            _error_location(arg, location=level != "warning") if isinstance(arg, BaseException) else arg
            for arg in args
        )
        if level == "warning" and trace is not None:
            # 同一事件的预扫描、采集与打包可能遇到同一字段故障。只合并相同的安全摘要，
            # 不合并不同阶段和最终错误。详细模式仍可逐次追踪。
            if all(type(arg) in (str, int, bool, float) for arg in args):
                key = (message, args)
                if key in trace.warned:
                    if not _DETAIL_ENABLED:
                        return True
                    level = "info"
                trace.warned.add(key)
        method = getattr(_resolve_logger(logger), level, None)
        if not callable(method):
            return False
        method(message, *args)
    except Exception:
        # 远程日志连接、格式化器或正在关闭的 handler 失败时，业务产物已经存在且必须保留。
        return False
    return True


def log_detail(logger: Any, message: str, *args: Any) -> bool:
    """写一条详细/诊断日志（info 级）；未开启详细日志时直接跳过。

    良性回退、逐槽降级与正常流程观测都应走本函数：只有开启 runtime.debug_log
    才真正写入，因此默认运行不会被刷屏，排查时又能看到完整降级轨迹。
    AstrBot 平台对 debug 级别展示不稳定，因此详细日志统一使用 info。

    返回 True 表示未因 logger 代理异常而失败（被开关跳过同样视为成功）。
    """

    if not _DETAIL_ENABLED:
        return True
    return log_safely(logger, "info", message, *args)


def log_always(logger: Any, level: str, message: str, *args: Any) -> bool:
    """写一条必须始终可见的日志（warning/error/exception）。

    与 log_detail 相反，本函数不受详细日志开关控制，专用于真实报错、可恢复
    降级与最终兜底失败。logger 缺省时使用入口注册的运行期 logger。
    """

    if level not in ("warning", "error", "exception"):
        return False
    return log_safely(logger, level, message, *args)
