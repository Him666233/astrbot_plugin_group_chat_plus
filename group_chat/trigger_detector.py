"""从真实事件的顶层文字、At 和 Reply 取得触发事实。嵌套和展示文字不能升级为点名。"""

from ..common.models.reply_round import Candidate
from ..common.parsers.at_target_resolver import is_at_all_target, read_at_target_fields
from ..common.parsers.component_normalizer import normalize_segment, normalize_segments
from ..common.parsers.event_message_reader import extract_event_message_content
from ..common.parsers.onebot_message_reconciler import recover_onebot_message_chain
from ..common.storage.history_delivery import delivery_identity
from .memory_message import group_memory_message


def top_level(event, bot):
    """不向平台补查，不从渲染前缀或转发正文提取触发事实。"""

    content = extract_event_message_content(event)
    chain = recover_onebot_message_chain(content, event=event)
    texts = []
    mentioned = other = quoted = False
    for item in normalize_segments(chain):
        kind, data = normalize_segment(item)
        if kind in ("plain", "text"):
            text = data.get("text")
            if isinstance(text, str):
                texts.append(text)
        elif kind == "at":
            target, name = read_at_target_fields(item)
            if target and not is_at_all_target(target_id=target, target_name=name):
                mentioned |= str(target) == bot
                other |= str(target) != bot
        elif kind == "reply" and data.get("id"):
            quoted |= str(data.get("sender_id") or "") == bot
    return "".join(texts).strip(), mentioned, quoted, other


def candidate_for(event, collection, reply_input):
    """只有已确认的本次入站才能进入候选，重复和无 ID 消息仍走原有历史策略。"""

    if (
        not collection
        or collection.status != "written"
        or collection.reception is None
        or collection.identity.notice
        or not collection.receipt.evidence
        or collection.receipt is not reply_input.history_receipt
        or collection.reception is not reply_input.reception
    ):
        return None
    msg = group_memory_message(collection)
    if (
        not msg.sender_id
        or msg.sender_id == msg.source.bot_id
        or not delivery_identity(msg.source.bot_id, msg.sender_id, msg.platform_message_id)
        or msg.text != reply_input.ai_visible_text
    ):
        return None
    plain, mentioned, quoted, other = top_level(event, msg.source.bot_id)
    if not plain:
        return None
    return Candidate(msg, collection.reception, plain, mentioned, quoted, other)
