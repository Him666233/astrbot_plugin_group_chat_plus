"""有明确恢复信号的持续性故障。范围只参与计数，不输出会话标识或异常原文。"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from typing import Any
from weakref import ref

from .log_context import current_event_log
from .logging import _resolve_logger, log_always, log_detail, log_summary


@dataclass(slots=True)
class _Alert:
    """只弱引用原日志对象，避免重载后复用旧对象地址导致误报恢复。"""

    reported_at: float
    owner: ref
    total: int = 1
    pending: int = 0


# 在事件循环线程同步更新，旧故障没有恢复信号也不会无限增长。
_alerts: OrderedDict[tuple, _Alert] = OrderedDict()
_MAX_ALERTS = 256
_REPORT_SECONDS = 60
_REPORT_COUNT = 100


def log_degradation(
    logger: Any, capability: str, scope: str | None, reason: str, *args: Any,
) -> None:
    """每次尝试可详细追踪，同事件同原因只计一次。首次、满一批或持续一分钟再提醒。"""

    log_detail(logger, "[ChatPlus] %s 降级，" + reason, capability, *args)
    # 不让平台提供的 str 子类借哈希或相等比较影响业务。单独核验不沿用其他回调的告警。
    if type(scope) is not str:
        log_always(logger, "warning", "[ChatPlus] %s 降级，" + reason, capability, *args)
        return
    target = _resolve_logger(logger)
    key = (id(target), capability, scope)
    trace = current_event_log()
    if trace is not None:
        occurrence = (key, reason)
        if occurrence in trace.warned:
            return
        trace.warned.add(occurrence)
    now = monotonic()
    alert = _alerts.get(key)
    if alert is None or alert.owner() is not target:
        try:
            owner = ref(target)
        except TypeError:
            # 不可弱引用的代理仍能正常报告故障，不跨事件猜测它的身份。
            log_always(logger, "warning", "[ChatPlus] %s 降级，" + reason, capability, *args)
            return
        if len(_alerts) >= _MAX_ALERTS:
            _alerts.popitem(last=False)
        _alerts[key] = _Alert(now, owner)
        log_always(logger, "warning", "[ChatPlus] %s 降级，" + reason, capability, *args)
        return
    _alerts.move_to_end(key)
    alert.total += 1
    alert.pending += 1
    if alert.pending >= _REPORT_COUNT or now - alert.reported_at >= _REPORT_SECONDS:
        log_always(logger, "warning", "[ChatPlus] %s 持续降级，新增 %d 次，累计 %d 次，" + reason,
                   capability, alert.pending, alert.total, *args)
        alert.pending = 0
        alert.reported_at = now


def log_recovery(logger: Any, capability: str, scope: str | None) -> None:
    """仅在同一来源的同一能力确实恢复后汇总，普通成功路径无输出。"""

    if type(scope) is not str:
        return
    target = _resolve_logger(logger)
    alert = _alerts.pop((id(target), capability, scope), None)
    if target is not None and alert is not None and alert.owner() is target:
        log_summary(logger, "[ChatPlus] %s 已恢复，此前累计降级 %d 次", capability, alert.total)
