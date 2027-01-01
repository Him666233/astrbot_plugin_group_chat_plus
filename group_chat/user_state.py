"""单个账号与会话的短期用户统计。只在首次核验之后推进，不做长期画像。"""

from collections import OrderedDict
from dataclasses import dataclass, field


@dataclass(slots=True)
class Participant:
    last_seen: float = 0
    messages: int = 0
    last_answer: float = 0


@dataclass(slots=True, repr=False)
class SessionState:
    users: OrderedDict = field(default_factory=OrderedDict)
    last_speaker: str = ""
    last_delivery: float = 0

    def observe(self, message):
        """统计到达时间，不用文本相同或间隔短去重。每个会话最多保留 256 人。"""

        row = self.users.setdefault(message.sender_id, Participant())
        continued = (
            self.last_speaker == message.sender_id and 0 <= message.received_at - row.last_seen <= 15
        )
        row.messages += 1
        row.last_seen = message.received_at
        self.last_speaker = message.sender_id
        self.users.move_to_end(message.sender_id)
        if len(self.users) > 256:
            self.users.popitem(last=False)
        return continued

    def answered(self, sender, when):
        self.last_delivery = when
        if sender in self.users:
            self.users[sender].last_answer = when
