"""私聊的显式历史读取入口。不订阅事件，不选择人格，不调用模型或发送。"""

import asyncio

from ..common.models.cache_message import CACHE_SCOPE_PRIVATE
from ..common.models.config import PrivateChatConfig
from ..common.models.memory_message import MemorySource
from ..common.storage.ai_history import AIHistory
from ..common.storage.reply_history import read_visible_blocks
from ..common.utils.logging import log_detail


class PrivateReplyHistory:
    """只接收调用者明确交付的私聊来源和已核验候选。不套用群聊触发、评分和消息拼接。"""

    def __init__(self, config: PrivateChatConfig, *, archive=None, logger=None):
        if not isinstance(config, PrivateChatConfig):
            raise ValueError("私聊读取器需要私聊配置")
        self._config = config
        self._archive = archive if archive is not None else AIHistory()
        self._logger = logger

    async def recent_replies(self, umo: str, bot_id: str) -> tuple[dict, ...]:
        """按私聊自己的上限读取已确认大块。缺失时不会从群聊、其他账号或会话补齐。"""

        source = MemorySource(CACHE_SCOPE_PRIVATE, umo, bot_id)
        count = self._config.ai_history.default_rounds
        data = await asyncio.to_thread(self._archive.recent, source, count)
        log_detail(self._logger, "[ChatPlus] 显式私聊回看，已确认大块=%d", len(data))
        return data

    async def visible_blocks(self, repository, candidate):
        """仅接受一条属于本次私聊的已确认消息，正文和原始地址仍由公共层复核。"""

        if candidate.message.source.scope != CACHE_SCOPE_PRIVATE:
            raise ValueError("私聊不能读取群聊候选")
        blocks = await asyncio.to_thread(
            read_visible_blocks, repository, (candidate,), self._config.default_history_blocks
        )
        log_detail(self._logger, "[ChatPlus] 显式私聊回看，原始块=%d", len(blocks))
        return blocks
