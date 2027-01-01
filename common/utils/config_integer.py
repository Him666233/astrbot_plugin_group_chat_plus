"""公用配置整数解析。只判断类型和表示形式，不读取配置、不指定业务范围。"""

from __future__ import annotations


def parse_config_integer(value: object, *, field: str) -> int:
    """接收整数或十进制整数字符串，拒绝布尔值、小数及隐式截断。"""

    # False 不得转成 0，否则可能意外关闭清理。字符串允许首尾空白和单个正负号。
    if type(value) is int:
        return value
    if isinstance(value, str):
        text = value.strip()
        digits = text[1:] if text.startswith(("+", "-")) else text
        if digits.isdecimal():
            try:
                return int(text, 10)
            except ValueError:
                # 极长的数字字符串可能达到解释器转换限制，统一向调用方报告字段错误。
                pass
    raise ValueError(f"{field} 必须是整数")
