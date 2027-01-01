"""本轮短编号的生命周期和选中事件检查。平台账号、身份和群号均不可由模型提供。"""

from ..common.models.reply_round import Advice
from .history_handoff import read_history_identity
from .trigger_detector import top_level


def local_advice(grades):
    """同分时优先本轮后到的消息，AI1 和 AI2 后续仍可更换中心。"""

    scores = {i: grade.score for i, grade in enumerate(grades, 1)}
    return Advice(scores, max(scores, key=lambda i: (scores[i], i)))


def event_matches(event, candidate, logger, *, allow_sent=False):
    """等待前后都重新读取真实事件。其他处理器占用、改文、换人或换群时不继续。"""

    try:
        if (
            event.is_stopped()
            or not getattr(event, "call_llm", False)
            or not allow_sent
            and getattr(event, "_has_send_oper", False)
        ):
            return False
        identity = read_history_identity(event, None, logger)
        msg = candidate.message
        return (
            identity is not None
            and identity.source.umo == msg.source.unified_msg_origin
            and identity.source.group_id == msg.source.group_id
            and identity.bot_id == msg.source.bot_id
            and identity.sender_id == msg.sender_id
            and identity.platform_message_id == msg.platform_message_id
            and top_level(event, identity.bot_id)
            == (candidate.plain, candidate.mentioned, candidate.quoted, candidate.other)
        )
    except Exception:
        return False
