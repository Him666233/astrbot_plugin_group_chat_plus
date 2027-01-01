"""消息解析工作链构建工具。

工作链是解析器内部使用的可变副本。平台原始消息链可能被 AstrBot 或其他插件继续使用，
所以 Chat Plus 不应直接在原对象上替换组件。
"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segments


def build_working_chain(raw_content: Any) -> list[Any]:
    """构建一份可被原位替换的工作消息链。

    参数:
        raw_content: 任意可归一化消息内容。

    返回:
        新的 list 对象。调用方可以替换列表槽位，不会直接改动原始列表对象本身。
    """

    # normalize_segments 负责把“字符串/单段/dict/列表”等不同输入统一成“消息段列表”。
    # 它有一个重要细节：如果 raw_content 本来就是 list，它可能直接把原 list 返回出来。
    normalized_segments = normalize_segments(raw_content)

    # 这里再套一层 list(...)，意图是创建新的顶层列表，也就是解析器真正会修改的
    # “工作链”。后续 parse_chain_in_place 会改写 chain[index]，如果不复制顶层 list，
    # 就可能把平台原始消息链或其他插件还要使用的列表一起改掉。
    #
    # 这只是浅拷贝：每个组件对象本身不会复制。当前解析器的约定是“只替换槽位引用”，
    # 不去修改组件对象内部字段，所以浅拷贝足够保护原始链的顺序和槽位。
    return list(normalized_segments)
