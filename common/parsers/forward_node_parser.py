"""单个转发节点的顶层编排：归一化、身份富化、正文解析和格式化。"""

from __future__ import annotations

from typing import Any

from .forward_chain_parser import parse_forward_node_chain_result
from .forward_formatter import format_forward_node
from .forward_models import ForwardNodeResult
from .forward_node_identity import enrich_forward_node_identity
from .forward_node_normalizer import normalize_forward_node
from .parser_runtime import ParserRuntime, build_parser_runtime


async def parse_forward_node(
    node: Any,
    *,
    runtime: ParserRuntime | None = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any],
    config: Any = None,
    max_depth: int = 3,
    depth: int = 0,
) -> str:
    """解析一个节点；节点级失败返回明确占位，不影响兄弟节点。"""

    normalized = normalize_forward_node(node, config)
    if normalized is None:
        return f"{'  ' * max(depth, 0)}[转发节点解析失败]: （节点结构不可读）"
    metadata, segments = normalized
    metadata = await enrich_forward_node_identity(
        metadata,
        segments=segments,
        call_action=call_action,
        self_id=self_id,
        parse_context=parse_context,
        config=config,
    )

    base_runtime = runtime or build_parser_runtime(
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        # 普通 Forward 节点不是 Reply 嵌套，不推进通用 reply depth。
        depth=0,
        forward_message_config=config,
    )
    # for_forward_frame 显式写入当前节点元数据，并保持父 runtime 中的 Forward 配置粘性。
    node_runtime = base_runtime.for_forward_frame(
        # 保留父运行时的 Reply 深度，只推进独立的 Forward 深度。根转发节点记录为 1，
        # 因此 max_nesting_depth=0 仍允许根节点里的 Reply，但会拒绝新的嵌套 Forward。
        depth=base_runtime.depth,
        forward_depth=depth + 1,
        sender_name=metadata.sender_name,
        sender_id=metadata.sender_id,
        sender_role=metadata.sender_role,
        environment_name=metadata.environment_name,
        environment_id=metadata.environment_id,
    )
    parsed_chain = await parse_forward_node_chain_result(
        segments,
        node_runtime,
        metadata=metadata,
    )
    return format_forward_node(
        ForwardNodeResult(
            metadata=metadata,
            body=parsed_chain.body,
            notices=parsed_chain.notices,
        ),
        self_id=self_id,
        self_name=self_name,
        config=config,
        depth=depth,
    )
