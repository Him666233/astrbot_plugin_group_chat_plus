"""统一配置入口使用的单字段转换。只处理调用者传入的分区，不读取平台或文件。"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .config_integer import parse_config_integer
from .logging import log_always


def parse_switch(value: object) -> bool:
    """兼容旧配置的字符串开关和整数 0/1。浮点数及其他数字一律拒绝。"""

    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
    raise ValueError("开关值无效")


def parse_string_list(value: object) -> tuple[str, ...]:
    """保留单个字符串和列表内整数 ID 的兼容性。任何坏项使整组失效，不能静默丢项。"""

    if isinstance(value, str):
        value = (value,)
    if not isinstance(value, (tuple, list, set)):
        raise ValueError("列表类型无效")
    result = []
    for item in value:
        # 部分平台使用负数 ID。禁止把布尔、对象、空白等误当成可匹配的标识。
        if type(item) not in (str, int):
            raise ValueError("列表项类型无效")
        text = str(item).strip()
        if not text:
            raise ValueError("列表项为空")
        result.append(text)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class ConfigFields:
    """在固定字段路径下读取普通设置。缺键取模型初值，显式错误优先复用本分区有效旧值。"""

    data: Mapping[str, Any]
    path: str
    defaults: Any
    previous: Any = None

    def switch(self, key: str) -> bool:
        """非准入开关。准入字段另由入口判定，不能靠旧值重新放开。"""

        default = getattr(self.defaults, key)
        try:
            return parse_switch(self.data.get(key, default))
        except ValueError:
            old = getattr(self.previous, key, None)
            result = old if type(old) is bool else default
            log_always(None, "warning", "[ChatPlus] %s.%s 开关无效，已采用 %s", self.path, key, result)
            return result

    def integer(self, key: str, minimum: int, maximum: int) -> int:
        """仅对真正的整数执行范围修正。类型错误不能被截断成合法的 0。"""

        default = getattr(self.defaults, key)
        try:
            number = parse_config_integer(self.data.get(key, default), field=key)
        except ValueError:
            number = None
        if number is not None and minimum <= number <= maximum:
            return number

        old = getattr(self.previous, key, None)
        if type(old) is int and minimum <= old <= maximum:
            result = old
        elif number is None:
            result = default
        else:
            result = min(maximum, max(minimum, number))
        log_always(
            None, "warning", "[ChatPlus] %s.%s 应为 %d～%d 的整数，已采用 %d",
            self.path, key, minimum, maximum, result,
        )
        return result

    def commands(self, key: str) -> tuple[str, ...]:
        """指令规则有坏项时回退整项，不输出任何指令内容。"""

        default = getattr(self.defaults, key)
        try:
            return parse_string_list(self.data.get(key, default))
        except ValueError:
            try:
                result = parse_string_list(getattr(self.previous, key, None))
                source = "上次有效列表"
            except ValueError:
                result, source = default, "默认列表"
            log_always(None, "warning", "[ChatPlus] %s.%s 列表无效，已采用%s", self.path, key, source)
            return result
