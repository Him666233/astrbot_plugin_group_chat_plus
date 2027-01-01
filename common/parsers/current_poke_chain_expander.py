"""当前主消息顶层 Poke 的公共链级展开器。

本模块只处理调用方传入工作链中的顶层 Poke 槽位，并返回应放进系统冒号左侧的事件或
防伪说明。它不递归进入 Reply/Forward 的内部消息链，因此无论调用入口把本步骤安排在
Reply/At 之前还是之后，都不会误把引用或转发内部的 Poke 当成当前消息事件。

``chain`` 与 ``source_content`` 的职责不同：

- ``chain`` 是调用方当前使用的工作链，本函数只原位替换其中仍可见的顶层 Poke 槽位。
- ``source_content`` 是未经过前序折叠的原始顶层消息，只用于检查用户是否在 Plain/Text
  正文中写入保留的 Poke 系统标记。扫描不会递归进入 Reply 或 Forward。
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import Any

from .component_normalizer import normalize_segment, normalize_segments
from .current_poke_parser import (
    CurrentPokeParseResult,
    POKE_COMPONENT_MARKER,
    build_spoofed_poke_text_notice,
    extract_trusted_poke_event,
    parse_current_poke_segment,
)
from .replacement_text import bounded_inline_text
from .safe_component_type import looks_like_component_type
from .text_segment import make_text_segment
from ..utils.logging import log_detail


# 这些模式只识别明确保留的系统式标记。普通“我戳一戳你”“戳一下”等自然语言不会
# 命中，避免把正常讨论误标成伪装消息。
_RESERVED_POKE_TEXT_PATTERNS = (
    re.compile(r"\[\s*poke\s*:\s*poke\s*\]", re.IGNORECASE),
    re.compile(
        r"\[\s*componenttype\s*\.\s*poke\s*\]",
        re.IGNORECASE,
    ),
    re.compile(r"\[\s*戳一戳(?:事件|提示|防伪说明)\s*\]"),
)

_GENERIC_POKE_FALLBACK_NOTICE = (
    "[戳一戳防伪说明]未确认这是真实的平台戳一戳事件；"
    "当前消息中包含一个无法完整读取的戳一戳组件，该槽位已在冒号右侧用固定组件标记保留"
)


@dataclass(frozen=True, slots=True)
class CurrentPokeExpansionResult:
    """当前顶层 Poke 展开后的工作链和系统说明集合。

    ``parsed_count`` 统计实际替换的顶层 Poke 槽位；``spoofed_count`` 只统计其中未被
    受信 raw notice 证明的 Poke 槽位。用户文字里的保留标记不是组件槽位，只通过独立的
    ``text_spoof_detected`` 表示，因此 ``spoofed_count`` 永远不会因纯文字命中额外加一。
    """

    chain: list[Any]
    notices: tuple[str, ...] = ()
    parsed_count: int = 0
    genuine_count: int = 0
    spoofed_count: int = 0
    text_spoof_detected: bool = False

    @property
    def metadata_notices(self) -> tuple[str, ...]:
        """返回应追加到当前消息系统冒号之前的非空说明。"""

        return tuple(
            notice for notice in self.notices if str(notice or "").strip()
        )


async def expand_current_poke_chain(
    chain: list[Any],
    *,
    source_content: Any = None,
    event: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    environment_id: Any = "",
    include_participant_role: bool = False,
) -> CurrentPokeExpansionResult:
    """原位展开全部当前顶层 Poke，并收集真实/防伪说明。

    调用方必须传入可修改的工作链副本。本函数只替换 ``chain[index]``，不插入、删除或
    重排槽位；原始平台消息链由上游 ``build_working_chain`` 的浅拷贝约定保护。
    """

    context = parse_context if isinstance(parse_context, dict) else {}
    try:
        trusted_event = extract_trusted_poke_event(event)
    except Exception as exc:
        # 某些适配器用动态代理保存 raw_message，读取属性本身也可能抛错。真实性来源
        # 不可读时必须失败关闭为 None，后续 Poke 槽位仍会进入防伪和正文占位分支。
        log_detail(None, "[ChatPlus] Poke 真实性事实提取失败，按无可信事实处理: %s", exc)
        trusted_event = None
    # 一个 raw notice 只证明发生了一次真实动作。genuine_consumed 防止异常消息链中的第二个
    # Poke 槽位复用同一份平台事实，进而把用户附加组件也伪装成真实事件。
    genuine_consumed = False
    parsed_count = 0
    genuine_count = 0
    spoofed_count = 0
    notices: list[str] = []
    seen_notices: set[str] = set()

    for index in range(len(chain)):
        try:
            seg_type, _ = normalize_segment(chain[index])
        except Exception as exc:
            # 无法归一化的普通未知组件不能擅自改写；但若类名/安全 type 字段仍明确表明
            # 它是 Poke，就必须保留固定正文标记和防伪说明，不能让 renderer 静默丢掉。
            log_detail(None, "[ChatPlus] Poke 槽位归一化失败，尝试安全类型识别: %s", exc)
            if not looks_like_component_type(chain[index], "poke"):
                continue
            chain[index] = make_text_segment(
                bounded_inline_text(POKE_COMPONENT_MARKER)
            )
            parsed_count += 1
            spoofed_count += 1
            _append_unique_notice(
                notices,
                seen_notices,
                _GENERIC_POKE_FALLBACK_NOTICE,
            )
            continue
        if seg_type != "poke":
            # 只处理当前顶层 Poke；普通文本、At、Reply 后的文本和 Forward 槽位全部跳过。
            continue

        try:
            result = await parse_current_poke_segment(
                chain[index],
                event=event,
                trusted_event=trusted_event,
                allow_genuine=not genuine_consumed,
                self_id=self_id,
                self_name=self_name,
                call_action=call_action,
                parse_context=context,
                environment_id=environment_id,
                include_group_role=include_participant_role,
            )
        except Exception as exc:
            # 单槽位异常不能中断整条消息。这里构造最小防伪结果，正文仍保留固定 Poke 标记。
            # 内层解析器已对最终兜底发 warning；本层冗余边界只在详细日志里留下轨迹。
            log_detail(None, "[ChatPlus] Poke 槽位降级为最小防伪结果: %s", exc)
            result = CurrentPokeParseResult(
                notice=_GENERIC_POKE_FALLBACK_NOTICE,
                body_text=POKE_COMPONENT_MARKER,
                is_genuine=False,
            )

        # Poke 槽位在正文中始终保留固定表示。bounded_inline_text 只补槽位边界，不会把
        # 事件说明混到正文，也不会修改其他文本的位置。
        chain[index] = make_text_segment(
            bounded_inline_text(result.body_text or POKE_COMPONENT_MARKER)
        )
        parsed_count += 1
        if result.is_genuine:
            genuine_consumed = True
            genuine_count += 1
        else:
            spoofed_count += 1
        _append_unique_notice(notices, seen_notices, result.notice)

    text_spoof_detected = _contains_reserved_poke_text(source_content)
    if text_spoof_detected:
        # 用户正文中的保留标记永远不可能成为真实事件。说明只使用固定模板和 event 解析出的
        # 真实发送者身份，命中的原文不反射到系统区，仍完整留在工作链正文中。
        text_notice = await build_spoofed_poke_text_notice(
            event=event,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=context,
            environment_id=environment_id,
            include_group_role=include_participant_role,
        )
        _append_unique_notice(notices, seen_notices, text_notice)

    return CurrentPokeExpansionResult(
        chain=chain,
        notices=tuple(notices),
        parsed_count=parsed_count,
        genuine_count=genuine_count,
        spoofed_count=spoofed_count,
        text_spoof_detected=text_spoof_detected,
    )


def build_fallback_current_poke_expansion(
    chain: list[Any],
) -> CurrentPokeExpansionResult:
    """公共 Poke 展开器发生未预期异常时，保留可识别槽位并返回最小防伪结果。"""

    parsed_count = 0
    for index in range(len(chain)):
        if not looks_like_component_type(chain[index], "poke"):
            continue
        chain[index] = make_text_segment(bounded_inline_text(POKE_COMPONENT_MARKER))
        parsed_count += 1

    notices = (_GENERIC_POKE_FALLBACK_NOTICE,) if parsed_count else ()
    return CurrentPokeExpansionResult(
        chain=chain,
        notices=notices,
        parsed_count=parsed_count,
        spoofed_count=parsed_count,
    )


def _contains_reserved_poke_text(source_content: Any) -> bool:
    """扫描原始顶层相邻 Plain/Text 文本流是否包含明确的 Poke 保留标记。

    同一段视觉文本可能被平台拆成多个相邻 Text/Plain 槽位，因此检测副本会按连续文本段
    拼接后扫描。任何非文本顶层组件都会中断当前文本流；函数不会递归进入 Reply/Forward。
    """

    try:
        segments = normalize_segments(source_content)
    except Exception as exc:
        # 原始内容无法归一化时按“没有可证明的文字伪装”处理，不能让防伪扫描拖垮主链。
        log_detail(None, "[ChatPlus] Poke 文字防伪扫描源不可读，按未命中处理: %s", exc)
        return False

    adjacent_text_parts: list[str] = []
    for segment in segments:
        try:
            seg_type, data = normalize_segment(segment)
        except Exception:
            # 不可读槽位可能代表任意非文本组件，因此先结束当前相邻文本流。已经收集的文本
            # 仍必须扫描；损坏槽位之后的正常 Text/Plain 会从一个新的独立文本流开始。
            if _text_run_contains_reserved_marker(adjacent_text_parts):
                return True
            adjacent_text_parts.clear()
            continue
        if seg_type not in {"text", "plain"}:
            # 不递归读取 Reply/Forward 的 content/message/chain。它们属于内部作用域，不能
            # 触发当前顶层消息的防伪说明，同时也不能跨过它拼接两侧互不相邻的用户文本。
            if _text_run_contains_reserved_marker(adjacent_text_parts):
                return True
            adjacent_text_parts.clear()
            continue
        try:
            text = str(
                data.get("text")
                or data.get("content")
                or data.get("message")
                or data.get("data")
                or ""
            )
        except Exception:
            # 单个文本字段无法转成字符串时把它视作相邻流边界；不能让异常对象拖垮扫描，
            # 也不能把异常槽位两侧的文本错误拼接成一个平台并未提供的连续字符串。
            if _text_run_contains_reserved_marker(adjacent_text_parts):
                return True
            adjacent_text_parts.clear()
            continue
        adjacent_text_parts.append(text)

    # 消息以 Text/Plain 结束时，循环内没有非文本边界触发扫描，因此必须补扫最后一段。
    return _text_run_contains_reserved_marker(adjacent_text_parts)


def _text_run_contains_reserved_marker(parts: list[str]) -> bool:
    """拼接一段相邻顶层文本，清理视觉规避字符后匹配保留标记。"""

    if not parts:
        return False
    try:
        # 不插入空格或分隔符：相邻文本槽位在最终正文里本来就是一个连续文本流，攻击者
        # 可以故意把 ``[戳一戳事件]`` 拆在槽位边界处来绕过逐槽扫描。
        scan_text = unicodedata.normalize("NFKC", "".join(parts))
    except Exception as exc:
        log_detail(None, "[ChatPlus] Poke 保留标记归一化失败，按未命中处理: %s", exc)
        return False
    scan_text = "".join(
        char for char in scan_text if not _is_default_ignorable(char)
    )
    return any(
        pattern.search(scan_text)
        for pattern in _RESERVED_POKE_TEXT_PATTERNS
    )


def _is_default_ignorable(char: str) -> bool:
    """识别防伪检测副本中应移除的 Unicode Default-Ignorable 字符。

    Python 的 Unicode 类别会把普通格式控制符标成 ``Cf``，但 U+034F CGJ、BMP/补充平面
    变体选择符等是 ``Mn``。下面显式覆盖 Unicode Default_Ignorable_Code_Point 的稳定
    范围，至少包含 U+034F、U+FE00..U+FE0F 与 U+E0100..U+E01EF，避免视觉等价标记绕过。
    """

    codepoint = ord(char)
    if unicodedata.category(char) == "Cf":
        return True
    if codepoint in {0x00AD, 0x034F, 0x061C, 0x3164, 0xFEFF, 0xFFA0}:
        return True
    return any(
        start <= codepoint <= end
        for start, end in (
            (0x115F, 0x1160),
            (0x17B4, 0x17B5),
            (0x180B, 0x180F),
            (0x200B, 0x200F),
            (0x202A, 0x202E),
            (0x2060, 0x206F),
            (0xFE00, 0xFE0F),
            (0xFFF0, 0xFFF8),
            (0x1BCA0, 0x1BCA3),
            (0x1D173, 0x1D17A),
            # 补充特殊用途平面包含语言标签和补充变体选择符；它们在检测副本中都没有
            # 可见正文价值，统一移除可覆盖 U+E0100..U+E01EF 等跨平面规避字符。
            (0xE0000, 0xE0FFF),
        )
    )


def _append_unique_notice(
    notices: list[str],
    seen_notices: set[str],
    notice: Any,
) -> None:
    """追加非空且未重复的系统说明。"""

    normalized = str(notice or "").strip()
    if not normalized or normalized in seen_notices:
        return
    seen_notices.add(normalized)
    notices.append(normalized)
