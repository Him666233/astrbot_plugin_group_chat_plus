"""把已解析工作链渲染为最终文本。

上游解析器会把各种组件都替换成统一 text 段，但不同文本仍有“内联”和“块级”区别。
本模块负责最后拼接，并在引用、转发、戳一戳等块级内容前后补足换行，避免它们和
普通正文粘在一起。
"""

from __future__ import annotations

from typing import Any

from .component_fallback import replace_failed_component_slot
from .component_normalizer import normalize_segment
from .placeholders import UNKNOWN_SEGMENT
from .text_segment import extract_text_segment


def render_chain_text(chain: list[Any]) -> str:
    """按工作链顺序渲染文本。

    参数:
        chain: 已解析或部分解析的消息链。

    返回:
        合并后的字符串。块级组件会自动在前后补换行，避免和正文粘连。
    """

    # parts 保存已经排好边界的文本片段。这里不用一个字符串反复相加，是为了让
    # _append_part 可以按“前一个片段是否以换行结尾”来决定是否补边界。
    parts: list[str] = []
    for segment in chain:
        # 每个槽位单独取文本，再交给 _append_part 处理边界。
        # 这里不直接 join，是因为块级内容需要根据前后文补换行。
        text = render_segment_text(segment)
        _append_part(parts, text)
    # strip 只清理渲染器为了块级组件添加的首尾空白，不改变中间正文和组件顺序。
    return "".join(parts).strip()


def render_segment_text(segment: Any) -> str:
    """读取单个槽位里的可渲染文本。

    参数:
        segment: 文本消息段、字符串，或仍未解析的普通文本组件。

    返回:
        可直接拼接的字符串；未解析组件保留类型占位，合法空正文仍为空字符串。
    """

    # text 是“已经被解析器替换成 text 段”的常规路径读取结果。
    # 大部分槽位都会在 component_slot_parser 里先变成这种结构。
    try:
        text = extract_text_segment(segment)
        if text:
            return str(text)
    except Exception:
        # 文本字段本身也可能是坏代理；仍继续尝试归一化与类型占位。
        pass

    # 兜底路径：如果某个槽位还没被替换，但它本身是普通 text/plain，
    # 仍然尽量把文本读出来，避免因为漏过一次 parse 而丢正文。
    seg_type = ""
    try:
        seg_type, data = normalize_segment(segment)
        if seg_type in {"text", "plain"}:
            # 与普通文本解析一致，保留数值 0，并兼容 message 字段及有意保留的空格。
            for key in ("text", "content", "message", "data"):
                value = data.get(key)
                if value is not None and value != "":
                    return str(value)
            return ""
    except Exception:
        pass

    try:
        # 链级解析与其备用阶段都可能失败，不能假设非文本槽位已被上游转换。此处只
        # 保留组件类型事实，不运行 handler/API，也不把原始对象 repr 泄入最终正文。
        fallback_chain = [segment]
        replace_failed_component_slot(fallback_chain, 0, segment=segment, seg_type=seg_type)
        text = extract_text_segment(fallback_chain[0])
        return str(text) if text else UNKNOWN_SEGMENT
    except Exception:
        return UNKNOWN_SEGMENT


def _append_part(parts: list[str], part: str) -> None:
    """把一个文本片段追加到渲染结果中，并处理块级边界。

    参数:
        parts: 正在累积的文本列表。
        part: 当前槽位渲染出的文本。

    副作用:
        可能向 parts 追加换行和 part 本身；空文本会被忽略。
    """

    # part 可能是 None 或其他非字符串值；统一转字符串，None/空值变成 ""。
    # 这里的空值语义是“该槽位没有文本贡献”，不是解析失败。
    text = str(part or "")
    if not text:
        # 空文本不追加到 parts，避免空组件在最终正文里制造多余空格或换行。
        return

    # 这些内容应独立成块。判断标准故意保持文本层面，避免 renderer 重新理解组件类型。
    # 上游只要通过 block_text 生成换行，或者文本以引用/转发块标签开头，就能得到正确边界。
    # 当前顶层 Poke 的事件说明会位于系统冒号左侧，并同样以“[戳一戳...”开头；它不是
    # 正文块，不能仅凭这个前缀补换行，否则会把“说明: 正文”错误拆成两行。通用/嵌套
    # Poke 仍由 block_text 自带的换行触发块级边界，因此这里不再特判该文字前缀。
    is_block = (
        "\n" in text
        or text.startswith("[引用")
        or text.startswith("[转发消息]")
        or text.startswith("[嵌套转发消息]")
    )
    if is_block and parts and not parts[-1].endswith("\n"):
        parts.append("\n")
    parts.append(text)
    if is_block and not text.endswith("\n"):
        parts.append("\n")
