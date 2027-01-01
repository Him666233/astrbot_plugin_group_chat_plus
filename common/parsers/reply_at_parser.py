"""引用消息内部 @ 组件解析器。

这个模块只服务于 Reply 被引用消息内部的 @ 槽位，不影响当前主消息或未来普通 @ 解析。
引用内部 @ 需要复用引用原消息的环境：名称缺失时按可用成员信息补齐；当引用发送者
身份开关开启时，每个 @ 目标也会按原位置附加其在对应环境中的身份标签。
"""

from __future__ import annotations

from typing import Any

from .at_target_resolver import resolve_at_target
from .identity_parser import parse_at_target_identity


async def parse_reply_at_segment(
    at_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    group_id: Any = "",
    include_group_role: bool = False,
) -> str:
    """解析引用消息内部单个 @ 槽位。

    参数:
        at_segment: 单个 @ 组件或平台字典消息段。
        self_id/self_name: AI 当前账号信息，用于把 @AI 标成“你”。
        call_action: 平台公开 API 入口，用于按需补齐 @ 目标名称和查询群身份。
        parse_context: 本次引用/转发解析上下文，用于缓存群成员查询结果和限制 API 总量。
        group_id: 被引用消息对应的环境 ID。
        include_group_role: 是否附加 @ 目标在对应环境中的身份；复用引用发送者身份开关。

    返回:
        形如 “@昵称(ID:xxx)[管理员]” 的文本；@ 全体返回 “@全体成员”。
    """

    target = await resolve_at_target(
        at_segment,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        environment_id=group_id,
        include_role=include_group_role,
    )
    if target.is_all:
        # @全体没有具体用户 ID，也不能查询个人身份。
        return "@全体成员"

    display = parse_at_target_identity(
        # 最终格式仍由引用身份格式化器负责；目标读取、缓存和回退已在公共解析器中完成。
        target_name=target.target_name,
        target_id=target.target_id,
        self_id=self_id,
        self_name=self_name,
        group_role=target.role,
    )
    # 返回值仍保留 @ 前缀，让引用正文里的用户提及位置清晰可见。
    return f"@{display}"
