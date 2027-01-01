"""在完整组件归一化失败时安全识别少量顶层组件类型。

``normalize_segment`` 需要读取组件业务字段；损坏的动态代理、恶意测试替身或覆盖了
``dict.get`` 的字典子类可能在该过程抛异常。链级展开器仍需要知道这个不可读槽位是否
明确属于自己负责的 At、Reply、Poke 或 Forward，才能写入稳定占位而不是把对象交给
后续 renderer。

本模块只读取三类低风险类型线索：真实 ``dict`` 存储的 ``type``、对象类名，以及对象的
``type`` 属性。它绝不读取目标 ID、正文、引用链等业务数据，因此只能用于选择失败回退，
不能用于证明组件内容可信，更不能替代正常的 ``normalize_segment``。
"""

from __future__ import annotations

from typing import Any


_TYPE_ALIASES = {
    "atall": "at",
    "at_all": "at",
    # forward_msg 是 OneBot 生态常见别名；Nodes/Node 在顶层出现时也表示内联合并转发。
    "forward_msg": "forward",
    "forwardmsg": "forward",
    "nodes": "forward",
    "node": "forward",
    "groupincrease": "group_increase",
}
"""把只影响槽位类型的常见别名收敛到链级展开器使用的标准名称。"""


def safe_component_type_name(segment: Any) -> str:
    """尽量返回不可读组件的规范小写类型名；无法安全确认时返回空字符串。

    该结果只表达“槽位外形像某类型”，不表达其中字段有效或事件真实。调用方应先使用
    ``normalize_segment``；只有完整归一化抛异常时，才用这里的结果决定固定占位回退。
    """

    try:
        segment_class = type(segment)
    except Exception:
        # 极端代理连 ``type`` 都不可用时，没有任何安全类型事实可供判断。
        return ""

    try:
        is_dict_segment = issubclass(segment_class, dict)
    except Exception:
        is_dict_segment = False
    if is_dict_segment:
        try:
            # 直接调用内建 dict.get，绕过字典子类可能覆盖并抛错的实例 ``get`` 方法。
            return _normalize_component_type(dict.get(segment, "type", ""))
        except Exception:
            return ""

    try:
        class_name = _normalize_component_type(segment_class.__name__)
    except Exception:
        class_name = ""
    if class_name:
        # AstrBot 标准组件和多数测试替身直接以 At/Reply/Poke 命名。类名不需要读取实例
        # 属性，即使实例覆盖 ``__getattribute__`` 并对所有业务字段抛错也仍然可用。
        if class_name in {
            "at",
            "reply",
            "poke",
            "forward",
            "forwardmsg",
            "nodes",
            "node",
            "notice",
            "groupincrease",
        }:
            return _TYPE_ALIASES.get(class_name, class_name)

    try:
        # 对通用平台组件再尝试只读 type。显式调用 object.__getattribute__ 可避开实例自定义
        # 的同名实现；属性描述符本身若抛错会被本层捕获并按无法确认处理。
        raw_type = object.__getattribute__(segment, "type")
    except Exception:
        return ""
    return _normalize_component_type(raw_type)


def looks_like_component_type(segment: Any, expected_type: str) -> bool:
    """判断不可读槽位是否明确像指定类型，任何读取异常都安全返回 ``False``。"""

    expected = _normalize_component_type(expected_type)
    if not expected:
        return False
    return safe_component_type_name(segment) == expected


def _normalize_component_type(value: Any) -> str:
    """把字符串或枚举式类型值压成链级展开器使用的小写末级名称。"""

    try:
        raw_value = getattr(value, "value", value)
    except Exception:
        raw_value = value
    try:
        text = str(raw_value or "").strip().lower()
    except Exception:
        return ""
    if "." in text:
        # 兼容 ``ComponentType.Poke``、``MessageType.AT`` 等枚举字符串表示。
        text = text.rsplit(".", 1)[-1].strip()
    return _TYPE_ALIASES.get(text, text)
