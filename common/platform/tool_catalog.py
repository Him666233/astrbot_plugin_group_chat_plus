"""发现平台已注册且经过权限包装的工具。只筛选副本，不增删全局注册项。"""

from collections import Counter
from contextlib import nullcontext

from ..utils.logging import log_always, log_detail
from .host_version import supports_native_bridges

_RESERVED = frozenset(
    {
        "send_text",
        "adjust_weight",
        "set_advice",
        "send_message",
        "send_message_to_user",
        "future_task",
        "spawn_agent",
        "transfer_to_agent",
        "send_file",
        "send_image",
    }
)


def _selected(selection, ref, name):
    """兼容旧名称列表与 4.30 的来源分组。空列表明确禁止外部工具。"""

    if selection is None:
        return True
    for entry in selection:
        if isinstance(entry, str) and entry == name:
            return True
        if (
            isinstance(entry, dict)
            and entry.get("kind") == "tool"
            and entry.get("source") == ref.source
            and entry.get("source_id") == ref.source_id
            and "items" in entry
        ):
            # 4.30.4 的 SourceSelectionGroup 要求显式 items。只有明确的 null 表示全部。
            names = entry["items"]
            if names is None or (
                isinstance(names, (tuple, list))
                and all(type(value) is str and value for value in names)
                and ref.name in names
            ):
                return True
    return False


def _permitted(context, event, item, cfg, persona):
    """只从包装后的公开候选中选取，未知来源或没有真实权限上下文时拒绝。"""

    if (
        item.name not in cfg.allowed_tools
        or item.name in _RESERVED
        or not item.active
        or not callable(getattr(item, "call", None))
        or getattr(item, "is_background_task", False)
    ):
        return False
    ref = getattr(item, "resource_ref", None)
    if not ref or ref.kind != "tool" or not _selected(persona.tools, ref, item.name):
        return False
    # 4.30.5 已镜像后台标记，4.30.4 仍须读原对象。执行永远走包装后的 call。
    if getattr(getattr(item, "_wrapped", None), "is_background_task", False):
        return False
    if ref.name != item.name or not _local_schema(item.parameters):
        return False
    if ref.source == "astrbot":
        return cfg.enable_platform_tools and not getattr(item, "handler_module_path", None)
    if ref.source != "plugin" or not ref.source_id:
        return False
    selected = event.plugins_name
    for star in context.get_all_stars():
        if star.plugin_id != ref.source_id or not star.activated:
            continue
        if star.reserved:
            return cfg.enable_platform_tools
        if not cfg.enable_plugin_tools:
            return False
        return selected is None or (
            isinstance(selected, list)
            and all(type(name) is str and name for name in selected)
            and (selected == ["*"] or star.name in selected)
        )
    return False


def _local_schema(schema):
    """仅允许本地可验证的参数声明。拒绝会使校验器向外部获取定义的引用。"""

    if not isinstance(schema, dict) or schema.get("type", "object") != "object":
        return False
    stack = [schema]
    visited = set()
    while stack:
        node = stack.pop()
        if id(node) in visited:
            continue
        visited.add(id(node))
        if isinstance(node, dict):
            if any(key in node for key in ("$ref", "$dynamicRef", "$recursiveRef")):
                return False
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return True


def owner_scope(tool):
    """平台调用插件工具时临时进入工具所属插件作用域，不能借用 Chat Plus 的数据身份。"""

    if tool.resource_ref.source == "astrbot":
        return nullcontext()
    if not supports_native_bridges():
        raise ValueError("宿主工具作用域尚未核验")
    from astrbot.core.utils.plugin_scope import plugin_scope

    return plugin_scope(tool.resource_ref.source_id)


def available(context, event, cfg, persona, logger):
    """模型名冲突时全部移除，避免相同名字在平台重载后指向别的插件。"""

    if (
        not cfg.allowed_tools
        or not cfg.max_external_calls
        or not (cfg.enable_plugin_tools or cfg.enable_platform_tools)
    ):
        return {}
    try:
        raw = list(context.get_llm_tool_manager().get_registered_tools())
        counts = Counter(t.name for t in raw)
        scoped = supports_native_bridges()
        if not scoped:
            log_detail(logger, "[ChatPlus] 当前宿主未核验工具作用域，跳过插件来源工具")
        result = {
            t.name: t
            for t in sorted(raw, key=lambda t: t.name)
            if counts[t.name] == 1
            and (scoped or getattr(getattr(t, "resource_ref", None), "source", None) == "astrbot")
            and _permitted(context, event, t, cfg, persona)
        }
        log_detail(logger, "[ChatPlus] 工具授权筛选，注册=%d，可用=%d", len(raw), len(result))
        return result
    except Exception as exc:
        log_always(
            logger,
            "warning",
            "[ChatPlus] 外部工具目录不可用，只保留本轮自有工具，原因=%s",
            type(exc).__name__,
        )
        return {}


def unchanged(before, after) -> bool:
    """管理器可每次产生新包装。比对来源、声明和原有注册对象，不复用失效句柄。"""

    return (
        after is not None
        and before.resource_ref == after.resource_ref
        and before.parameters == after.parameters
        and getattr(before, "_wrapped", before) is getattr(after, "_wrapped", after)
    )
