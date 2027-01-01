"""主动群聊的事件与投递共用同一份来自真实入站消息的路由。"""

from dataclasses import dataclass
from uuid import uuid4

from astrbot.api import logger
from astrbot.api.all import AstrBotMessage, MessageMember, MessageType
from astrbot.api.event import AstrMessageEvent
from astrbot.core.platform.message_session import MessageSession


@dataclass(frozen=True)
class ProactiveSession:
    platform_name: str
    platform_id: str
    group_id: str
    self_id: str
    origin: str

    def _resolve(self, context):
        """仅按实例标识查找。适配器被替换、禁用或会话不再匹配时停止。"""
        session = MessageSession.from_str(self.origin)
        if (
            not self.group_id
            or not session.session_id
            or session.platform_id != self.platform_id
            or session.message_type != MessageType.GROUP_MESSAGE
        ):
            raise ValueError("主动群聊来源不匹配")
        adapter = context.get_platform_inst(self.platform_id)
        if not adapter:
            raise LookupError("主动群聊原平台实例不可用")
        meta = adapter.meta()
        if meta.id != self.platform_id or meta.name != self.platform_name:
            raise ValueError("主动群聊平台实例不匹配")
        config = context.get_config(umo=self.origin)
        plugins = config.get("plugin_set", ["*"])
        disabled = config.get("disabled_plugins", [])
        name = "astrbot_plugin_group_chat_plus"
        if (
            not config.get("provider_settings", {}).get("enable", True)
            or name in disabled
            or ("*" not in plugins and name not in plugins)
        ):
            raise LookupError("当前会话已停用插件或模型")
        return session, adapter, config

    def _onebot_event(self, session):
        """OneBot 路由同时需要群号与机器人 ID。只提供路由字段，不伪造入站正文。"""
        from aiocqhttp import Event

        for value in (self.self_id, self.group_id):
            if (
                not value
                or not value.isascii()
                or not value.isdecimal()
                or int(value) <= 0
            ):
                raise ValueError("缺少可信的 OneBot 账号或群号")
        if session.session_id.rsplit("_", 1)[-1] != self.group_id:
            raise ValueError("OneBot 群号与会话不匹配")
        return Event(self_id=int(self.self_id), group_id=int(self.group_id))

    def create_event(self, context):
        """使用平台事件以保留 trace、完整 UMO 和钩子可见的插件范围。"""
        session, adapter, config = self._resolve(context)
        message = AstrBotMessage()
        message.message_id = f"chat-plus-{uuid4().hex}"
        message.type = MessageType.GROUP_MESSAGE
        message.session_id = session.session_id
        message.group_id = self.group_id
        message.self_id = self.self_id
        message.sender = MessageMember(user_id="system", nickname="system")
        message.message = []
        message.message_str = ""
        message.raw_message = {}
        if self.platform_name == "aiocqhttp":
            from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
                AiocqhttpMessageEvent,
            )

            message.raw_message = self._onebot_event(session)
            client = adapter.get_client()
            if client is None:
                raise LookupError("OneBot 原实例未连接")
            event = AiocqhttpMessageEvent(
                "", message, adapter.meta(), session.session_id, client
            )
        else:
            event = AstrMessageEvent("", message, adapter.meta(), session.session_id)

        enabled = config.get("plugin_set", ["*"])
        disabled = set(config.get("disabled_plugins", []))
        if "*" not in enabled:
            event.plugins_name = [name for name in enabled if name not in disabled]
        elif disabled:
            from astrbot.core.star.star import star_registry

            event.plugins_name = [
                plugin.name
                for plugin in star_registry
                if plugin.name and (plugin.reserved or plugin.name not in disabled)
            ]
        event.is_wake = True
        return event

    async def send(self, context, chain):
        """通用平台保留原始 UMO。OneBot 需显式带 self_id，避免同实例连接错号。"""
        if not chain or not chain.chain:
            return False
        session, adapter, config = self._resolve(context)
        if self.platform_name != "aiocqhttp":
            return await context.send_message(self.origin, chain)

        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
            AiocqhttpMessageEvent,
        )

        client = adapter.get_client()
        if client is None:
            return False
        await AiocqhttpMessageEvent.send_message(
            bot=client,
            message_chain=chain,
            event=self._onebot_event(session),
            is_group=True,
            session_id=self.group_id,
        )

        # 直接走 OneBot 的发送接口不会触发 Context.send_message 的群历史写入。
        settings = config.get("provider_ltm_settings", {})
        if settings.get("group_message_history_enable", False):
            try:
                await context.message_history_manager.insert_message_chain(
                    platform_id=self.platform_id,
                    user_id=self.origin,
                    message_chain=chain,
                    role="bot",
                    sender_id=self.self_id,
                    sender_name="bot",
                    max_messages=max(
                        1, int(settings.get("group_message_history_max_cnt", 700))
                    ),
                )
            except Exception as exc:
                # 消息已发出。历史失败不能触发重发。
                logger.warning(
                    f"主动消息已发送，平台群历史写入失败（{type(exc).__name__}）"
                )
        return True
