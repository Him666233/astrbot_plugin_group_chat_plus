"""转发节点正文的结构化槽位解析入口。

与普通 ``parse_chain_in_place`` 不同，本入口还收集每个槽位产生的节点级历史说明。
旧的 in-place/text 函数继续保留，供既有调用方兼容使用。
"""

from __future__ import annotations

from typing import Any

from .chain_renderer import render_chain_text
from .component_fallback import (
    recover_mapping_segment,
    replace_failed_component_slot,
)
from .component_normalizer import normalize_segment
from .forward_at_parser import parse_forward_at_segment
from .forward_models import ForwardChainResult, ForwardNotice, ForwardNodeMetadata
from .forward_notice_parser import parse_forward_notice_segment
from .forward_poke_parser import parse_forward_poke_segment
from .parser_runtime import ParserRuntime, SCOPE_FORWARD
from .replacement_text import bounded_inline_text
from .safe_component_type import safe_component_type_name
from .text_segment import make_text_segment
from .working_chain import build_working_chain
from ..utils.logging import log_detail


async def parse_forward_node_chain_result(
    raw_content: Any,
    runtime: ParserRuntime,
    *,
    metadata: ForwardNodeMetadata | None = None,
) -> ForwardChainResult:
    """逐槽解析节点正文，并返回结构化 ``body + notices``。"""

    chain = build_working_chain(raw_content)
    node_metadata = metadata or ForwardNodeMetadata(
        sender_name=getattr(runtime, "forward_sender_name", ""),
        sender_id=getattr(runtime, "forward_sender_id", ""),
        sender_role=getattr(runtime, "forward_sender_role", ""),
        environment_name=getattr(runtime, "forward_environment_name", ""),
        environment_id=getattr(runtime, "forward_environment_id", ""),
    )
    notices: list[ForwardNotice] = []
    # 节点根链通常是 forward scope；若本入口由 Forward 内 Reply 调用，则保留 reply scope，
    # 但 inside_forward 仍为真，专属 At/Poke/notices 与嵌套 Forward 配置不会丢失。
    forward_runtime = runtime.with_scope(
        runtime.scope if bool(getattr(runtime, "inside_forward", False)) else SCOPE_FORWARD
    )
    config = getattr(runtime, "forward_message_config", None)

    for index in range(len(chain)):
        # 每个槽位都有自己的异常边界；一个损坏代理不能阻断同节点后续图片、文件或文字。
        try:
            seg_type, _ = normalize_segment(chain[index])
        except Exception as exc:
            log_detail(None, "[ChatPlus] 转发槽位归一化失败，尝试公共恢复: %s", exc)
            recovered_segment = recover_mapping_segment(chain[index])
            if recovered_segment is not None:
                # dict 子类可能只让实例 get('data') 抛错；直接用内建 dict 读取底层存储后，
                # 仍应保留 data 中可读的 URL/名称，并把普通 dict 交给后续解析器。
                chain[index] = recovered_segment
                try:
                    seg_type, _ = normalize_segment(recovered_segment)
                except Exception as exc:
                    log_detail(None, "[ChatPlus] 转发槽位恢复后归一化失败，已写类型占位: %s", exc)
                    seg_type = safe_component_type_name(chain[index])
                    replace_failed_component_slot(
                        chain,
                        index,
                        segment=chain[index],
                        seg_type=seg_type,
                    )
                    continue
            else:
                seg_type = safe_component_type_name(chain[index])
                replace_failed_component_slot(
                    chain,
                    index,
                    segment=chain[index],
                    seg_type=seg_type,
                )
                if seg_type == "poke":
                    notices.append(
                        ForwardNotice(index, "[转发记录中的未验证戳一戳组件: 组件字段不可读]")
                    )
                continue

        try:
            if seg_type == "at":
                parsed, slot_notices = await parse_forward_at_segment(
                    chain[index],
                    slot_index=index,
                    metadata=node_metadata,
                    self_id=runtime.self_id,
                    self_name=runtime.self_name,
                    call_action=runtime.call_action,
                    parse_context=runtime.parse_context,
                    config=config,
                )
                chain[index] = make_text_segment(bounded_inline_text(parsed))
                notices.extend(slot_notices)
                continue
            if seg_type == "poke":
                parsed, slot_notices = await parse_forward_poke_segment(
                    chain[index],
                    slot_index=index,
                    metadata=node_metadata,
                    self_id=runtime.self_id,
                    self_name=runtime.self_name,
                    call_action=runtime.call_action,
                    parse_context=runtime.parse_context,
                    config=config,
                )
                chain[index] = make_text_segment(bounded_inline_text(parsed))
                notices.extend(slot_notices)
                continue
            if seg_type in {"notice", "group_increase"}:
                parsed, slot_notices = await parse_forward_notice_segment(
                    chain[index],
                    slot_index=index,
                    metadata=node_metadata,
                    self_id=runtime.self_id,
                    self_name=runtime.self_name,
                    call_action=runtime.call_action,
                    parse_context=runtime.parse_context,
                    config=config,
                )
                chain[index] = make_text_segment(bounded_inline_text(parsed))
                notices.extend(slot_notices)
                continue

            # Reply、嵌套 Forward、媒体和未知组件继续复用公共单槽位解析器；runtime 保持
            # inside_forward，进入 Reply 后仍能读取转发专属配置。
            from .component_slot_parser import parse_component_at

            await parse_component_at(chain, index, forward_runtime)
        except Exception as exc:
            # 单槽位失败只替换占位、继续兄弟槽位；转发节点内坏组件可能高频触发，
            # 观测走详细日志，链级/阶段级失败仍由上层恒显告警。
            log_detail(
                None,
                "[ChatPlus] 转发槽位解析失败，已写稳定占位: %s",
                exc,
            )
            replace_failed_component_slot(
                chain,
                index,
                segment=chain[index],
                seg_type=seg_type,
            )

    return ForwardChainResult(body=render_chain_text(chain), notices=notices)


async def parse_forward_node_chain_in_place(
    chain: list[Any],
    runtime: ParserRuntime,
) -> list[Any]:
    """兼容旧入口：解析后把结构化正文写回传入工作链。"""

    result = await parse_forward_node_chain_result(chain, runtime)
    chain[:] = [make_text_segment(result.body)]
    return chain


async def parse_forward_node_chain_text(raw_content: Any, runtime: ParserRuntime) -> str:
    """兼容旧入口：只返回正文；新代码应优先使用 result 入口。"""

    return (await parse_forward_node_chain_result(raw_content, runtime)).body

