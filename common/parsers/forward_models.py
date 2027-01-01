"""合并转发解析过程使用的结构化数据模型。

本模块只定义数据，不读取平台、不解析组件，也不负责最终字符串拼接。把节点元数据、
节点级说明和正文分开保存，可以保证最终格式化时只生成一个结构冒号，不需要在已经
渲染的正文里搜索冒号位置。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class ForwardNotice:
    """转发节点中的一条历史、未验证说明。"""

    slot_index: int
    text: str


@dataclass(slots=True)
class ForwardNodeMetadata:
    """单个转发节点自己的发送者、时间和环境元数据。"""

    sender_name: str = ""
    sender_id: str = ""
    timestamp: int = 0
    sender_role: str = ""
    environment_name: str = ""
    environment_id: str = ""
    message_id: str = ""


@dataclass(slots=True)
class ForwardChainResult:
    """节点正文解析结果；说明与正文始终保持结构化分离。"""

    body: str = ""
    notices: list[ForwardNotice] = field(default_factory=list)


@dataclass(slots=True)
class ForwardNodeResult:
    """完整节点解析结果，交给 formatter 一次性生成最终文本。"""

    metadata: ForwardNodeMetadata = field(default_factory=ForwardNodeMetadata)
    body: str = ""
    notices: list[ForwardNotice] = field(default_factory=list)

