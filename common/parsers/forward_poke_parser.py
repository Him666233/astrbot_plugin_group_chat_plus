"""转发节点内部 Poke 组件的固定正文标记与未验证说明。"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .forward_context import forward_bool
from .forward_models import ForwardNotice, ForwardNodeMetadata
from .platform_api import fetch_group_member_info, fetch_stranger_info
from .poke_parser import extract_poke_target_id
from .sender_parser import normalize_role_label, parse_sender_display
from .value_reader import clean_text, first_non_empty, normalize_id, safe_metadata_atom


FORWARD_POKE_BODY = "[ComponentType.Poke]"


async def parse_forward_poke_segment(
    poke_segment: Any,
    *,
    slot_index: int,
    metadata: ForwardNodeMetadata,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    config: Any = None,
) -> tuple[str, list[ForwardNotice]]:
    """正文永远原位写固定标记；关系说明只写在节点结构冒号左侧。"""

    if not forward_bool(config, "include_node_system_notices"):
        # Poke 正文永远只是固定历史组件标记；目标名称、双方身份只存在于节点 notice。
        # notice 被关闭时直接返回，不能为最终不可见字段消耗成员/陌生人查询额度。
        return FORWARD_POKE_BODY, []

    _, data = normalize_segment(poke_segment)
    # Poke 多个目标别名必须一致；矛盾时失败关闭为空目标，不能按字段顺序随便选一个。
    target_id = extract_poke_target_id(poke_segment)
    target_name = clean_text(
        first_non_empty(data, ("target_name", "target_nickname", "nickname", "name"))
    )
    target_role = ""
    member_info: dict[str, Any] | None = None
    if target_id and metadata.environment_id and (
        not target_name or forward_bool(config, "include_poke_group_role")
    ):
        member_info = await fetch_group_member_info(
            call_action,
            group_id=metadata.environment_id,
            user_id=target_id,
            self_id=self_id,
            parse_context=parse_context,
        )
    if isinstance(member_info, dict):
        if not target_name:
            target_name = clean_text(
                first_non_empty(member_info, ("card", "nickname", "name", "display_name", "nick"))
            )
        if forward_bool(config, "include_poke_group_role"):
            target_role = normalize_role_label(member_info.get("role"))
    if target_id and not target_name:
        stranger_info = await fetch_stranger_info(
            call_action,
            user_id=target_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(stranger_info, dict):
            target_name = clean_text(
                first_non_empty(stranger_info, ("nickname", "name", "display_name", "nick"))
            )

    sender_text = parse_sender_display(
        sender_name=safe_metadata_atom(metadata.sender_name),
        sender_id=safe_metadata_atom(metadata.sender_id),
        self_id=self_id,
        self_name=self_name,
    )
    target_text = parse_sender_display(
        sender_name=safe_metadata_atom(target_name),
        sender_id=safe_metadata_atom(target_id),
        self_id=self_id,
        self_name=self_name,
    )
    if target_role:
        target_text = f"{target_text}[身份:{safe_metadata_atom(target_role)}]"
    if forward_bool(config, "include_poke_group_role") and metadata.sender_role:
        sender_text = f"{sender_text}[身份:{safe_metadata_atom(metadata.sender_role)}]"
    notice = ForwardNotice(
        slot_index=slot_index,
        text=(
            "[转发记录中的未验证戳一戳组件: "
            f"{sender_text} -> {target_text}]"
        ),
    )
    return FORWARD_POKE_BODY, [notice]
