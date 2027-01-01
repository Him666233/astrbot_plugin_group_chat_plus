"""将本轮实际可见的入站小块复制进独立大块。只归档最终公开结果，避免递归复制。"""

import hashlib
import json
import math
from uuid import UUID

from ..models.memory_message import MemorySource
from ..models.reply_round import RoundView


def compact(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def checksum(source: MemorySource, round_id: str, body: str) -> str:
    """检测错挂会话及意外损坏。不是对恶意篡改的认证。"""

    owner = (source.scope, source.unified_msg_origin, source.bot_id, source.group_id, round_id)
    return hashlib.sha256((compact(owner) + body).encode("utf-8")).hexdigest()


def make_snapshot(view: RoundView, center: int, public: str, timestamp: float) -> dict:
    """编号从本大块独立起算，含同块前文和全部已采用小块。以本地引用指向问题。"""

    if type(center) is not int or not 1 <= center <= len(view.candidates):
        raise ValueError("选中编号越界")
    blocks, question, seen = [], None, set()
    serial = 0
    for ordinal, block in enumerate(view.blocks, 1):
        records = []
        for message in block.messages:
            serial += 1
            number = message.candidate
            if number:
                if type(number) is not int or number in seen or not 1 <= number <= len(view.candidates):
                    raise ValueError("候选编号重复或越界")
                candidate = view.candidates[number - 1].message
                if (
                    candidate.source != view.source
                    or candidate.text != message.text
                    or candidate.sender_id != message.sender
                    or candidate.received_at != message.received
                    or candidate.history_receipt is None
                    or candidate.history_status != "written"
                    or candidate.history_receipt.block_id != block.key
                    or candidate.history_receipt.message_id != message.position
                ):
                    raise ValueError("候选正文或来源不一致")
                seen.add(number)
                if number == center:
                    question = f"M{serial}"
            records.append(
                {
                    "编号": f"M{serial}",
                    "发言人": message.sender,
                    "内容": message.text,
                    "接收时间": message.received,
                    "本轮": bool(number),
                }
            )
        blocks.append({"小块": f"B{ordinal}", "消息": records})
    if len(seen) != len(view.candidates) or not question:
        raise ValueError("回合缺少中心或候选")
    data = {
        "大块": view.round_id,
        "历史": blocks,
        "选中": question,
        "助手": {"编号": f"M{serial + 1}", "公开回复": public, "时间": timestamp},
    }
    validate_snapshot(data, view.round_id)
    return data


def _valid_time(value) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def validate_snapshot(data: dict, round_id: str) -> None:
    """校验结构、组内编号、中心和时间。不能把截断的小块交给下次模型。"""

    if (
        type(data) is not dict
        or set(data) != {"大块", "历史", "选中", "助手"}
        or UUID(hex=round_id).hex != round_id
        or data["大块"] != round_id
    ):
        raise ValueError("回合编号不一致")
    serial, selected = 0, False
    if not isinstance(data["历史"], list) or not 1 <= len(data["历史"]) <= 70:
        raise ValueError("大块结构损坏")
    for index, block in enumerate(data["历史"], 1):
        if (
            type(block) is not dict
            or set(block) != {"小块", "消息"}
            or block["小块"] != f"B{index}"
            or not isinstance(block["消息"], list)
            or not 1 <= len(block["消息"]) <= 200
        ):
            raise ValueError("小块编号或容量损坏")
        for message in block["消息"]:
            serial += 1
            if (
                type(message) is not dict
                or set(message) != {"编号", "发言人", "内容", "接收时间", "本轮"}
                or message["编号"] != f"M{serial}"
                or not isinstance(message["内容"], str)
                or not message["内容"].strip()
                or not isinstance(message["发言人"], str)
                or not message["发言人"].strip()
                or not _valid_time(message["接收时间"])
                or type(message["本轮"]) is not bool
            ):
                raise ValueError("往轮消息不完整")
            if message["编号"] == data["选中"]:
                selected = message["本轮"]
    answer = data["助手"]
    if (
        type(answer) is not dict
        or set(answer) != {"编号", "公开回复", "时间"}
        or not selected
        or answer["编号"] != f"M{serial + 1}"
        or not isinstance(answer["公开回复"], str)
        or not answer["公开回复"].strip()
        or not _valid_time(answer["时间"])
    ):
        raise ValueError("回合回复或中心不完整")
