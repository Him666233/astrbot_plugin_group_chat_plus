"""为 OneBot 对齐测试提供同一事件的原始消息段和适配器包装链。"""

from __future__ import annotations

from types import SimpleNamespace


def text_segment(value: str) -> dict:
    """构造 OneBot v11 普通文本段，保留原始空白。"""

    return {"type": "text", "data": {"text": value}}


class OneBotMessageEvent:
    """模拟 aiocqhttp 包装链与保留的 raw 链，供基础及 4.30.4 兼容回归复用。"""

    def __init__(self, raw_chain: list, chain: list) -> None:
        """分别保存两条链，方便测试核对来源未被修改。"""

        self.message_obj = SimpleNamespace(
            message=chain,
            raw_message={"post_type": "message", "message": raw_chain},
        )
        self.extras = {}

    def get_platform_name(self) -> str:
        return "aiocqhttp"

    def get_messages(self) -> list:
        return self.message_obj.message

    def get_message_str(self) -> str:
        """模拟没有可用摘要的情况，让空消息守卫实际读取消息链。"""

        return ""

    def get_group_id(self) -> str:
        return "777"

    def get_self_id(self) -> str:
        return "999"

    def get_sender_id(self) -> str:
        return "111"

    def set_extra(self, key, value) -> None:
        self.extras[key] = value
