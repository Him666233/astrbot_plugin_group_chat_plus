"""通用/嵌套作用域的未验证 Poke 组件解析器。

本模块没有当前平台 raw notice，因此不能证明组件对应真实动作。它只把 Reply、Forward
等内部作用域里的 Poke 形态转换为“未验证组件”文本。当前主消息顶层 Poke 必须走
``current_poke_parser`` 的受信事件判定，不能调用这里冒充真实事件。
"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .placeholders import POKE_UNKNOWN
from .sender_parser import parse_sender_display
from .value_reader import first_non_empty, normalize_id


def parse_poke_segment(
    poke_segment: Any = None,
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    target_name: Any = "",
    target_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """把缺少受信事件事实的 Poke 组件解析为可读的未验证文本。

    参数:
        poke_segment: Poke 组件、平台字典消息段，或戳一戳数据字典。
        sender_name/sender_id: 戳一戳发起者信息；缺失时从组件数据中兜底读取。
        target_name/target_id: 戳一戳目标信息；缺失时从组件数据中兜底读取。
        self_id/self_name: AI 当前账号信息，用于把目标或发起者标记为“你”。

    返回:
        形如 “[未验证戳一戳组件: A(ID:x) -> B(ID:y)]” 的文本；目标未知时返回占位文本。
    """

    # data 是从 poke_segment 里提取出的戳一戳字段字典。后面的 resolved_* 变量都只从
    # 显式参数或 data 里取值，不再直接操作原组件，避免把平台对象版本差异扩散出去。
    data = _coerce_poke_data(poke_segment)

    # 字段名按“显式参数优先、组件数据兜底”的接口约定解析。
    # sender_id 表示发起戳一戳的人；显式值由调用方选择并具有参数优先级，但本解析器没有
    # raw notice 真实性来源，所以这种优先级不代表平台可信。组件别名只用于缺值展示兜底。
    resolved_sender_id = normalize_id(
        sender_id or first_non_empty(data, ("sender_id", "user_id", "operator_id"))
    )
    # resolved_sender_name 是发起者显示名。名字只用于展示，ID 才用于判断是否是 AI 自己。
    resolved_sender_name = sender_name or first_non_empty(
        data,
        ("sender_name", "nickname", "name"),
    )
    # resolved_target_id 表示被戳的目标用户。显式 target_id 具有接口参数优先级；没有显式
    # 值时，组件的 target_id/id/qq/target_user_id 必须全部一致，冲突则失败关闭为空目标。
    resolved_target_id = _normalize_poke_target_id(target_id) or _consistent_poke_target_id(
        data,
        ("target_id", "id", "qq", "target_user_id"),
    )
    # resolved_target_name 是被戳目标的显示名。它不能替代 target_id，只作为文本展示兜底。
    resolved_target_name = target_name or first_non_empty(
        data,
        ("target_name", "target_nickname", "name"),
    )

    if not resolved_sender_id and not resolved_target_id:
        # 负向判断：发起者 ID 和目标 ID 都没有时，这个戳一戳无法表达“谁戳了谁”。
        # 这里返回统一占位而不是空字符串，是因为消息中出现了未验证的 Poke 组件形态；
        # 后续 LLM 至少能知道存在这种未验证互动表示，但不能把它理解成平台真实动作。
        return POKE_UNKNOWN

    # 发起者和目标都走 sender_display，这样戳到 AI 自己时也会标成“你”。
    sender_text = parse_sender_display(
        sender_name=resolved_sender_name,
        sender_id=resolved_sender_id,
        self_id=self_id,
        self_name=self_name,
    )
    target_text = parse_sender_display(
        sender_name=resolved_target_name,
        sender_id=resolved_target_id,
        self_id=self_id,
        self_name=self_name,
    )
    # 返回箭头形式，是为了明确关系方向：左边是动作发起者，右边是被戳目标。
    # 这个文本随后会被 component_slot_parser 包进 block_text，独立成块写入消息正文。
    return f"[未验证戳一戳组件: {sender_text} -> {target_text}]"


def extract_poke_target_id(poke_segment: Any = None, *, target_id: Any = "") -> str:
    """提取戳一戳目标 ID。

    参数:
        poke_segment: Poke 组件、平台字典消息段，或戳一戳数据字典。
        target_id: 调用方已经拿到的目标 ID，优先返回。

    返回:
        目标 ID 字符串；无法提取时返回空字符串。
    """

    # explicit_target_id 是调用方按本接口显式指定的目标 ID。只要它有效，就不再读组件；
    # 这是普通参数优先级，不表示这里验证过目标对应真实平台动作。
    explicit_target_id = _normalize_poke_target_id(target_id)
    if explicit_target_id:
        return explicit_target_id
    # 常见目标字段有 target_id/id/qq/target_user_id。这里先过滤 Poke 默认空值，再要求所有
    # 有效别名一致：例如 id=222、qq=999 不能按字段顺序随意选一个，否则真实 raw notice
    # 可能错误地升级一份自相矛盾的用户可控组件。
    data = _coerce_poke_data(poke_segment)
    # 找不到目标 ID 时返回 ""。这个空字符串会让上层按“无目标 ID”处理，
    # 而不是抛异常中断整条消息解析。
    return _consistent_poke_target_id(
        data,
        ("target_id", "id", "qq", "target_user_id"),
    )


def _coerce_poke_data(value: Any) -> dict[str, Any]:
    """把戳一戳输入统一转换为数据字典。

    参数:
        value: Poke 组件、完整消息段或已经是数据字典的对象。

    返回:
        可供戳一戳解析器读取的浅拷贝字典。
    """

    if value is None:
        # None 表示调用方没有传组件或平台事件缺失戳一戳数据。返回空 dict，
        # 让上层通过 resolved_* 的空值逻辑走统一占位，而不是在这里报错。
        return {}
    if isinstance(value, dict) and "type" not in value:
        # 已经是戳一戳 data dict 时直接复制，不再走 normalize_segment。
        # 复制一份的目的：后续解析只读这份数据，即使未来增加清洗也不污染调用方字典。
        return dict(value)
    # 其他形态可能是完整消息段 {"type":"poke","data":...} 或 AstrBot Poke 组件。
    # normalize_segment 负责把这些差异统一成 data dict。
    try:
        _, data = normalize_segment(value)
    except Exception:
        # 坏 Poke 组件或覆写 get 的 dict 无法归一化时按空数据处理，走统一占位。
        return {}
    return data


def _normalize_poke_target_id(value: Any) -> str:
    """归一化 Poke 目标 ID，并排除 AstrBot 组件使用的空目标默认值 0。

    AstrBot ``Poke.id`` / ``Poke.qq`` 的默认值是 0，组件自己的 ``target_id()``
    也会明确跳过它。普通 ``normalize_id`` 会把数字 0 转成字符串 ``"0"``，因此
    Poke 解析必须再收紧一层，避免把默认值误写成真实用户 ID。
    """

    resolved = normalize_id(value)
    if resolved.lower() in {"", "0", "none", "null"}:
        return ""
    return resolved


def _consistent_poke_target_id(
    data: dict[str, Any],
    keys: tuple[str, ...],
) -> str:
    """读取相互一致的有效目标别名；多个有效值冲突时失败关闭为空字符串。"""

    resolved_candidates: list[str] = []
    for key in keys:
        if key not in data:
            # 字段不存在时继续尝试下一种平台别名。
            continue
        resolved = _normalize_poke_target_id(data.get(key))
        if resolved:
            # 只有通过 Poke 专用 0/None/null 过滤的值才参与一致性判断；默认 id=0 不会与
            # 后续 qq=真实ID 形成假冲突，保持既有兼容行为。
            resolved_candidates.append(resolved)

    if not resolved_candidates:
        # 所有别名都缺失或只是默认空值时返回空字符串，由当前 Poke 防伪层按未知目标处理。
        return ""
    first_candidate = resolved_candidates[0]
    if any(candidate != first_candidate for candidate in resolved_candidates[1:]):
        # 组件字段属于未验证输入。存在两个不同有效目标时不猜测平台版本或字段优先级，
        # 统一失败关闭，避免其中恰好匹配 raw target 的别名把矛盾组件升级为真实事件。
        return ""
    return first_candidate
