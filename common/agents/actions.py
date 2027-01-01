"""两个角色的工具权限与调用状态，独立于本轮原始对话与工作摘要。"""

from dataclasses import dataclass

from ..models.reply_round import Advice, Proposal
from ..platform.llm_client import tool_set
from ..tools import analysis, send_text
from ..tools.external import ExternalTools


@dataclass(slots=True, repr=False)
class Actions:
    role: str
    advice: Advice
    length: int
    external: ExternalTools | None = None
    pending: Proposal | None = None

    @property
    def count(self):
        return len(self.advice.scores)

    def schemas(self):
        if self.role == "AI1":
            return tool_set(analysis.schemas(self.count))
        items = [send_text.schema(self.count, self.length)]
        if self.external:
            items.extend(self.external.entries.values())
        return tool_set(items)

    def snapshot(self):
        """摘要后的最新状态由程序给出，不能用摘要文字替换已登记的动作。"""

        if self.role == "AI1":
            return self.advice.export()
        return {
            "发言已提交": bool(self.pending),
            "中心": self.pending.number if self.pending else None,
            "已查询次数": self.external.used if self.external else 0,
        }

    async def perform(self, calls):
        if self.role == "AI1":
            return [analysis.apply(c, self.advice) for c in calls]
        if self.pending:
            return [{"错误": "本轮已经提交发言，不得重复发送，请停止调用。"} for _ in calls]
        if any(c.name == "send_text" for c in calls):
            if len(calls) != 1:
                return [{"错误": "发言只允许一次且必须单独提交，本批未执行。"} for _ in calls]
            bound = self.external.center if self.external and self.external.used else None
            self.pending = send_text.proposal(calls[0].args, self.count, self.length, bound)
            if self.pending:
                return [{"状态": "已受理，待本轮结束后检查交付。不要重复调用，请直接结束。"}]
            return [{"错误": "目标无效、与查询身份不一致或文字不合规。"}]
        if self.external:
            return await self.external.batch(calls)
        return [{"错误": "当前角色没有该工具。"} for _ in calls]
