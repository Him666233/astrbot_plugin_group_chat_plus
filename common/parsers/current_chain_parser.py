"""当前消息链专用解析入口。

当前消息链是用户刚发进来的主消息。它和引用/转发内部消息的区别在于：
当前消息可以读取当前 event 的发送者和聊天环境，而引用/转发内部内容应尽量保持
“原消息/原节点”的语义，不把当前环境错误套进去。
"""

from __future__ import annotations

from typing import Any

from .chain_in_place_parser import parse_chain_in_place
from .chain_renderer import render_chain_text
from .parser_runtime import ParserRuntime, SCOPE_CURRENT
from .working_chain import build_working_chain


async def parse_current_chain_in_place(
    chain: list[Any],
    runtime: ParserRuntime,
) -> list[Any]:
    """解析当前收到的主消息链。

    参数:
        chain: 当前消息的工作链副本，会被原位替换。
        runtime: 解析运行时；本函数会把作用域切换为 current。

    返回:
        被原位解析后的同一个 chain。当前消息作用域允许当前发送者身份读取环境信息。
    """

    # 进入主消息解析前显式切到 current 作用域，让身份槽位知道这是当前事件上下文。
    return await parse_chain_in_place(chain, runtime.with_scope(SCOPE_CURRENT))


async def parse_current_chain_text(
    raw_content: Any,
    runtime: ParserRuntime,
) -> str:
    """解析当前收到的主消息链并渲染为正文文本。

    参数:
        raw_content: 当前消息原始内容，可为字符串、字典、单段或消息段列表。
        runtime: 解析运行时；本函数会构建工作链副本，不会修改平台原始消息。

    返回:
        只包含正文的文本，不包含发送者/时间戳前缀。
    """

    # 构建工作链副本是为了保护平台原始消息对象。后续替换只发生在这份 list 上。
    chain = build_working_chain(raw_content)
    await parse_current_chain_in_place(chain, runtime)
    return render_chain_text(chain)
