"""当前主消息专用 @ 组件解析器。

本模块只服务于用户刚发送进来的主消息链。引用内部 @ 继续由 reply_at_parser 处理，
转发节点内部 @ 继续使用 forward 作用域的公共解析路径；三者不能互相复用作用域语义。

当前主消息 @ 使用稳定的结构化文本：
    [At:用户ID|解析名称]
    [At:用户ID|解析名称|可选身份]

这样既保留原始 @ 目标 ID，也让模型看到解析后的名称。每个组件只替换自己的槽位，
不会把多个 @ 汇总到消息头或消息尾。
"""

from __future__ import annotations

from typing import Any

from .at_target_resolver import resolve_at_target
from .placeholders import UNKNOWN_ID, UNKNOWN_USER


async def parse_current_at_segment(
    at_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_role: bool = False,
) -> str:
    """解析当前主消息中的单个 @ 槽位。

    参数:
        at_segment: 当前槽位的 At/AtAll 组件或平台字典消息段。
        self_id/self_name: AI 当前账号，用于把 @AI 的名称标注为 ``名称(你)``。
        call_action: 平台公开 API；名称缺失或需要身份时按需查询成员信息。
        parse_context: 本条消息共享缓存与 API 次数限制上下文。
        environment_id: 当前消息所在环境 ID；为空时不会进行成员查询。
        include_role: 是否在第三段附加目标在当前环境内的身份。

    返回:
        普通目标返回 ``[At:ID|名称]`` 或 ``[At:ID|名称|身份]``；
        @全体固定返回 ``[At:all|全体成员]``，永远不附加个人身份。
    """

    target = await resolve_at_target(
        at_segment,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        environment_id=environment_id,
        include_role=include_role,
    )

    if target.is_all:
        # @全体没有单一用户，也不存在可附加的个人身份。
        return "[At:all|全体成员]"

    display_name = target.target_name or UNKNOWN_USER
    if target.is_self:
        display_name = f"{display_name}(你)"

    parts = [f"At:{target.target_id or UNKNOWN_ID}", display_name]
    if target.role:
        # 身份查询失败时直接省略第三段，不输出虚假的“未知身份”。
        parts.append(target.role)
    return f"[{'|'.join(parts)}]"
