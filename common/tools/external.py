"""限定单一真实请求人，按原调用 ID 回填查询结果。并发只用于管理员明确准入的只读工具。"""

import asyncio
import json
from dataclasses import dataclass, field

from ..platform.tool_catalog import available, owner_scope, unchanged
from ..utils.logging import log_always, log_detail


def _text(result):
    """保留文字和工具自带提示。非文本结果与平台消息对象不转成公开消息。"""

    if isinstance(result, str):
        return result
    if result is None:
        return "工具没有返回文字。"
    content = getattr(result, "content", None)
    if content and all(getattr(p, "type", None) == "text" for p in content):
        return "\n".join(p.text for p in content)
    raise ValueError("暂不支持此工具结果类型")


@dataclass(slots=True, repr=False)
class ExternalTools:
    context: object
    event: object
    policy: object
    persona: object
    logger: object
    entries: dict
    center: int
    valid: object
    used: int = 0
    blocked: set[str] = field(default_factory=set)

    async def _call(self, call, semaphore):
        """二次筛选与调用前的用户身份检查在同一许可内进行。失败不回退到裸 handler。"""

        key = json.dumps([call.name, call.args], sort_keys=True, allow_nan=False)
        async with semaphore:
            try:
                from astrbot.api.agents import AstrAgentContext, ContextWrapper
                from jsonschema import validate

                if key in self.blocked:
                    return {"错误": "该查询上一次没有成功，已阻止重试。"}
                if not self.valid():
                    raise ValueError("事件已失效")
                original = self.entries[call.name]
                refreshed = available(self.context, self.event, self.policy, self.persona, self.logger)
                tool = refreshed.get(call.name)
                if not unchanged(original, tool):
                    raise ValueError("工具授权已改变")
                validate(instance=call.args, schema=tool.parameters)
                timeout = min(
                    self.policy.timeout_seconds,
                    getattr(tool, "execution_timeout", None) or self.policy.timeout_seconds,
                )
                run = ContextWrapper(
                    context=AstrAgentContext(context=self.context, event=self.event, send_to_user=False),
                    tool_call_timeout=self.policy.timeout_seconds,
                )
                with owner_scope(tool):
                    async with asyncio.timeout(timeout):
                        result = await tool.call(run, **call.args)
                output = _text(result)
                if output.lower().startswith("error: permission denied"):
                    self.blocked.add(key)
                    return {"错误": "平台拒绝当前请求人的工具权限，禁止换身份重试。"}
                log_detail(self.logger, "[ChatPlus] 外部工具已返回，字符数=%d", len(output))
                return {"工具结果": output, "工具报告错误": bool(getattr(result, "isError", False))}
            except Exception as exc:
                self.blocked.add(key)
                log_always(
                    self.logger, "warning", "[ChatPlus] 外部工具不可用，未重试，原因=%s", type(exc).__name__
                )
                return {"错误": "查询未成功或结果不明，禁止重复尝试同一操作。"}

    async def batch(self, calls):
        """一个模型批次可以含多个授权查询。按输入顺序返回，并发不能改变结果配对。"""

        if self.used + len(calls) > self.policy.max_external_calls:
            return [{"错误": "外部查询次数已用尽，请结束或依据已知事实回答。"} for _ in calls]
        if any(c.name not in self.entries for c in calls):
            return [{"错误": "存在未授权工具，本批未执行。"} for _ in calls]
        self.used += len(calls)
        semaphore = asyncio.Semaphore(self.policy.parallelism)
        return await asyncio.gather(*(self._call(c, semaphore) for c in calls))
