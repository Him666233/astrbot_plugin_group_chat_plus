"""公开 SDK 的标准函数调用协议。只在实际启用 AI 时加载模型类型。"""

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from ..utils.logging import log_detail
from .provider_resolver import current_provider


@dataclass(frozen=True, slots=True, repr=False)
class Call:
    key: str
    name: str
    args: dict


def user_message(text):
    from astrbot.api.agents import TextPart, UserMessageSegment

    return UserMessageSegment(content=[TextPart(text=text)])


def function(name, description, properties):
    """生成本轮私有函数声明，不注册到平台全局目录。"""

    from astrbot.api.agents import FunctionTool

    return FunctionTool(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )


def tool_set(items):
    from astrbot.api.agents import ToolSet

    return ToolSet(tools=list(items))


def calls_of(response) -> tuple[Call, ...]:
    """拒绝不完整的请求和同批 ID 冲突。不得从显示文字猜测工具动作。"""

    names = getattr(response, "tools_call_name", None) or []
    ids = getattr(response, "tools_call_ids", None) or []
    arguments = getattr(response, "tools_call_args", None) or []
    if (
        getattr(response, "is_chunk", False)
        or not all(isinstance(part, (list, tuple)) for part in (names, ids, arguments))
        or not len(names) == len(ids) == len(arguments)
        or any(type(s) is not str or not s.strip() for s in (*names, *ids))
        or len(set(ids)) != len(ids)
        or any(type(item) is not dict for item in arguments)
    ):
        raise ValueError("模型工具配对失败")
    # 先检查整批能否无损回传。不能让前一个查询已发出后才发现同批含非法参数。
    for item in arguments:
        encoded = json.dumps(item, allow_nan=False, ensure_ascii=False).encode("utf-8")
        if json.loads(encoded) != item:
            raise ValueError("工具参数无法按标准 JSON 无损传递")
    return tuple(Call(key, name, args) for key, name, args in zip(ids, names, arguments))


def assistant_turn(response: Any, calls: tuple[Call, ...]):
    """由宿主按 ID 携带每个工具的附加字段，整轮签名仅随当前请求组保留在内存。"""

    from astrbot.api.agents import AssistantMessageSegment, TextPart, ThinkPart

    if not calls:
        raise ValueError("缺少模型工具请求")
    parts = []
    reasoning = getattr(response, "reasoning_content", None)
    signature = getattr(response, "reasoning_signature", None)
    if reasoning or signature:
        parts.append(ThinkPart(think=reasoning or "", encrypted=signature))
    if response.completion_text:
        parts.append(TextPart(text=response.completion_text))
    tool_calls = response.to_openai_tool_calls_model()
    if [(item.id, item.function.name) for item in tool_calls] != [(c.key, c.name) for c in calls]:
        raise ValueError("平台工具 ID 转换结果不一致")
    return AssistantMessageSegment(content=parts or None, tool_calls=tool_calls)


def exchange(decision: Any, calls: tuple[Call, ...], results: list[str]) -> tuple:
    """保留原调用顺序和服务商 ID。所有结果必须在下一次请求前配齐。"""

    from astrbot.api.agents import ToolCallMessageSegment

    if len(calls) != len(results):
        raise ValueError("工具请求和结果未配对")
    return (
        decision,
        *(
            ToolCallMessageSegment(tool_call_id=call.key, content=output)
            for call, output in zip(calls, results)
        ),
    )


async def generate(context, source, policy, system: str, messages, tools, role: str, logger):
    """每次请求选择本会话模型，不继承平台对话，也不重复添加用户 prompt。"""

    async with asyncio.timeout(policy.timeout_seconds):
        provider = await current_provider(context, source.unified_msg_origin, policy.provider_id)
        log_detail(
            logger,
            "[ChatPlus] %s 已解析模型，消息数=%d，工具数=%d",
            role,
            len(messages),
            len(tools.tools) if tools else 0,
        )
        return await context.llm_generate(
            chat_provider_id=provider,
            system_prompt=system,
            contexts=list(messages),
            tools=tools,
            max_tokens=policy.max_tokens,
        )
