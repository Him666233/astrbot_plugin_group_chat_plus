"""引用消息内部专用解析入口。

Reply 组件内部携带的是“被引用的那条消息”的内容。它可能有自己的 @、图片、转发等组件，
但这些组件应按引用上下文解析，不应错误使用当前主消息的发送者身份。
"""

from __future__ import annotations

from typing import Any

from .chain_in_place_parser import parse_chain_in_place
from .chain_renderer import render_chain_text
from .parser_runtime import ParserRuntime, SCOPE_REPLY
from .working_chain import build_working_chain


async def parse_reply_inner_chain_in_place(
    chain: list[Any],
    runtime: ParserRuntime,
) -> list[Any]:
    """解析引用消息内部的消息链。

    参数:
        chain: 被引用消息的工作链副本。
        runtime: 外层运行时；本函数会切换为 reply 作用域。

    返回:
        被原位替换后的同一个 chain。引用内部不会注入当前消息发送者环境信息。
    """

    # 切换到 reply 作用域，后续槽位解析器可以根据 runtime.scope 区分当前消息和引用内部。
    return await parse_chain_in_place(chain, runtime.with_scope(SCOPE_REPLY))


async def parse_reply_inner_chain_text(
    raw_content: Any,
    runtime: ParserRuntime,
) -> str:
    """解析引用消息内部链并渲染为文本。

    参数:
        raw_content: Reply 组件携带的 chain/message/content/origin 等内部内容。
        runtime: 解析运行时，会被切换到 reply 作用域后传入每个槽位。

    返回:
        引用内容正文；其中 @、图片、文件等组件仍按引用内部原位置展开。
    """

    # Reply 内部也走统一工作链流程，保证和主消息使用同一套组件替换规则。
    chain = build_working_chain(raw_content)
    await parse_reply_inner_chain_in_place(chain, runtime)
    return render_chain_text(chain)
