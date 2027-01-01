"""接收时留下的只读依据。只在本次处理期间使用，不保存正文和平台对象。"""

from dataclasses import dataclass
from math import isfinite

from .memory_message import MemorySource


@dataclass(frozen=True, slots=True, repr=False)
class ReceptionEvidence:
    """在解析出口、提交历史之前建立。接收顺序、解析配置代次都只在本接收器内有效。

    来源包含平台实例、完整 UMO、账号和独立群号。原生 ID 允许缺失，绝不能用
    消息正文替代。写入状态和原地址随同一次采集结果另行传递，不能从这里推断。
    """

    source: MemorySource
    sender_id: str
    platform_message_id: str
    received_at: float
    arrival_sequence: int
    parse_revision: int
    fingerprint: bytes

    def __post_init__(self) -> None:
        if type(self.source) is not MemorySource:
            raise ValueError("需要已核实的消息来源")
        if type(self.sender_id) is not str or type(self.platform_message_id) is not str:
            raise ValueError("无效的消息身份")
        if type(self.received_at) is not float or not isfinite(self.received_at) or self.received_at < 0:
            raise ValueError("接收时间无效")
        if any(type(n) is not int or n < 1 for n in (self.arrival_sequence, self.parse_revision)):
            raise ValueError("接收顺序或解析配置代次无效")
        if type(self.fingerprint) is not bytes or len(self.fingerprint) != 16:
            raise ValueError("接收校验值无效")
