"""记录和复核解析出口，适用于群聊与已独立核实来源的私聊。全程不读库、不写日志。"""

from hashlib import blake2s
import json

from ..models.memory_message import MemorySource
from ..models.reception import ReceptionEvidence


def capture_reception(
    source: MemorySource, *, text: str, sender_id: str, platform_message_id: str,
    received_at: float, arrival_sequence: int, parse_revision: int,
) -> ReceptionEvidence:
    """只对已完成解析的原文建立凭据。原文包括空白和元数据，禁止先规范化或重新渲染。

    校验值只用于识别接收后的意外替换，不能证明源头解析无误、消息已经提交或可以跨账号读取。
    不把正文写入目录，也不使用到达序为无回执消息推断历史位置。
    """

    if type(text) is not str or not text.strip():
        raise ValueError("接收依据缺少有效正文")
    if type(source) is not MemorySource:
        raise ValueError("无法核实消息来源")
    identity = (
        source.scope, source.unified_msg_origin, source.bot_id, source.group_id,
        sender_id, platform_message_id, received_at, arrival_sequence, parse_revision,
    )
    digest = blake2s(digest_size=16)
    digest.update(json.dumps(identity, ensure_ascii=True).encode("ascii"))
    digest.update(text.encode("utf-8", errors="surrogatepass"))
    return ReceptionEvidence(
        source, sender_id, platform_message_id, received_at, arrival_sequence,
        parse_revision, digest.digest(),
    )


def matches_reception(
    original: ReceptionEvidence, source: MemorySource, *, text: str, sender_id: str,
    platform_message_id: str,
) -> bool:
    """复核同次交接的身份和正文。时间、到达序和解析代次沿用原证据，不从当前时钟或配置重取。"""

    if type(original) is not ReceptionEvidence:
        return False
    return original == capture_reception(
        source, text=text, sender_id=sender_id, platform_message_id=platform_message_id,
        received_at=original.received_at, arrival_sequence=original.arrival_sequence,
        parse_revision=original.parse_revision,
    )
