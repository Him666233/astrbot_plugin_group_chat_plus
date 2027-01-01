"""按节点自己的 ID/环境富化发送者与环境信息。"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .forward_context import forward_bool
from .forward_models import ForwardNodeMetadata
from .platform_api import fetch_group_info, fetch_group_member_info, fetch_stranger_info
from .sender_parser import normalize_role_label
from .value_reader import clean_text, first_non_empty


async def enrich_forward_node_identity(
    metadata: ForwardNodeMetadata,
    *,
    segments: list[Any] | None = None,
    call_action: Any,
    self_id: Any,
    parse_context: dict[str, Any],
    config: Any = None,
) -> ForwardNodeMetadata:
    """逐字段补齐节点身份；API 失败时保留已有字段，不借用当前外层群。"""

    # 先按真正会进入输出的节点前缀、历史说明和显式身份槽位计算需求。隐藏的 sender/name
    # 不能仅因字段缺失就调用 API，否则多个不可见节点会耗尽共享的 30 次额度，让后面的
    # 可见 Reply/Forward 无法拉取正文。
    wants_sender_name, wants_sender_role = _resolve_node_identity_needs(
        segments,
        config=config,
    )
    need_sender_name = wants_sender_name and not metadata.sender_name
    need_sender_role = wants_sender_role and not metadata.sender_role
    member_info: dict[str, Any] | None = None
    if metadata.environment_id and metadata.sender_id and (need_sender_name or need_sender_role):
        member_info = await fetch_group_member_info(
            call_action,
            group_id=metadata.environment_id,
            user_id=metadata.sender_id,
            self_id=self_id,
            parse_context=parse_context,
        )

    if need_sender_name and isinstance(member_info, dict):
        metadata.sender_name = clean_text(
            first_non_empty(member_info, ("card", "nickname", "name", "display_name", "nick"))
        )
    if need_sender_role and isinstance(member_info, dict):
        metadata.sender_role = normalize_role_label(member_info.get("role"))

    if need_sender_name and metadata.sender_id and not metadata.sender_name:
        stranger_info = await fetch_stranger_info(
            call_action,
            user_id=metadata.sender_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(stranger_info, dict):
            metadata.sender_name = clean_text(
                first_non_empty(stranger_info, ("nickname", "name", "display_name", "nick"))
            )

    need_environment_name = (
        forward_bool(config, "include_node_environment_name") and not metadata.environment_name
    )
    if need_environment_name and metadata.environment_id:
        group_info = await fetch_group_info(
            call_action,
            group_id=metadata.environment_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(group_info, dict):
            metadata.environment_name = clean_text(
                first_non_empty(group_info, ("group_name", "name", "title"))
            )
    return metadata


def _resolve_node_identity_needs(
    segments: list[Any] | None,
    *,
    config: Any = None,
) -> tuple[bool, bool]:
    """有界扫描节点槽位，返回 ``(需要发送者名称, 需要发送者身份)``。"""

    need_name = forward_bool(config, "include_node_sender")
    need_role = forward_bool(config, "include_node_group_role")
    include_notices = forward_bool(config, "include_node_system_notices")
    include_poke_role = forward_bool(config, "include_poke_group_role")

    # normalize_forward_node 已把真实节点槽位硬限制在最多 500 项；这里仍显式切片，防止
    # 未来调用方绕过节点归一化后直接复用本 helper。每槽读取异常只跳过该槽，不影响
    # 后续可读的 At/Poke/forward_sender_identity。
    bounded_segments = segments[:500] if isinstance(segments, list) else []
    for segment in bounded_segments:
        try:
            seg_type, data = normalize_segment(segment)
        except Exception:
            continue
        if include_notices and seg_type in {"at", "poke"}:
            # At/Poke 历史说明会显示节点原发送者；名称缺失时才值得用成员/陌生人 API 补齐。
            need_name = True
        if include_notices and include_poke_role and seg_type == "poke":
            # Poke 双方身份只存在于节点 notice；notice 隐藏时不能为不可见角色浪费额度。
            need_role = True
        if seg_type == "forward_sender_identity":
            # 显式身份槽位本身位于正文，和节点前缀开关无关。槽位未自带字段时，handler
            # 会回退当前节点 runtime，因此这里要按缺失字段准备名称/角色。
            # data 是否可读属于可预测的 if/else 判断，不需要用宽泛异常边界。
            explicit_name = ""
            explicit_role = ""
            if isinstance(data, dict):
                explicit_name = data.get("sender_name") or data.get("name")
                explicit_role = data.get("group_role") or data.get("role")
            need_name = need_name or not bool(explicit_name)
            need_role = need_role or not bool(explicit_role)
    return need_name, need_role
