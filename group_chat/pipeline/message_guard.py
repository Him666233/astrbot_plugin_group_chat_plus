"""群聊消息守卫 —— 消息处理管线第一步。

守卫层的工作是“尽早拒绝不应继续处理的消息”。它应该放在消息解析、上下文构建、
LLM 调用、回复发送之前，因为这些后续步骤要么成本更高，要么可能产生用户可见输出。

当前支持的检查项：
    1. 用户黑名单检查（开关 + 名单非空 + 发送者 ID 匹配）

后续如果新增群冷却、全局静默、机器人自身消息过滤等规则，也应该优先在这里追加。
每条规则都应保持清晰的返回原因，并由 reply_pipeline 写入对应 event.extra。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import GroupChatConfig
from ...common.utils.blacklist_checker import is_user_blacklisted
from ...common.utils.logging import log_detail


def check_group_message_allowed(
    *,
    config: GroupChatConfig,
    sender_id: Any = "",
    logger: Any = None,
) -> bool:
    """群聊消息准入检查。

    按顺序执行各项准入规则，任意一项不通过即返回 False。

    参数:
        config: 群聊运行时配置，包含黑名单开关和名单数据。
        sender_id: 当前消息发送者的用户 ID（来自 event.get_sender_id()）。
        logger: 可选的日志记录器，用于输出丢弃原因。

    返回:
        True 表示允许该消息进入后续处理链路，
        False 表示应丢弃该消息（被守卫拦截）。

    规则：
        1. 用户黑名单检查：
           如果 enable_user_blacklist 为 True 且 blacklist_user_ids 非空，
           检查 sender_id 是否在名单中；命中则拦截。
           如果开关关闭或名单为空，跳过黑名单检查（与旧版行为一致）。

    调用关系:
        run_reply_pipeline -> check_group_message_allowed -> is_user_blacklisted
    """

    # ---- 用户黑名单检查 ----
    # 黑名单开关和名单内容都要满足才检查。这样用户只配置名单但未启用时，不会产生
    # 意外拦截；只启用但名单为空时，也不会因为空配置误伤所有消息。
    if config.enable_user_blacklist and config.blacklist_user_ids:
        # sender_id 是当前消息发送者的 ID，来自上游 GroupChatReceiver。
        # 这里不重新从 event 读取，是为了让“事件适配”和“准入规则”保持分离。
        if is_user_blacklisted(
            blacklist_user_ids=config.blacklist_user_ids,
            sender_id=sender_id,
        ):
            _log_blacklist_rejection(logger)
            # False 在本函数里的语义非常明确：当前消息不允许进入后续回复管线。
            # run_reply_pipeline 收到 False 后会写 _chat_plus_skipped_by_blacklist 并 return。
            return False

    # 走到这里说明当前已实现的所有守卫规则都没有拦截。
    # True 只表示“允许进入下一阶段”，不表示一定会生成回复；后续还会有解析、决策等步骤。
    return True


def _log_blacklist_rejection(logger: Any) -> None:
    """尽力记录黑名单拒绝，日志异常时保留守卫的确定性返回值。"""

    # 黑名单命中是预期内拦截，属于流程观测；详细日志开启时可完整复盘丢弃原因。
    log_detail(logger, "[ChatPlus] 命中群聊用户黑名单，未通过准入")
