"""@ 目标字段读取与可选身份解析。

当前主消息、引用内部和转发内部对 @ 的最终文本格式可以不同，但它们读取的目标 ID、
目标名称、@全体判定、名称回退和成员信息缓存规则必须一致。本模块只负责把一个 @ 槽位
解析成结构化目标信息，不决定最终显示成 ``[At:...]`` 还是 ``@名称(ID:...)``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .component_normalizer import normalize_segment
from .platform_api import fetch_group_member_info
from .sender_parser import normalize_role_label
from .value_reader import (
    clean_text,
    first_non_empty,
    normalize_id,
    same_id,
)


@dataclass(frozen=True, slots=True)
class AtTargetInfo:
    """标准化后的单个 @ 目标。"""

    target_id: str = ""
    target_name: str = ""
    role: str = ""
    is_self: bool = False
    is_all: bool = False


def read_at_target_fields(at_segment: Any) -> tuple[str, str]:
    """只读取当前 @ 槽位自己的目标 ID 和名称。"""

    _, data = normalize_segment(at_segment)
    target_id = normalize_id(first_non_empty(data, ("qq", "user_id", "id")))
    target_name = clean_text(first_non_empty(data, ("name", "nickname", "card")))
    return target_id, target_name


def is_at_all_target(*, target_id: Any = "", target_name: Any = "") -> bool:
    """统一识别不同平台的 @全体表达。"""

    normalized_id = normalize_id(target_id).lower()
    normalized_name = clean_text(target_name).lower()
    return normalized_id in {"all", "everyone"} or normalized_name in {
        "all",
        "everyone",
        "全体",
        "全体成员",
    }


async def resolve_at_target(
    at_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_role: bool = False,
) -> AtTargetInfo:
    """解析单个 @ 目标，并按需补齐名称和环境内身份。

    ``environment_id`` 为空时不会调用成员查询接口，因此同一函数也可以直接用于没有
    多人聊天环境的消息链。平台查询失败只会让名称继续走占位、身份字段被省略，不会抛出。
    """

    target_id, target_name = read_at_target_fields(at_segment)
    if is_at_all_target(target_id=target_id, target_name=target_name):
        return AtTargetInfo(
            target_id="all",
            target_name="全体成员",
            is_all=True,
        )

    resolved_self_id = normalize_id(self_id)
    is_self = same_id(target_id, resolved_self_id)

    # 平台有时会把 ID 原样放进名称字段。这个值不能当作已解析名称，否则查询失败后
    # 会出现 ``[At:111|111]``，看起来像名称已成功解析。先清空，再按正常回退链处理。
    if target_name and target_id and target_name == target_id:
        target_name = ""

    member_info: dict[str, Any] | None = None
    if not target_name or include_role:
        member_info = await fetch_group_member_info(
            call_action,
            group_id=environment_id,
            user_id=target_id,
            self_id=resolved_self_id,
            parse_context=parse_context,
        )

    if not target_name and isinstance(member_info, dict):
        target_name = clean_text(
            first_non_empty(
                member_info,
                ("card", "nickname", "name", "display_name", "nick"),
            )
        )

    # 当目标就是 AI 自己时，当前账号名称是成员查询之外的稳定回退来源。
    if is_self and not target_name:
        target_name = clean_text(self_name)

    role = ""
    if include_role and isinstance(member_info, dict):
        role = normalize_role_label(member_info.get("role"))

    return AtTargetInfo(
        target_id=target_id,
        target_name=target_name,
        role=role,
        is_self=is_self,
        is_all=False,
    )
