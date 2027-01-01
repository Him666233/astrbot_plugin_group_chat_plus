"""当前主消息顶层 Reply 的公共链级展开器。

本模块只处理顶层普通文本和 Reply 槽位，其他组件保持原对象与原位置，供后续独立步骤
继续解析。它不属于任何具体聊天入口，不同消息管线都可以直接复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .component_normalizer import normalize_segment
from .placeholders import REPLY_UNKNOWN
from .parser_runtime import build_parser_runtime
from .reply_parser import parse_reply_segment
from .replacement_text import inline_text
from .safe_component_type import looks_like_component_type
from .text_segment import make_text_segment
from ..utils.logging import log_detail


@dataclass(frozen=True, slots=True)
class CurrentReplyExpansionResult:
    """顶层 Reply 展开结果。

    chain 是已完成本阶段处理的工作链，仍可能包含待后续阶段解析的 At、媒体等对象。
    parsed_count 统计已处理的 Reply 槽位，包含使用未知引用占位的失败槽位；它只表示
    本阶段覆盖了这些位置，不表示引用原文已经成功获取或整条消息已经解析完成。
    """

    chain: list[Any]
    parsed_count: int = 0


async def expand_current_reply_chain(
    chain: list[Any],
    *,
    event: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    force_required_metadata: bool = True,
    include_role: bool = False,
    include_environment_name: bool = False,
    include_environment_id: bool = False,
    forward_message_config: Any = None,
) -> CurrentReplyExpansionResult:
    """原位展开工作链中的全部顶层 Reply 槽位。

    被引用内容内部继续使用 Reply 专用作用域；当前消息的其他 At、媒体和 Forward 槽位
    不会被本函数提前处理。``max_depth``/``depth`` 原样传给 Reply 解析器，使公共完整入口和
    分步运行入口共享同一嵌套深度语义。调用方应传入工作链副本，原始消息链不会被修改。

    工作链会原位更新：普通文本统一为文本组件，Reply 替换为解析文本或明确未知占位。
    当前 aiocqhttp 顶层包装 Reply 会启用时间核实；字典内的显式历史时间和其他平台
    不启用此适配规则。所有引用获取继续使用同一个 parse_context，逐槽失败后处理下一槽。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    # 顶层 Reply 自己不属于 Forward，但它引用的正文可能包含 Forward。预先携带转发配置，
    # 可以保证 Reply -> Forward 和 Forward -> Reply -> Forward 两条链使用同一套开关。
    runtime = build_parser_runtime(
        event=event,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=context,
        max_depth=max_depth,
        depth=depth,
        forward_message_config=forward_message_config,
    )
    parsed_count = 0
    try:
        is_aiocqhttp = event.get_platform_name().strip().lower() == "aiocqhttp"
    except Exception:
        is_aiocqhttp = False

    for index in range(len(chain)):
        try:
            seg_type, data = normalize_segment(chain[index])
        except Exception as exc:
            # 完整归一化失败后只使用公共安全类型线索。明确像 Reply 的不可读槽位必须写入
            # 引用占位，避免对象残留到最终渲染器；At/Poke 等其他类型继续留给各自展开器。
            log_detail(None, "[ChatPlus] Reply 槽位归一化失败，尝试安全类型识别: %s", exc)
            if looks_like_component_type(chain[index], "reply"):
                chain[index] = make_text_segment(str(REPLY_UNKNOWN or "").strip())
                parsed_count += 1
            continue
        if seg_type in {"text", "plain"}:
            chain[index] = make_text_segment(inline_text(_parse_plain_text(data)))
            continue
        if seg_type != "reply":
            continue

        try:
            reply_text = await parse_reply_segment(
                chain[index],
                event=event,
                self_id=self_id,
                self_name=self_name,
                call_action=call_action,
                parse_context=context,
                max_depth=max_depth,
                depth=depth,
                force_required_metadata=force_required_metadata,
                include_group_role=include_role,
                include_group_name=include_environment_name,
                include_group_id=include_environment_id,
                # aiocqhttp 构建的 Reply.time 继承接收时刻，不能当作原消息时间使用。
                # 只给当前顶层包装组件启用核实；字典中的显式历史时间保留优先级，
                # 后续引用内部和转发历史节点也不会因为外层平台而被统一清零。
                verify_timestamp=is_aiocqhttp and not isinstance(chain[index], dict),
                runtime=runtime,
            )
        except Exception as exc:
            # 引用局部失败只写统一占位，后续 At/Poke 槽位仍继续按原位置处理。
            # 平台坏引用组件可能高频触发，观测走详细日志；链级失败仍由编排器恒显告警。
            log_detail(
                None,
                "[ChatPlus] 引用槽位解析失败，已使用未知引用占位: %s",
                exc,
            )
            reply_text = REPLY_UNKNOWN
        chain[index] = make_text_segment(str(reply_text or "").strip())
        parsed_count += 1

    return CurrentReplyExpansionResult(chain=chain, parsed_count=parsed_count)


def build_fallback_current_reply_expansion(
    chain: list[Any],
) -> CurrentReplyExpansionResult:
    """链级入口异常时逐槽替换仍可识别的顶层 Reply。

    该兜底不读取引用 ID、正文或平台 API；它只保证阶段整体失败时，Reply 槽位不会以
    原始组件形态残留到最终渲染器后被静默丢弃。它独立于常规归一化和引用解析函数，
    即使上述函数本身损坏也能按安全类型线索继续处理。无法确认类型的槽位原样保留，
    交由后续类型占位或最终未知消息段兜底，不能把它猜成 Reply 后覆盖。
    """

    parsed_count = 0
    for index in range(len(chain)):
        if not looks_like_component_type(chain[index], "reply"):
            continue
        chain[index] = make_text_segment(str(REPLY_UNKNOWN or "").strip())
        parsed_count += 1
    return CurrentReplyExpansionResult(chain=chain, parsed_count=parsed_count)


def _parse_plain_text(data: dict[str, Any]) -> str:
    """读取普通文本槽位，字段不可用时返回空字符串。"""

    for key in ("text", "content", "message", "data"):
        if key in data and data.get(key) is not None:
            return str(data.get(key) or "")
    return ""
