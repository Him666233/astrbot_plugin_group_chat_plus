"""默认回看块数的纯校验。与存储容量、清理策略及 AI 补查额度分开。"""

from .config_integer import parse_config_integer

MAX_DEFAULT_HISTORY_BLOCKS = 20


def validate_default_history_blocks(value: object) -> int:
    """校验配置项，返回块数。0 表示关闭默认回看，非法值交由调用方决定如何处理。"""

    count = parse_config_integer(value, field="default_history_blocks")
    if not 0 <= count <= MAX_DEFAULT_HISTORY_BLOCKS:
        raise ValueError(f"default_history_blocks 必须在 0～{MAX_DEFAULT_HISTORY_BLOCKS} 之间")
    return count
