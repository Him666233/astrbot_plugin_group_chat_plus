"""把结构化转发节点一次性格式化为最终文本。

本模块是唯一生成节点结构冒号的地方。正文和 notices 在进入这里前始终分离，因此 URL、
引用正文或用户文字中的冒号都不会影响系统说明的位置。
"""

from __future__ import annotations

from typing import Any

from .forward_context import forward_bool
from .forward_models import ForwardNodeResult
from .placeholders import UNKNOWN_GROUP_ID, UNKNOWN_GROUP_NAME, UNKNOWN_ID, UNKNOWN_USER
from .sender_parser import normalize_role_label, parse_sender_display
from .timestamp_parser import format_timestamp_or_unknown
from .value_reader import safe_metadata_atom


def format_forward_node(
    result: ForwardNodeResult,
    *,
    self_id: Any = "",
    self_name: Any = "",
    config: Any = None,
    depth: int = 0,
) -> str:
    """生成一个节点块；系统说明全部位于唯一结构冒号左侧。"""

    metadata = result.metadata
    sender_name = safe_metadata_atom(metadata.sender_name) or UNKNOWN_USER
    sender_id = safe_metadata_atom(metadata.sender_id) or UNKNOWN_ID
    sender_role = safe_metadata_atom(normalize_role_label(metadata.sender_role))
    environment_name = safe_metadata_atom(metadata.environment_name) or UNKNOWN_GROUP_NAME
    environment_id = safe_metadata_atom(metadata.environment_id) or UNKNOWN_GROUP_ID
    prefix_parts: list[str] = []
    if forward_bool(config, "include_node_timestamp"):
        prefix_parts.append(f"[{format_timestamp_or_unknown(metadata.timestamp)}]")
    if forward_bool(config, "include_node_sender"):
        prefix_parts.append(
            parse_sender_display(
                sender_name=sender_name,
                sender_id=sender_id,
                self_id=self_id,
                self_name=self_name,
            )
        )
    if forward_bool(config, "include_node_group_role") and sender_role:
        prefix_parts.append(f"[身份:{sender_role}]")
    if forward_bool(config, "include_node_environment_name"):
        prefix_parts.append(f"[环境:{environment_name}]")
    if forward_bool(config, "include_node_environment_id"):
        prefix_parts.append(f"[环境ID:{environment_id}]")
    if forward_bool(config, "include_node_system_notices"):
        for notice in sorted(result.notices, key=lambda item: item.slot_index):
            if notice.text:
                prefix_parts.append(notice.text.strip())

    body = str(result.body or "").strip() or "（空消息）"
    body_lines = body.splitlines() or ["（空消息）"]
    indent = "  " * max(int(depth), 0)
    continuation_indent = f"{indent}  "
    if not prefix_parts:
        if forward_bool(config, "include_structure_markers"):
            # 节点发送者、时间、环境和 notices 可以全部独立关闭；全局结构标记仍开启时，
            # 必须保留一个稳定节点边界，否则相邻两个多行节点会被模型误读成同一条消息。
            # 该标记仍由 formatter 统一生成结构冒号，不搜索或改写正文中的任何冒号。
            prefix_parts.append("[转发节点]")
        else:
            # 元数据、notices 与结构边界全部关闭时直接返回正文，不制造孤立的
            # “转发节点:”头；这是用户明确选择完全静默展示后的预期结果。
            return "\n".join(f"{indent}{line}" for line in body_lines)
    prefix = " ".join(part for part in prefix_parts if part).strip()
    lines = [f"{indent}{prefix}: {body_lines[0]}"]
    lines.extend(f"{continuation_indent}{line}" for line in body_lines[1:])
    return "\n".join(lines)


def format_forward_block(
    node_texts: list[str],
    *,
    config: Any = None,
    depth: int = 0,
    forwarder_name: Any = "",
    forwarder_id: Any = "",
    timestamp: Any = 0,
    omitted_nodes: int = 0,
) -> str:
    """格式化整个转发块；结构边界可配置关闭，节点本身仍不会丢失。"""

    indent = "  " * max(int(depth), 0)
    label = "嵌套转发" if depth > 0 else "转发"
    body = list(node_texts)
    if omitted_nodes > 0:
        body.append(f"{indent}[{label}节点超过配置限制，已省略 {omitted_nodes} 个节点]")
    if not body:
        body.append(f"{indent}（转发内容为空或解析失败）")
    if not forward_bool(config, "include_structure_markers"):
        return "\n".join(body)

    header_parts = [f"[{label}消息]"]
    if forwarder_name or forwarder_id:
        display = safe_metadata_atom(forwarder_name) or "未知转发者"
        identity = safe_metadata_atom(forwarder_id) or "未知ID"
        header_parts.append(f"转发者:{display}(ID:{identity})")
    if timestamp:
        header_parts.append(f"转发时间:{format_timestamp_or_unknown(timestamp)}")
    return (
        f"{indent}{' '.join(header_parts)}\n"
        f"{indent}--- {label}内容 ---\n"
        f"{chr(10).join(body)}\n"
        f"{indent}--- {label}结束 ---"
    )
