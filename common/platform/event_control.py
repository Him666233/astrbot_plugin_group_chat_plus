"""平台事件处理权。只在自己的活跃回调中决策，不取消外部任务，不克隆或重投事件。"""

from ..utils.log_alerts import log_degradation, log_recovery
from ..utils.logging import log_always, log_detail


def suppress_default(event, logger) -> bool:
    """优先公开方法。旧版字段仅在原本存在时可用，不能凭空写属性推断成功。"""

    try:
        event.should_call_llm(True)
        if getattr(event, "call_llm", True) is True:
            log_detail(logger, "[ChatPlus] 已通过公开接口禁止默认模型")
            return True
    except Exception as exc:
        log_detail(logger, "[ChatPlus] 公开模型控制不可用，检查已有兼容字段，原因=%s", type(exc).__name__)
    try:
        if type(event.call_llm) is bool:
            event.call_llm = True
            if event.call_llm is True:
                log_detail(logger, "[ChatPlus] 采用既有 call_llm 兼容字段")
                return True
    except Exception as exc:
        log_detail(logger, "[ChatPlus] 兼容字段不可用，原因=%s", type(exc).__name__)
    log_always(logger, "error", "[ChatPlus] 无法验证默认模型控制权，本插件停止竞争")
    return False


def keep_default_suppressed(event, logger):
    """仅对已接管的原事件复核。其他回调可能重置开关，禁止改写其显式模型请求。"""

    try:
        if event.call_llm is True:
            return True
    except Exception as exc:
        log_detail(logger, "[ChatPlus] 读取默认模型开关失败，改用公开接口，原因=%s", type(exc).__name__)
    return suppress_default(event, logger)


def stop_downstream(event, logger):
    """只阻止尚未开始的后续处理器。不能取消已经执行的过滤器或独立请求。"""

    try:
        if not event.is_stopped():
            event.stop_event()
        if event.is_stopped():
            log_detail(logger, "[ChatPlus] 未放行当前事件，已结束后续传播")
            return
    except Exception as exc:
        log_detail(logger, "[ChatPlus] 无法确认平台传播状态，原因=%s", type(exc).__name__)
    log_always(logger, "error", "[ChatPlus] 平台无法确认传播终止，请检查处理器组合")


def compatible_profile(context, event, logger) -> bool:
    """4.30 的内置主动回复可显式启动模型，分段设置会拆成多次交付。不要修改宿主配置。"""

    try:
        config = context.get_config(umo=event.unified_msg_origin)
        active = config.get("provider_ltm_settings", {}).get("active_reply", {}).get("enable", False)
        segmented = config.get("platform_settings", {}).get("segmented_reply", {}).get("enable", False)
        if not active and not segmented:
            log_recovery(logger, "平台群设置", event.unified_msg_origin)
            return True
        log_degradation(
            logger, "平台群设置", event.unified_msg_origin, "接管群须关闭平台主动回复和分段发送，本轮只收集"
        )
    except Exception as exc:
        log_always(
            logger, "warning", "[ChatPlus] 无法核实平台设置，本轮只收集，原因=%s", type(exc).__name__
        )
    return False


def uncontested(event):
    """显式请求不受默认模型开关控制，无法确认时不交付。"""

    try:
        return (
            not event.is_stopped()
            and not getattr(event, "_has_send_oper", False)
            and event.get_extra("provider_request") is None
            and event.get_result() is None
        )
    except Exception:
        # 属性可能来自第三方事件代理。读取失败时不接管，已经接管的事件也不能放行。
        return False
