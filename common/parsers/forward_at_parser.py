"""转发节点内部单个 At 槽位的原位解析。"""

from __future__ import annotations

from typing import Any

from .at_target_resolver import resolve_at_target
from .forward_context import forward_bool
from .forward_models import ForwardNotice, ForwardNodeMetadata
from .placeholders import UNKNOWN_ID, UNKNOWN_USER
from .value_reader import safe_metadata_atom


async def parse_forward_at_segment(
    at_segment: Any,
    *,
    slot_index: int,
    metadata: ForwardNodeMetadata,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    config: Any = None,
) -> tuple[str, list[ForwardNotice]]:
    """返回结构化 At 正文和可选节点级历史说明。"""

    target = await resolve_at_target(
        at_segment,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        environment_id=metadata.environment_id,
        include_role=forward_bool(config, "include_at_group_role"),
    )
    if target.is_all:
        body = "[At:all|全体成员]"
        target_label = "全体成员"
    else:
        target_id = safe_metadata_atom(target.target_id) or UNKNOWN_ID
        display_name = safe_metadata_atom(target.target_name) or UNKNOWN_USER
        if target.is_self:
            display_name = f"{display_name}(你)"
        parts = [f"At:{target_id}", display_name]
        if target.role:
            parts.append(safe_metadata_atom(target.role))
        body = f"[{'|'.join(parts)}]"
        target_label = f"{display_name}(ID:{target_id})"

    notices: list[ForwardNotice] = []
    if forward_bool(config, "include_node_system_notices"):
        sender = safe_metadata_atom(metadata.sender_name or metadata.sender_id) or "未知发送者"
        notices.append(
            ForwardNotice(
                slot_index=slot_index,
                text=f"[转发记录中的历史@说明（未验证）: {sender} @ {target_label}]",
            )
        )
    return body, notices
