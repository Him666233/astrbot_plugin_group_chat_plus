"""转发记录内结构化 notice 的历史、未验证解析。"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .forward_context import forward_bool
from .forward_models import ForwardNotice, ForwardNodeMetadata
from .platform_api import fetch_group_info, fetch_group_member_info, fetch_stranger_info
from .sender_parser import normalize_role_label, parse_sender_display
from .timestamp_parser import format_timestamp
from .value_reader import (
    clean_text,
    first_non_empty,
    normalize_id,
    safe_metadata_atom,
)


FORWARD_NOTICE_BODY = "[ComponentType.Notice]"


async def parse_forward_notice_segment(
    notice_segment: Any,
    *,
    slot_index: int,
    metadata: ForwardNodeMetadata,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    config: Any = None,
) -> tuple[str, list[ForwardNotice]]:
    """只把结构化 group_increase 识别为历史加入记录，普通文字永不进入这里。"""

    if not forward_bool(config, "include_node_system_notices"):
        # 成员、操作人、环境和记录时间都只会出现在节点 notice；notice 隐藏时保留正文
        # 固定组件标记即可，不能调用四类资料 API 去构造最终会被 formatter 丢弃的文本。
        return FORWARD_NOTICE_BODY, []

    seg_type, data = normalize_segment(notice_segment)
    notice_type = clean_text(
        first_non_empty(data, ("notice_type", "post_type", "event_type", "sub_type"))
    ).lower()
    is_member_join = seg_type == "group_increase" or notice_type == "group_increase"
    if not is_member_join or not forward_bool(config, "parse_structured_member_join_notices"):
        return FORWARD_NOTICE_BODY, [
            ForwardNotice(slot_index, "[转发记录中的历史通知组件（未验证）]")
        ]

    member_id = normalize_id(first_non_empty(data, ("user_id", "member_id", "target_id")))
    member_name = clean_text(first_non_empty(data, ("nickname", "member_name", "name")))
    group_id = normalize_id(first_non_empty(data, ("group_id", "environment_id")))
    if not group_id:
        # 这里只能继承同一个历史节点携带的环境，绝不能借当前外层聊天群。
        group_id = metadata.environment_id
    if member_id and group_id and not member_name:
        info = await fetch_group_member_info(
            call_action,
            group_id=group_id,
            user_id=member_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(info, dict):
            member_name = clean_text(
                first_non_empty(info, ("card", "nickname", "name", "display_name", "nick"))
            )
    if member_id and not member_name:
        info = await fetch_stranger_info(
            call_action,
            user_id=member_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(info, dict):
            member_name = clean_text(first_non_empty(info, ("nickname", "name", "display_name")))

    member_text = parse_sender_display(
        sender_name=safe_metadata_atom(member_name),
        sender_id=safe_metadata_atom(member_id),
        self_id=self_id,
        self_name=self_name,
    )
    group_name = clean_text(first_non_empty(data, ("group_name", "environment_name")))
    group_name = group_name or metadata.environment_name
    if group_id and not group_name:
        group_info = await fetch_group_info(
            call_action,
            group_id=group_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(group_info, dict):
            group_name = clean_text(first_non_empty(group_info, ("group_name", "name", "title")))
    environment_text = safe_metadata_atom(group_id) or "未知环境ID"
    environment_name_text = safe_metadata_atom(group_name)
    operator_id = normalize_id(first_non_empty(data, ("operator_id", "inviter_id")))
    operator_name = clean_text(first_non_empty(data, ("operator_name", "inviter_name")))
    operator_role = normalize_role_label(first_non_empty(data, ("operator_role", "role")))
    if operator_id and group_id and (not operator_name or not operator_role):
        operator_info = await fetch_group_member_info(
            call_action,
            group_id=group_id,
            user_id=operator_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(operator_info, dict):
            operator_name = operator_name or clean_text(
                first_non_empty(
                    operator_info,
                    ("card", "nickname", "name", "display_name", "nick"),
                )
            )
            operator_role = operator_role or normalize_role_label(operator_info.get("role"))
    if operator_id and not operator_name:
        operator_info = await fetch_stranger_info(
            call_action,
            user_id=operator_id,
            self_id=self_id,
            parse_context=parse_context,
        )
        if isinstance(operator_info, dict):
            operator_name = clean_text(
                first_non_empty(operator_info, ("nickname", "name", "display_name", "nick"))
            )
    operator_text = ""
    if operator_id or operator_name:
        operator_text = parse_sender_display(
            sender_name=safe_metadata_atom(operator_name),
            sender_id=safe_metadata_atom(operator_id),
            self_id=self_id,
            self_name=self_name,
        )
        if operator_role:
            operator_text = f"{operator_text}[身份:{safe_metadata_atom(operator_role)}]"
    sub_type = safe_metadata_atom(first_non_empty(data, ("sub_type", "join_type")))
    environment_label = f"环境(ID:{environment_text})"
    if environment_name_text:
        environment_label = f"环境:{environment_name_text}(ID:{environment_text})"
    details = [f"{member_text} 加入{environment_label}"]
    if operator_text:
        details.append(f"操作人:{operator_text}")
    if sub_type:
        details.append(f"方式:{sub_type}")
    timestamp_text = format_timestamp(first_non_empty(data, ("time", "timestamp", "date")))
    if timestamp_text:
        details.append(f"记录时间:{timestamp_text}")
    return FORWARD_NOTICE_BODY, [
        ForwardNotice(
            slot_index,
            "[转发记录中的历史成员加入通知（未验证）: "
            f"{'；'.join(details)}]",
        )
    ]
