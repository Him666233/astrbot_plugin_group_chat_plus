"""回复分区在 load_plugin_config 内一次性解析。错误设置不可恢复授权或增加删除量。"""

from collections.abc import Mapping
from dataclasses import fields, replace
from typing import Any

from .config_fields import parse_string_list, parse_switch
from .config_integer import parse_config_integer
from .logging import log_always

SECTIONS = {
    "takeover": "处理权与放行范围",
    "reply": "回复与运行限制",
    "queue": "串行排队",
    "scoring": "基础权重",
    "ai1": "AI1 消息分析",
    "ai2": "AI2 参与和回复",
    "compression": "两阶段工作过程摘要",
    "ai_history": "AI 回复大块与回看",
    "tools": "外部查询工具",
    "compatibility": "平台保存兼容",
}


def _value(spec, raw: Any):
    """每个字段按显式类型解析。无效的名字绝不能变成默认服务商。"""

    if type(spec.default) is bool:
        return parse_switch(raw)
    if type(spec.default) is int:
        number = parse_config_integer(raw, field=spec.name)
        low, high = spec.metadata["limits"]
        if not low <= number <= high:
            raise ValueError("整数越界")
        return number
    if type(spec.default) is tuple:
        return parse_string_list(raw)
    choices = spec.metadata["choices"]
    if not isinstance(raw, str) or len(raw) > (8000 if spec.metadata["widget"] == "text" else 256):
        raise ValueError("文本配置无效")
    text = raw.strip()
    if choices and text not in choices:
        raise ValueError("未知选项")
    if spec.name == "prompt" and not text:
        raise ValueError("摘要指令为空")
    return text


def _read_section(raw, path, defaults, old):
    """错误项以当前分区为单位隔离。保留数仅回退同侧旧值，禁止利用旧权限。"""

    invalid = set()
    if not isinstance(raw, Mapping):
        raw = {}
        invalid.add("*")
    values = {}
    for spec in fields(defaults):
        key = spec.name
        try:
            values[key] = _value(spec, raw.get(key, spec.default))
        except (TypeError, ValueError, OverflowError):
            invalid.add(key)
            values[key] = spec.default
            if key == "max_rounds" and old is not None:
                values[key] = old.max_rounds
    if "persona_name" in values and values["persona_mode"] == "named" and not values["persona_name"]:
        invalid.add("persona_name")
    if "max_rounds" in values:
        if values["trim_count"] > values["max_rounds"]:
            invalid.add("trim_count")
        if invalid.intersection({"*", "trim_count", "max_rounds"}):
            values["trim_count"] = 0
        if invalid.intersection({"*", "default_rounds"}):
            values["default_rounds"] = 0
    if invalid:
        log_always(
            None,
            "warning",
            "[ChatPlus] %s 设置异常，已限制相关操作，字段=%s",
            path,
            ",".join(sorted(invalid)),
        )
    return replace(defaults, **values), invalid


def read_reply_sections(data, side, defaults, previous):
    """同一份纯解析代码生成两套独立快照。权限错误按最小范围关闭。"""

    result = {}
    no_reply = False
    for key in SECTIONS:
        section = getattr(defaults, key)
        item, invalid = _read_section(
            data.get(key, {}),
            f"{side}.{key}",
            section,
            getattr(previous, key, None),
        )
        if invalid:
            if key == "compatibility":
                item = replace(section, **{spec.name: False for spec in fields(section)})
            elif key in ("takeover", "tools"):
                item = section
            elif key == "compression":
                item = replace(section, enabled=False)
            elif key != "ai_history":
                no_reply = True
        result[key] = item
    if no_reply:
        result["reply"] = replace(result["reply"], enabled=False)
        log_always(None, "warning", "[ChatPlus] %s 的回复参数有误，本次禁用自动回复", side)
    return result
