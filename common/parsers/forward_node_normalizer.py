"""把每一个转发节点独立归一化为元数据和正文组件列表。"""

from __future__ import annotations

from typing import Any

from .component_normalizer import Node, normalize_segments
from .forward_context import forward_limit
from .forward_models import ForwardNodeMetadata
from .forward_source_reader import extract_inline_nodes
from .sender_parser import resolve_sender_info
from .value_reader import clean_text, first_non_empty, normalize_id, safe_int
from ..utils.logging import log_detail


def normalize_forward_node(node: Any, config: Any = None) -> tuple[ForwardNodeMetadata, list[Any]] | None:
    """归一化单节点；任何字段失败只影响该字段，不修改原节点。"""

    candidate = _coerce_node_dict(node)
    if not isinstance(candidate, dict):
        return None
    candidate = _unwrap_node_data(candidate)

    try:
        sender = resolve_sender_info(data=candidate)
        sender_name = sender.name
        sender_id = sender.user_id
        sender_role = sender.group_role
    except Exception as exc:
        # 发送者 helper 遇到异常代理时，退回逐字段读取；正文仍可以继续解析。
        log_detail(None, "[ChatPlus] 转发节点发送者解析降级为逐字段读取: %s", exc)
        sender_data = candidate.get("sender") if isinstance(candidate.get("sender"), dict) else {}
        sender_name = clean_text(
            first_non_empty(sender_data, ("card", "nickname", "name"))
            or first_non_empty(candidate, ("nickname", "name", "user_name"))
        )
        sender_id = normalize_id(
            first_non_empty(sender_data, ("user_id", "uin", "qq", "id"))
            or first_non_empty(candidate, ("user_id", "uin", "qq"))
        )
        sender_role = clean_text(
            first_non_empty(sender_data, ("role", "group_role"))
            or first_non_empty(candidate, ("role", "group_role"))
        )

    metadata = ForwardNodeMetadata(
        sender_name=sender_name,
        sender_id=sender_id,
        timestamp=safe_int(first_non_empty(candidate, ("time", "timestamp", "date"))),
        sender_role=sender_role,
        environment_name=_extract_environment_name(candidate),
        environment_id=_extract_environment_id(candidate),
        message_id=normalize_id(first_non_empty(candidate, ("message_id", "id", "seq"))),
    )

    raw_content = None
    for key in ("message", "content", "chain", "origin", "raw_message"):
        if key in candidate and candidate.get(key) is not None:
            raw_content = candidate.get(key)
            break
    segments = normalize_node_segments(raw_content)
    # 单节点组件数在解析器内部再次硬夹紧到 1..500；配置层不是唯一信任边界。
    limit = forward_limit(
        config,
        "max_components_per_node",
        minimum=1,
        maximum=500,
    )
    if len(segments) > limit:
        omitted = len(segments) - limit
        segments = list(segments[:limit])
        segments.append(
            {
                "type": "text",
                "data": {"text": f"[转发节点组件超过配置限制，已省略 {omitted} 项]"},
            }
        )
    return metadata, segments


def normalize_node_segments(raw_content: Any) -> list[Any]:
    """优先按普通消息链解析；仅在其不可用时把节点集合包装为嵌套 Nodes 槽位。"""

    try:
        segments = normalize_segments(raw_content)
    except Exception as exc:
        log_detail(None, "[ChatPlus] 转发节点正文归一化失败，尝试嵌套节点兜底: %s", exc)
        segments = []
    if segments:
        return list(segments)
    try:
        nested_nodes = extract_inline_nodes(raw_content)
    except Exception as exc:
        # 兜底读取自身也可能因异常代理失败；此时节点正文按空处理。
        log_detail(None, "[ChatPlus] 转发节点嵌套兜底失败，节点正文按空处理: %s", exc)
        nested_nodes = None
    if nested_nodes is not None:
        return [{"type": "nodes", "data": {"content": nested_nodes}}]
    return []


def _coerce_node_dict(node: Any) -> dict[str, Any] | None:
    """把 AstrBot Node 或 dict 转成可读浅层字典。"""

    if isinstance(node, dict):
        return dict(node)
    if isinstance(node, Node):
        return {
            "sender": {
                "nickname": getattr(node, "name", "") or "",
                "user_id": getattr(node, "uin", "") or "",
            },
            "time": getattr(node, "time", 0) or 0,
            "message": list(getattr(node, "content", []) or []),
        }
    return None


def _unwrap_node_data(candidate: dict[str, Any]) -> dict[str, Any]:
    """剥离 type=node/data 外壳，并补回外层独有元数据。"""

    raw_data = candidate.get("data")
    if not isinstance(raw_data, dict):
        return dict(candidate)
    node_type = str(candidate.get("type", "") or "").strip().lower()
    if node_type != "node" and any(
        key in candidate for key in ("sender", "message", "content", "nickname", "user_id")
    ):
        return dict(candidate)
    merged = dict(raw_data)
    for key, value in candidate.items():
        if key not in {"type", "data"} and key not in merged:
            merged[key] = value
    return merged


def _extract_environment_id(candidate: dict[str, Any]) -> str:
    """读取节点自己的环境 ID，绝不使用当前外层聊天环境。"""

    group = candidate.get("group") if isinstance(candidate.get("group"), dict) else {}
    return normalize_id(
        first_non_empty(candidate, ("group_id", "environment_id", "guild_id", "channel_id"))
        or first_non_empty(group, ("group_id", "id", "guild_id", "channel_id"))
    )


def _extract_environment_name(candidate: dict[str, Any]) -> str:
    """读取节点自己的环境名称。"""

    group = candidate.get("group") if isinstance(candidate.get("group"), dict) else {}
    return clean_text(
        first_non_empty(candidate, ("group_name", "environment_name", "guild_name", "channel_name"))
        or first_non_empty(group, ("group_name", "name", "title"))
    )
