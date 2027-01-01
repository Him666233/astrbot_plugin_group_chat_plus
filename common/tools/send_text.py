"""AI2 唯一的自有工具。生成已验证的意向，实际发送在原事件回调完成。"""

from ..models.reply_round import Proposal
from ..platform.llm_client import function


def schema(count, limit):
    return function(
        "send_text",
        "选中问题并提交唯一的公开文字。不能和查询工具混用，提交后请结束。",
        {
            "message_no": {
                "type": "integer",
                "minimum": 1,
                "maximum": count,
                "description": "本轮目标候选号",
            },
            "text": {
                "type": "string",
                "minLength": 1,
                "maxLength": limit,
                "description": "仅限对群友公开的文字",
            },
        },
    )


def proposal(args, count, limit, bound=None):
    """不允许模型指定账号、群、任意消息 ID，禁止控制标记或内部推理混出。"""

    if set(args) != {"message_no", "text"}:
        return None
    target, text = args["message_no"], args["text"]
    if (
        type(target) is not int
        or not 1 <= target <= count
        or bound is not None
        and target != bound
        or type(text) is not str
        or not text.strip()
        or len(text) > limit
        or any(token in text.lower() for token in ("<think", "</think", "<analysis", "[cq:"))
        or any(ord(char) < 32 and char not in "\n\t\r" for char in text)
    ):
        return None
    text.encode("utf-8")
    return Proposal(target, text.strip())
