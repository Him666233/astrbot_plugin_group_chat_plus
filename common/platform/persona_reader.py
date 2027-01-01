"""按会话实时解析人格。与平台默认 Agent 使用相同的会话解析入口。"""

import asyncio
from contextvars import Context
from copy import deepcopy
from dataclasses import dataclass

from ..models.reply_config import ModelConfig


@dataclass(frozen=True, slots=True, repr=False)
class Persona:
    name: str = ""
    prompt: str = ""
    examples: tuple[str, ...] = ()
    tools: tuple | None = None


def _persona(name, item) -> Persona:
    """保持人格初始对话原顺序。未知名称和禁用人格绝不回落到全局人格。"""

    if not isinstance(item, dict) or item.get("name") != name:
        raise ValueError("当前平台找不到指定人格")
    prompt = item.get("prompt") or ""
    examples = item.get("begin_dialogs") or []
    tools = item.get("tools")
    if (
        not isinstance(prompt, str)
        or not isinstance(examples, (tuple, list))
        or not all(isinstance(x, str) for x in examples)
        or (tools is not None and not isinstance(tools, (tuple, list)))
    ):
        raise ValueError("平台人格格式无效")
    return Persona(name, prompt, tuple(examples), None if tools is None else tuple(deepcopy(tools)))


async def read_persona(context, policy: ModelConfig, umo: str, platform_name: str) -> Persona:
    """每次模型请求前重新读取。不跨回合缓存，不从默认选项猜会话绑定。"""

    if policy.persona_mode == "none":
        return Persona()
    manager = context.persona_manager
    if policy.persona_mode == "named":
        name = policy.persona_name
        if not name:
            raise ValueError("未填写指定人格")
        return _persona(name, manager.get_persona_v3_by_id(name))
    if policy.persona_mode != "session" or not umo:
        raise ValueError("人格选择范围无效")
    # 4.30.4 和 4.30.5 回调内 get_conf 均可能沿用进栈配置。用只读任务重取同一 UMO 的设置。
    # 该上下文绝不用于执行工具和发送，后者必须保留真实插件作用域和用户权限。
    resolver = manager.resolve_selected_persona(umo=umo, platform_name=platform_name)
    name, item, web_default = await asyncio.create_task(resolver, context=Context())
    if name in (None, "", "[%None]") and item is None and not web_default:
        return Persona()
    return _persona(name, item)
