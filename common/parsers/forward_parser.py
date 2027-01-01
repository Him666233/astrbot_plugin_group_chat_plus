"""合并转发公共兼容门面。

具体职责已经拆分到来源读取、平台拉取、节点归一化、身份富化、槽位解析和格式化模块。
本文件只保留公共 API、递归保护和节点级编排，避免再次形成巨型解析器。
"""

from __future__ import annotations

from typing import Any

from .forward_context import (
    bounded_forward_output,
    ensure_forward_context,
    forward_bool,
    forward_limit,
    max_forward_depth,
)
from .forward_fetcher import fetch_forward_nodes
from .forward_formatter import format_forward_block
from .forward_node_parser import parse_forward_node
from .forward_source_reader import coerce_nodes_list, read_forward_source
from .parser_runtime import ParserRuntime
from .placeholders import FORWARD_UNKNOWN, NESTED_FORWARD_UNKNOWN
from .value_reader import normalize_id, safe_int
from ..utils.logging import log_always, log_detail


FORWARD_DISABLED_PLACEHOLDER = "[转发消息]（解析已禁用）"
FORWARD_CYCLE_PLACEHOLDER = "[转发消息]（检测到循环引用，已停止展开）"


def create_forward_parse_context() -> dict[str, Any]:
    """创建引用/转发共享的缓存、预算和递归保护上下文。"""

    return ensure_forward_context({})


async def parse_forward_segment(
    forward_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    forwarder_name: Any = "",
    forwarder_id: Any = "",
    timestamp: Any = 0,
    include_sender: bool = True,
    include_timestamp: bool = True,
    max_depth: int | None = None,
    depth: int | None = None,
    parse_context: dict[str, Any] | None = None,
    forward_message_config: Any = None,
    runtime: ParserRuntime | None = None,
) -> str:
    """解析 Forward/Node/Nodes/dict/list/JSON，并兼容旧零散参数入口。"""

    config = forward_message_config
    if config is None and runtime is not None:
        config = getattr(runtime, "forward_message_config", None)
    if not forward_bool(config, "enabled"):
        # 禁用必须在读取 ID 或调用平台 API 前返回，保证零 API 且原槽位有稳定占位。
        return FORWARD_DISABLED_PLACEHOLDER

    resolved_self_id = self_id or (getattr(runtime, "self_id", "") if runtime else "")
    resolved_self_name = self_name or (getattr(runtime, "self_name", "") if runtime else "")
    resolved_call_action = call_action or (getattr(runtime, "call_action", None) if runtime else None)
    context = ensure_forward_context(
        parse_context
        if isinstance(parse_context, dict)
        else (getattr(runtime, "parse_context", None) if runtime else None)
    )
    effective_max_depth = max_forward_depth(config, max_depth)
    current_depth = _resolve_forward_depth(runtime, depth)
    if current_depth > effective_max_depth:
        return _depth_limited_placeholder(current_depth)

    object_key = _inline_object_key(forward_segment)
    active_objects = context["active_inline_forward_objects"]
    if object_key is not None and object_key in active_objects:
        return FORWARD_CYCLE_PLACEHOLDER
    if object_key is not None:
        active_objects.add(object_key)

    try:
        try:
            nodes, forward_id = read_forward_source(forward_segment)
        except Exception as exc:
            # 来源整体不可读时 forward_id 一并缺失，补取路径不会触发；降级必须恒显。
            log_always(
                None,
                "warning",
                "[ChatPlus] 转发来源读取失败，已按缺失内容处理: %s",
                exc,
            )
            nodes, forward_id = None, ""

        resolved_forward_id = normalize_id(forward_id)
        active_ids = context["active_forward_ids"]
        active_id_key = (normalize_id(resolved_self_id), resolved_forward_id)
        if resolved_forward_id and active_id_key in active_ids:
            return FORWARD_CYCLE_PLACEHOLDER
        if resolved_forward_id:
            active_ids.add(active_id_key)
        try:
            if (
                nodes is None
                and resolved_forward_id
                and forward_bool(config, "fetch_missing_content")
            ):
                nodes = await fetch_forward_nodes(
                    resolved_call_action,
                    resolved_forward_id,
                    self_id=resolved_self_id,
                    parse_context=context,
                )
            if nodes is None:
                return _missing_forward_placeholder(current_depth)
            return await parse_forward_nodes(
                nodes,
                self_id=resolved_self_id,
                self_name=resolved_self_name,
                call_action=resolved_call_action,
                forwarder_name=forwarder_name,
                forwarder_id=forwarder_id,
                timestamp=timestamp,
                include_sender=include_sender,
                include_timestamp=include_timestamp,
                max_depth=effective_max_depth,
                depth=current_depth,
                parse_context=context,
                forward_message_config=config,
                runtime=runtime,
            )
        finally:
            # 退出当前递归帧才移除活动 ID；缓存仍保留，兄弟重复 ID 可重复渲染。
            if resolved_forward_id:
                active_ids.discard(active_id_key)
    finally:
        if object_key is not None:
            active_objects.discard(object_key)


async def parse_forward_nodes(
    nodes: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    forwarder_name: Any = "",
    forwarder_id: Any = "",
    timestamp: Any = 0,
    include_sender: bool = True,
    include_timestamp: bool = True,
    max_depth: int | None = None,
    depth: int = 0,
    parse_context: dict[str, Any] | None = None,
    forward_message_config: Any = None,
    runtime: ParserRuntime | None = None,
) -> str:
    """逐节点解析；节点数量、单节点异常和最终字符数都有独立边界。"""

    config = forward_message_config
    if config is None and runtime is not None:
        config = getattr(runtime, "forward_message_config", None)
    effective_max_depth = max_forward_depth(config, max_depth)
    current_depth = max(safe_int(depth), 0)
    if current_depth > effective_max_depth:
        return _depth_limited_placeholder(current_depth)

    context = ensure_forward_context(parse_context)
    normalized_nodes = coerce_nodes_list(nodes)
    if normalized_nodes is None:
        try:
            normalized_nodes, _ = read_forward_source(nodes)
        except Exception as exc:
            log_always(
                None,
                "warning",
                "[ChatPlus] 转发节点列表读取失败，已按缺失内容处理: %s",
                exc,
            )
            normalized_nodes = None
    if normalized_nodes is None:
        return _missing_forward_placeholder(current_depth)

    # 配置模型已夹紧；解析器仍按 schema 契约 1..200 再保护手工构造的异常配置对象。
    node_limit = forward_limit(config, "max_nodes", minimum=1, maximum=200)
    selected_nodes = list(normalized_nodes[:node_limit])
    omitted_nodes = max(len(normalized_nodes) - len(selected_nodes), 0)
    node_texts: list[str] = []
    for node_index, node in enumerate(selected_nodes):
        try:
            node_text = await parse_forward_node(
                node,
                runtime=runtime,
                self_id=self_id,
                self_name=self_name,
                call_action=call_action,
                parse_context=context,
                config=config,
                max_depth=effective_max_depth,
                depth=current_depth,
            )
        except Exception as exc:
            indent = "  " * current_depth
            node_text = f"{indent}[转发节点 {node_index + 1} 解析失败]: （无法读取该节点）"
            # 单节点失败只替换该节点占位、继续兄弟节点；转发记录里的坏节点可能高频
            # 触发，因此观测走详细日志。
            log_detail(
                None,
                "[ChatPlus] 转发节点解析失败: 第 %s 个节点: %s",
                node_index + 1,
                exc,
            )
        node_texts.append(node_text)

    rendered = format_forward_block(
        node_texts,
        config=config,
        depth=current_depth,
        forwarder_name=forwarder_name if include_sender else "",
        forwarder_id=forwarder_id if include_sender else "",
        timestamp=timestamp if include_timestamp else 0,
        omitted_nodes=omitted_nodes,
    )
    return bounded_forward_output(rendered, config)


def _resolve_forward_depth(runtime: ParserRuntime | None, explicit_depth: Any) -> int:
    """节点帧保存的是当前 Forward 层数；遇到新的 Forward 才显式增加一层。"""

    if explicit_depth is not None:
        return max(safe_int(explicit_depth), 0)
    if runtime is not None and bool(getattr(runtime, "inside_forward", False)):
        return max(safe_int(getattr(runtime, "forward_depth", 0)), 0)
    return 0


def _inline_object_key(value: Any) -> int | None:
    """只跟踪可能形成 Python 自引用的容器/组件对象，标量不参与。"""

    if isinstance(value, (dict, list)):
        return id(value)
    if isinstance(value, (str, bytes, int, float, bool, type(None))):
        return None
    return id(value)


def _depth_limited_placeholder(depth: int) -> str:
    """超过嵌套层数时不继续调用 API。"""

    return f"{NESTED_FORWARD_UNKNOWN}（第 {depth} 层超过配置限制）"


def _missing_forward_placeholder(depth: int) -> str:
    """区分顶层和嵌套内容缺失占位。"""

    return NESTED_FORWARD_UNKNOWN if depth > 0 else FORWARD_UNKNOWN
