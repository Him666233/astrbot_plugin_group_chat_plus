"""用宿主的真实 OneBot 转换器核实点名和消息链，对网络查询只给固定失败回执。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock


async def exercise_onebot(version):
    """4.30.4 由插件复原丢失的 At。4.30.5 保留原 At，且不复活后来移除的 At。"""

    from aiocqhttp import Event
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.message_components import At, Plain
    from astrbot.core.platform.platform_metadata import PlatformMetadata
    from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import AiocqhttpAdapter

    from ..common.parsers.onebot_message_reconciler import recover_onebot_message_chain
    from ..group_chat.trigger_detector import top_level

    adapter = object.__new__(AiocqhttpAdapter)
    adapter.bot = SimpleNamespace(call_action=AsyncMock(side_effect=RuntimeError("offline test")))
    raw = Event(
        post_type="message",
        message_type="group",
        message_id=300,
        user_id=777,
        group_id=123,
        self_id=888,
        sender={"user_id": 777, "nickname": "群友"},
        message=[
            {"type": "at", "data": {"qq": "888"}},
            {"type": "text", "data": {"text": " 你好 "}},
        ],
    )
    message = await adapter.convert_message(raw)
    event = AstrMessageEvent(
        message.message_str, message, PlatformMetadata("aiocqhttp", "隔离测试", "qa-onebot"), "123"
    )
    chain = message.message
    assert sum(isinstance(m, At) for m in chain) == int(version == "4.30.5")
    assert top_level(event, "888") == ("你好", True, False, False)
    fixed = recover_onebot_message_chain(chain, event=event)
    assert len(fixed) == 2 and isinstance(fixed[-1], Plain)
    assert fixed[-1] is chain[-1]
    if version == "4.30.5":
        assert fixed is chain
        message.message = [chain[-1]]
        assert top_level(event, "888") == ("你好", False, False, False)
    assert adapter.bot.call_action.await_count == 1
    assert len(raw.message) == 2
    print(f"AstrBot {version} OneBot PASS | failed nickname lookup | one effective mention | no extra query")
