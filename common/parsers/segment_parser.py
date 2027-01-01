"""单个消息段解析器。"""

from __future__ import annotations

from typing import Any

from .chain_renderer import render_chain_text
from .component_slot_parser import parse_component_at
from .parser_runtime import build_parser_runtime


async def parse_message_segment(
    segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
) -> str:
    """解析单个消息段并返回文本。

    参数:
        segment: 单个 AstrBot 组件或平台字典消息段。
        self_id/self_name: AI 当前账号信息。
        call_action/parse_context/max_depth/depth: 引用和转发解析所需上下文。

    返回:
        该消息段解析后的文本。实现上会构造一项工作链并调用槽位解析器，保持行为一致。
    """

    # 单段解析也走“一项工作链”的通用流程。这样单独解析图片、@、引用时，
    # 和整条消息链里的同类组件行为完全一致，不会出现两套规则。
    chain = [segment]
    runtime = build_parser_runtime(
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth,
    )
    # runtime 携带自身身份、平台 API 入口和递归深度。虽然这里只解析一个槽位，
    # 这个槽位仍可能是 reply/forward，需要这些上下文去拉取和展开内部消息。
    await parse_component_at(chain, 0, runtime)
    # parse_component_at 会把 chain[0] 原位替换成 text 段；render_chain_text 再负责
    # 清理块级边界，最终返回调用方需要的单段文本。
    return render_chain_text(chain)
