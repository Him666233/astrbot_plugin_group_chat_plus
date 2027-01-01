"""清理模型直接输出的协议标记，保留平台的真实引用、图片、@ 和代码示例。"""

import re

from astrbot.core.message.components import Plain

_QUOTE = re.compile(
    r"""\s*<quote\s+id\s*=\s*(["']?)[-a-z0-9_:.+/]{1,180}\1\s*/\s*>""",
    re.I,
)
_MARKER = re.compile(
    r"(`+)|<(/?)(think|thinking|thought|reasoning|analysis|思考|考虑|分析)\s*>",
    re.I,
)


def _hidden_ranges(text):
    """只去掉开头的伪引用和代码块以外的推理块，截断的思考不外发。"""
    start = 0
    stack = []
    ranges = []
    ticks = 0
    for token in _MARKER.finditer(text):
        if token.group(1):
            if not stack:
                width = len(token.group(1))
                if not ticks or ticks == width:
                    ticks = 0 if ticks else width
            continue
        if ticks:
            continue
        name = token.group(3).lower()
        if not token.group(2):
            if not stack:
                start = token.start()
            stack.append(name)
        elif stack and stack[-1] == name:
            stack.pop()
            if not stack:
                ranges.append((start, token.end()))
    if stack:
        ranges.append((start, len(text)))

    # 推理块和引用可能交替出现在开头，统一跳过前缀，不改变正文内的示例。
    offset = 0
    consumed = 0
    while offset < len(text):
        quote = _QUOTE.match(text, offset)
        if quote:
            offset = quote.end()
        elif consumed < len(ranges) and not text[offset : ranges[consumed][0]].strip():
            offset = ranges[consumed][1]
            consumed += 1
        else:
            break
    if offset:
        while offset < len(text) and text[offset].isspace():
            offset += 1
        return [(0, offset), *ranges[consumed:]]
    return ranges


def clean_text(text):
    """直接调用模型的主动对话和普通最终响应共用同一清洗规则。"""
    if not text:
        return text
    chunks = []
    offset = 0
    for start, end in _hidden_ranges(text):
        chunks.append(text[offset:start])
        offset = end
    return "".join(chunks) + text[offset:]


def clean_chain(chain):
    """模型可能把同一标记拆到多个 Plain 中。按原下标删字，保留图文顺序。"""
    parts = [part for part in chain if isinstance(part, Plain)]
    text = "".join(part.text for part in parts)
    hidden = _hidden_ranges(text)
    if not hidden:
        return
    offset = index = 0
    for part in parts:
        right = offset + len(part.text)
        chunks = []
        while index < len(hidden) and hidden[index][0] < right:
            start, end = hidden[index]
            if start > offset:
                chunks.append(text[offset:start])
            offset = min(end, right)
            if end > right:
                break
            index += 1
        chunks.append(text[offset:right])
        part.text = "".join(chunks)
        offset = right
    chain[:] = [part for part in chain if not isinstance(part, Plain) or part.text]
