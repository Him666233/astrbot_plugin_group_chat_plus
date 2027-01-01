"""公开交付以后的平台记录。只追加一次，不继承默认历史，不主动切换已有对话。"""

from ..utils.logging import log_always, log_detail


async def current_cid(context, source):
    """4.30.4 和 4.30.5 都按 cid 定位，仍需核对返回记录的用户与平台。"""

    umo = source.unified_msg_origin
    manager = context.conversations
    cid = await manager.get_curr_conversation_id(umo)
    if not cid:
        # 空串专指已确认没有当前对话。None 留给读取失败或未启用同步，不能据此建对话。
        return ""
    conversation = await manager.get_conversation(umo, cid)
    if (
        not conversation
        or conversation.cid != cid
        or conversation.user_id != umo
        or conversation.platform_id != umo.split(":", 1)[0]
    ):
        raise ValueError("对话归属无法确认")
    return cid


async def _pair(context, delivery, public, policy):
    from astrbot.api.agents import AssistantMessageSegment, TextPart, UserMessageSegment

    source = delivery.view.source
    cid = delivery.conversation_id
    if cid == "" and policy.create_if_missing and await current_cid(context, source) == "":
        cid = await context.conversations.new_conversation(source.unified_msg_origin)
    if not cid or await current_cid(context, source) != cid:
        raise ValueError("没有当前对话或对话已切换")
    await context.conversations.add_message_pair(
        cid=cid,
        user_message=UserMessageSegment(content=[TextPart(text=delivery.center.plain)]),
        assistant_message=AssistantMessageSegment(content=[TextPart(text=public)]),
    )


async def _group(context, event, delivery, public):
    """平台内置处理器已经保存用户行。只在对应行仍为最新且来源一致时追加机器人行。"""

    from astrbot.api.event import MessageChain

    source = delivery.view.source
    umo, instance = source.unified_msg_origin, event.get_platform_id()
    policy = context.get_config(umo=umo).get("provider_ltm_settings", {})
    if not policy.get("group_message_history_enable") or event.get_platform_name() == "webchat":
        return "disabled"
    # 两个已验版本都没有公开的群历史配对接口。仅在内置行号与实际记录相符时使用。
    marker = event.get_extra("_current_platform_message_history_id")
    manager = context.message_history_manager
    rows = await manager.get(platform_id=instance, user_id=umo, page=1, page_size=1)
    if (
        not marker
        or len(rows) != 1
        or rows[0].id != marker
        or rows[0].user_id != umo
        or rows[0].platform_id != instance
        or rows[0].sender_id != delivery.center.message.sender_id
        or rows[0].content.get("type") != "user"
    ):
        raise ValueError("群消息记录归属或次序无法确认")
    stored = await manager.insert_message_chain(
        platform_id=instance,
        user_id=umo,
        message_chain=MessageChain().message(public),
        role="bot",
        sender_id=source.bot_id,
        sender_name="bot",
        max_messages=max(1, int(policy.get("group_message_history_max_cnt", 700))),
    )
    if not stored or not stored.id:
        raise ValueError("平台群消息保存未确认")
    return "ok"


async def synchronize(context, event, delivery, public, policy, logger):
    """插件自身记录已经成功。单项冲突不重做、不触发发送，不影响另一种平台记录。"""

    outcome = []
    for name, enabled in (("pair", policy.sync_conversation), ("group", policy.sync_group_history)):
        if not enabled:
            continue
        try:
            if name == "pair":
                await _pair(context, delivery, public, policy)
                status = "ok"
            elif delivery.notified:
                # 平台负责派发全部响应钩子，不能根据缺失回执猜测其中某个插件是否已写库。
                status = "delegated"
            else:
                status = await _group(context, event, delivery, public)
            log_detail(logger, "[ChatPlus] 平台记录 %s 结果=%s", name, status)
        except Exception as exc:
            log_always(
                logger,
                "warning",
                "[ChatPlus] 平台记录 %s 未确认，不重发，原因=%s",
                name,
                type(exc).__name__,
            )
            status = "unconfirmed"
        outcome.append(f"{name}={status}")
    return ",".join(outcome) or "off"
