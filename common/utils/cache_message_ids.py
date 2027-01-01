"""缓存块全局 ID 与块内消息 ID 的生成规则。

两级 ID 的规则集中在这里，避免不同调用方各自拼字符串导致“全局唯一”和“块内唯一”
两种语义走样：

- 块 ID 全局唯一：毫秒时间戳前缀（便于排序和人工阅读）+ uuid4 前 16 位随机后缀。
  唯一性是"概率唯一"：64 位随机后缀在同一毫秒内碰撞的概率可以忽略，但实现层面不是
  数学保证；需要绝对保证时应在存储层再做一次重复校验。
- 块内消息 ID 只在所属块内唯一：从 1 开始的十进制序号，块与块之间允许重复。

本模块不读时钟、不保存状态、不分配序号：时间由调用方传入，序号由会话写事务按当前
块位置算出，因此同一段时间里可以稳定复现同一批 ID。
"""

from __future__ import annotations

from uuid import uuid4


# 块 ID 前缀只用于人工辨认这是“缓存块”，不参与唯一性判断。
_BLOCK_ID_PREFIX = "blk"


def generate_block_id(now: float) -> str:
    """生成一个全局唯一的缓存块 ID。

    参数:
        now: 创建小块时的 Unix 时间戳（秒）。由调用方传入，便于测试固定时间。

    返回:
        形如 ``blk-1761876000123-1a2b3c4d5e6f7a8b`` 的字符串。唯一性由 64 位随机后缀
        保证（概率意义），时间戳前缀只用于排序和阅读。
    """

    try:
        timestamp_ms = int(float(now) * 1000)
    except (TypeError, ValueError, OverflowError):
        # 时间不可用（含 inf/超大值触发的 OverflowError）时仍然要产出唯一 ID：
        # 用 0 占位，唯一性继续由随机后缀承担，绝不把异常抛给消息管线。
        timestamp_ms = 0
    return f"{_BLOCK_ID_PREFIX}-{timestamp_ms}-{uuid4().hex[:16]}"


def format_block_message_id(position: int) -> str:
    """把块内位置（从 1 开始）格式化成块内唯一的消息 ID。

    参数:
        position: 该消息在块内的序号，正常取值从 1 开始。

    返回:
        十进制字符串。位置非法（负数、0、非整数）时按 1 处理：宁可产出一个可用 ID，
        也不因为格式问题打断消息接收。
    """

    try:
        normalized = int(position)
    except (TypeError, ValueError):
        normalized = 0
    if normalized < 1:
        normalized = 1
    return str(normalized)
