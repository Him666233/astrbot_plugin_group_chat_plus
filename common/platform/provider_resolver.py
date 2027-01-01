"""实时选择提供商。配置只存 ID，默认服务商按当前完整 UMO 查询。"""

import asyncio
from contextvars import Context


async def current_provider(context, umo: str, configured: str) -> str:
    """指定模型不可用时由调用方结束，不静默改投。只为查询设置脱离旧事件配置快照。"""

    if configured:
        return configured
    if not umo:
        raise ValueError("模型选择缺少会话")
    task = asyncio.create_task(context.get_current_chat_provider_id(umo=umo), context=Context())
    selected = await task
    if not isinstance(selected, str) or not selected.strip():
        raise ValueError("当前会话没有主回复模型")
    return selected.strip()
