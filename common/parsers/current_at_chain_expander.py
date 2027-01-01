"""当前主消息顶层 @ 的公共链级展开器。

本模块只遍历调用方传入的顶层工作链，并原位替换其中的 At 槽位。它不会递归进入
Reply 或 Forward，因此可以被不同消息入口的管线共同复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .at_parser import parse_at_all_notice, parse_at_direction_notice
from .component_normalizer import normalize_segment
from .current_at_parser import parse_current_at_segment
from .replacement_text import bounded_inline_text
from .safe_component_type import looks_like_component_type
from .text_segment import make_text_segment
from ..utils.logging import log_detail


@dataclass(frozen=True, slots=True)
class CurrentAtExpansionResult:
    """顶层 @ 展开后的工作链和系统说明。"""

    chain: list[Any]
    direction_notice: str = ""
    at_all_notice: str = ""
    parsed_count: int = 0

    @property
    def metadata_notices(self) -> tuple[str, ...]:
        """返回应放在系统分隔冒号之前的非空说明片段。"""

        return tuple(
            notice
            for notice in (self.direction_notice, self.at_all_notice)
            if str(notice or "").strip()
        )


async def expand_current_at_chain(
    chain: list[Any],
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_target_role: bool = False,
) -> CurrentAtExpansionResult:
    """原位展开工作链中全部顶层 At，并返回对应系统说明。

    调用方必须传入可修改的工作链副本。本函数只替换 ``chain[index]``，不插入、删除或
    重排槽位；多个不同目标和重复目标都会逐个处理，成员查询缓存由 ``parse_context`` 共享。
    """

    try:
        direction_notice = parse_at_direction_notice(
            chain,
            self_id=self_id,
            self_name=self_name,
        )
    except Exception as exc:
        # 系统方向说明属于附加信息；扫描失败时省略它，正文槽位仍继续逐个解析。
        log_detail(None, "[ChatPlus] @ 方向说明扫描失败，已省略该说明: %s", exc)
        direction_notice = ""
    try:
        at_all_notice = parse_at_all_notice(chain)
    except Exception as exc:
        log_detail(None, "[ChatPlus] @ 全体说明扫描失败，已省略该说明: %s", exc)
        at_all_notice = ""
    context = parse_context if isinstance(parse_context, dict) else {}
    parsed_count = 0

    for index in range(len(chain)):
        try:
            seg_type, _ = normalize_segment(chain[index])
        except Exception as exc:
            # 完整归一化失败后只使用公共安全类型线索。明确像 At 的槽位必须立刻写入固定
            # 占位，避免不可读对象继续进入 renderer；其他类型仍原样留给自己的后续步骤。
            log_detail(None, "[ChatPlus] At 槽位归一化失败，尝试安全类型识别: %s", exc)
            if looks_like_component_type(chain[index], "at"):
                chain[index] = make_text_segment(
                    bounded_inline_text("[At:未知ID|未知用户]")
                )
                parsed_count += 1
            continue
        if seg_type != "at":
            continue
        try:
            parsed_at = await parse_current_at_segment(
                chain[index],
                self_id=self_id,
                self_name=self_name,
                call_action=call_action,
                parse_context=context,
                environment_id=environment_id,
                include_role=include_target_role,
            )
        except Exception as exc:
            # 单个异常 At 只降级自己的槽位，不阻断后续 Poke/正文步骤。
            # 平台坏 @ 组件可能高频触发，观测走详细日志；链级失败仍由编排器恒显告警。
            log_detail(
                None,
                "[ChatPlus] 当前 @ 槽位解析失败，已使用未知占位: %s",
                exc,
            )
            parsed_at = "[At:未知ID|未知用户]"
        chain[index] = make_text_segment(bounded_inline_text(parsed_at))
        parsed_count += 1

    return CurrentAtExpansionResult(
        chain=chain,
        direction_notice=direction_notice,
        at_all_notice=at_all_notice,
        parsed_count=parsed_count,
    )


def build_fallback_current_at_expansion(
    chain: list[Any],
) -> CurrentAtExpansionResult:
    """链级入口异常时逐槽替换仍可识别的顶层 At。

    该兜底不读取目标 ID、名称或平台 API；它只保证阶段整体失败时，At 槽位不会以
    原始组件形态残留到 renderer 后被静默丢弃。无法确认类型的槽位原样保留。
    """

    parsed_count = 0
    for index in range(len(chain)):
        if not looks_like_component_type(chain[index], "at"):
            continue
        chain[index] = make_text_segment(
            bounded_inline_text("[At:未知ID|未知用户]")
        )
        parsed_count += 1
    return CurrentAtExpansionResult(chain=chain, parsed_count=parsed_count)
