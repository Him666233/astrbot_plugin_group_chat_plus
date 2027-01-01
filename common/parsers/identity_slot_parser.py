"""身份相关的槽位替换解析器。

消息链里可能出现一些“虚拟身份槽位”，它们不是用户原始发送的普通文本，而是上游构建
提示词时插入的结构化组件。这个模块负责把这些槽位替换成明确的身份文本。

重要边界：
1. current_sender_identity 和 self_environment_identity 可以附加当前聊天环境。
2. person/at/reply/forward 这类普通用户身份不附加当前环境，避免把群 ID 误写成用户 ID。
"""

from __future__ import annotations

from typing import Any

from .identity_parser import (
    build_current_sender_identity_from_event,
    build_self_environment_identity_from_event,
    parse_at_target_identity,
    parse_current_sender_identity,
    parse_forward_sender_identity,
    parse_person_identity_block,
    parse_reply_sender_identity,
    parse_self_environment_identity,
)
from .parser_runtime import ParserRuntime
from .replacement_text import block_text, bounded_inline_text
from .text_segment import make_text_segment


async def replace_person_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    name: Any = "",
    user_id: Any = "",
    group_role: Any = "",
) -> None:
    """把普通人物身份块替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时，提供 self_id/self_name。
        name/user_id/group_role: 目标人物信息；不会附加环境名称或环境 ID。

    副作用:
        用块级文本替换 chain[index]。
    """

    text = parse_person_identity_block(
        name=name,
        user_id=user_id,
        self_id=runtime.self_id,
        self_name=runtime.self_name,
        group_role=group_role,
    )
    # 普通人物身份是块级说明，适合在提示词中独立出现。
    _replace(chain, index, block_text(text))


async def replace_current_sender_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
) -> None:
    """把当前消息发送者身份替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时；有 event 时优先从 event 解析发送者和环境。
        sender_name/sender_id/group_role/group_name/group_id: 无 event 时使用的显式兜底信息。

    副作用:
        用块级文本替换 chain[index]。这是允许附加聊天环境名称和环境 ID 的发送者身份槽位。
    """

    if runtime.event is not None:
        # 有 event 时优先从当前事件解析，这样可以拿到最真实的发送者和群环境。
        text = await build_current_sender_identity_from_event(
            event=runtime.event,
            call_action=runtime.call_action,
            include_environment=True,
            include_group_role=True,
            self_id=runtime.self_id,
            self_name=runtime.self_name,
            parse_context=runtime.parse_context,
        )
    else:
        # 没有 event 时使用槽位自带字段，适合测试或预构建消息链。
        text = parse_current_sender_identity(
            sender_name=sender_name,
            sender_id=sender_id,
            group_role=group_role,
            group_name=group_name,
            group_id=group_id,
            self_id=runtime.self_id,
            self_name=runtime.self_name,
        )
    _replace(chain, index, block_text(text))


async def replace_self_environment_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
) -> None:
    """把 AI 自身在当前环境中的身份替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时；有 event/bot 时优先解析当前账号和群角色。
        group_role/group_name/group_id: 无 event/bot 时使用的显式兜底环境信息。

    副作用:
        用块级文本替换 chain[index]。此槽位允许附加环境名称和环境 ID。
    """

    if runtime.event is not None or runtime.bot is not None:
        # 有 event/bot 时可以解析当前账号名称、ID 和群角色。
        # runtime 中已确认的账号和整条消息预算必须一并传入，不能在身份槽位重新查询
        # 默认账号或重开计数器；可选资料失败后仍保留这些上游已知字段。
        text = await build_self_environment_identity_from_event(
            event=runtime.event,
            bot=runtime.bot,
            call_action=runtime.call_action,
            include_environment=True,
            include_group_role=True,
            self_id=runtime.self_id,
            self_name=runtime.self_name,
            parse_context=runtime.parse_context,
        )
    else:
        # 离线解析时只能使用 runtime 和槽位里显式提供的环境字段。
        text = parse_self_environment_identity(
            self_name=runtime.self_name,
            self_id=runtime.self_id,
            group_role=group_role,
            group_name=group_name,
            group_id=group_id,
        )
    _replace(chain, index, block_text(text))


async def replace_at_target_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    target_name: Any = "",
    target_id: Any = "",
    group_role: Any = "",
) -> None:
    """把 @ 目标身份替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时，提供 AI 自身账号信息。
        target_name/target_id/group_role: 被 @ 的目标信息。

    副作用:
        用带空格边界的内联 @ 文本替换 chain[index]。不会附加环境名称或环境 ID。
    """

    text = parse_at_target_identity(
        target_name=target_name,
        target_id=target_id,
        self_id=runtime.self_id,
        self_name=runtime.self_name,
        group_role=group_role,
    )
    # @ 目标身份是内联信息，前后留空格，保持它在原消息文本中的位置。
    _replace(chain, index, bounded_inline_text(f"@{text}"))


async def replace_reply_sender_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    group_role: Any = "",
) -> None:
    """把引用消息发送者身份替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时，提供 AI 自身账号信息。
        sender_name/sender_id/group_role: 被引用消息原发送者信息。

    副作用:
        用块级文本替换 chain[index]。不会附加当前环境名称或环境 ID。
    """

    text = parse_reply_sender_identity(
        sender_name=sender_name,
        sender_id=sender_id,
        self_id=runtime.self_id,
        self_name=runtime.self_name,
        group_role=group_role,
    )
    # 引用发送者属于被引用消息，不附加当前事件环境。
    _replace(chain, index, block_text(text))


async def replace_forward_sender_identity_slot(
    chain: list[Any],
    index: int,
    runtime: ParserRuntime,
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    group_role: Any = "",
) -> None:
    """把转发节点发送者身份替换到指定槽位。

    参数:
        chain/index: 要写回的工作链和槽位位置。
        runtime: 当前解析运行时，提供 AI 自身账号信息。
        sender_name/sender_id/group_role: 转发节点原发送者信息。

    副作用:
        用块级文本替换 chain[index]。不会附加当前环境名称或环境 ID。
    """

    text = parse_forward_sender_identity(
        sender_name=sender_name,
        sender_id=sender_id,
        self_id=runtime.self_id,
        self_name=runtime.self_name,
        group_role=group_role,
    )
    # 转发节点发送者属于历史节点，不附加当前事件环境。
    _replace(chain, index, block_text(text))


def _replace(chain: list[Any], index: int, text: str) -> None:
    """把身份解析结果写回指定槽位。

    参数:
        chain: 工作消息链。
        index: 要替换的槽位。
        text: 已经格式化好的身份文本。

    副作用:
        只修改 chain[index]，不移动其他组件。
    """

    # 身份槽位也统一替换成 text 段，后续 renderer 不需要知道它原来是什么虚拟组件。
    chain[index] = make_text_segment(text)
