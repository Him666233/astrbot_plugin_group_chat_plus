"""一轮对话的只读交接值。平台回调及模型过程只在内存中短暂持有。"""

from dataclasses import dataclass, field
from typing import Any

from .memory_message import MemoryMessage, MemorySource
from .reception import ReceptionEvidence


@dataclass(frozen=True, slots=True, repr=False)
class Candidate:
    """可参与选择的投递。正文用解析结果，方向只认真实顶层组件。"""

    message: MemoryMessage
    reception: ReceptionEvidence
    plain: str
    mentioned: bool = False
    quoted: bool = False
    other: bool = False

    @property
    def sequence(self) -> int:
        receipt = self.message.history_receipt
        if receipt is None:
            raise ValueError("候选缺少原始位置")
        return receipt.sequence


@dataclass(frozen=True, slots=True)
class Grade:
    """一条消息只计一次。证据标签来自程序，不记录自然语言正文。"""

    score: int
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True, repr=False)
class VisibleMessage:
    """原地址不随裁剪或 AI 回合编号变化。候选号为零代表纯背景。"""

    position: str
    text: str
    sender: str
    received: float
    candidate: int = 0


@dataclass(frozen=True, slots=True, repr=False)
class VisibleBlock:
    key: str
    messages: tuple[VisibleMessage, ...]


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False)
class RoundView:
    """两侧 AI 看到同一个截止点。往轮只作背景，不再抄进下一轮存储。"""

    source: MemorySource
    round_id: str
    candidates: tuple[Candidate, ...]
    grades: tuple[Grade, ...]
    blocks: tuple[VisibleBlock, ...]
    previous: tuple[dict, ...] = ()


@dataclass(slots=True, repr=False)
class Advice:
    """AI1 的可覆盖状态。独立于工具流水，压缩不会丢失最后一次合法修改。"""

    scores: dict[int, int]
    focus: int
    suggestion: str = ""

    def export(self) -> dict:
        return {"修正分数": dict(self.scores), "建议中心": self.focus, "建议": self.suggestion}


@dataclass(frozen=True, slots=True, repr=False)
class Proposal:
    """一次发送意向。没有任意会话、群或账号参数。"""

    number: int
    text: str


@dataclass(slots=True, repr=False)
class Delivery:
    """连接高优先级选择、低优先级交付和发送后观察。只限同一个原事件。"""

    view: RoundView
    proposal: Proposal
    deadline: float
    persona: Any = field(repr=False)
    conversation_id: str | None = None
    submitted: bool = False
    notified: bool = False
    closed: bool = False
    completed: Any = None
    outlet_done: Any = None
    result: Any = None
    owner: Any = None

    @property
    def center(self) -> Candidate:
        return self.view.candidates[self.proposal.number - 1]
