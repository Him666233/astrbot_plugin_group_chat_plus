"""标识符辅助工具。

这里的 ID 不是业务上的用户 ID，而是“事件级消息标识”。它的主要用途是把
高优先级指令预扫描和低优先级群聊接收器连接起来：
    command_filter_handler 标记 message_id -> handle_message 用同一个 message_id 查询

平台如果提供 message_obj.message_id，就附加平台、账号和会话作用域；没有时才构造内容兜底键。
"""

from typing import Any

from .logging import log_detail


def get_platform_message_id(event: Any) -> str:
    """只读平台原生消息 ID。历史记录不使用可能包含正文的指令关联备用键。"""

    value = _safe_attr(_safe_attr(event, "message_obj"), "message_id")
    # 部分适配器会留下布尔标记或空容器。把这些对象转成相同的字符串会误合并不同消息。
    if not isinstance(value, str) and type(value) is not int:
        return ""
    return "0" if type(value) is int and value == 0 else _safe_text(value)


def get_event_message_id(event: Any) -> str:
    """返回用于跨处理器通信的稳定消息标识。

    参数:
        event: AstrBot 消息事件。

    返回:
        优先返回带平台/账号/会话作用域的原生 message_id；否则用事件字段构造兜底键。

    注意:
        兜底键不是永久唯一 ID，只是为了同一轮事件流中尽量稳定匹配。
        不应把它当数据库主键或长期历史记录 ID。
    """

    # message_obj 是 AstrBot 事件里承载原始消息元数据的对象。动态事件代理可能在读取
    # 属性时直接抛错，因此它和后面的 message_id/timestamp 必须各自失败关闭。
    message_obj = _safe_attr(event, "message_obj")

    # message_id 是平台提供的原生消息 ID。它只在当前平台/账号/会话内可靠，不能直接
    # 作为插件级标记表的全局键：Telegram 等适配器会在不同群里重复使用同一个数字 ID。
    message_id = _safe_text(_safe_attr(message_obj, "message_id"))
    if message_id:
        # 给原生 ID 加上事件作用域，保证不同适配器、机器人账号、群/私聊会话不会串标记。
        # get_platform_id 是较新的公开 getter；缺失时回退到平台名称，兼容旧 AstrBot。
        platform_id = _call(event, "get_platform_id") or _call(event, "get_platform_name")
        scope_parts = (
            platform_id,
            _call(event, "get_self_id"),
            _call(event, "get_group_id"),
            _call(event, "get_session_id"),
        )
        scoped_parts = "|".join(scope_parts)
        return f"native|{scoped_parts}|{message_id}"

    # 部分适配器没有 message_id。组合多个事件字段可降低碰撞概率，
    # 同时让高优先级和低优先级 handler 在同一条事件上得到一致结果。
    parts = [
        _call(event, "get_platform_name"),
        _call(event, "get_group_id"),
        _call(event, "get_sender_id"),
        # timestamp 不是单独可靠 ID，但和平台/群/发送者/正文组合后可以降低短期碰撞概率。
        _safe_text(_safe_attr(message_obj, "timestamp")),
        _call(event, "get_message_str"),
    ]
    # 用 | 拼接只是为了构造同一轮事件流内稳定可比较的字符串。
    # 这个兜底键不适合长期存储，因为同一用户在同一秒发相同文本仍可能碰撞。
    fallback_id = "|".join(parts)
    if not fallback_id.strip("|"):
        # 所有字段都不可读时，常量 "||||" 会让不同事件共享同一个 ID，导致指令标记
        # 跨消息误命中。此时按“ID 缺失”失败关闭：不写入指令标记，也不跳过任何消息。
        log_detail(
            None,
            "[ChatPlus] 消息 ID 字段全部不可读，按缺失 ID 失败关闭（不写入指令标记）",
        )
        return ""
    return fallback_id


def _call(event: Any, method_name: str) -> str:
    """安全调用事件取值方法。

    ID 兜底构造不能因为某个平台方法缺失而失败，所以这里统一吞掉异常并返回空字符串。
    """

    # method 是事件对象上的取值方法，例如 get_group_id。动态代理可能在读取方法属性时
    # 就抛错，而不是等到调用阶段，因此 getattr 也必须位于独立异常边界内。
    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    if not callable(method):
        # 方法不存在时返回空字符串，让组合键仍能生成；缺字段只会降低唯一性，不应中断流程。
        return ""
    try:
        # 调用成功后统一转字符串，因为最终 message_id 兜底键只做字符串比较。
        return _safe_text(method())
    except Exception:
        # 某些平台方法在特殊事件上会抛异常。这里吞掉异常，是为了指令过滤不要因为
        # 兜底 ID 构造失败而影响消息继续进入正常处理。
        return ""


def _safe_attr(source: Any, attr_name: str) -> Any:
    """安全读取一个事件/消息对象属性；该来源不可读时返回 ``None``。"""

    if source is None:
        return None
    try:
        return getattr(source, attr_name, None)
    except Exception:
        # message_obj、message_id、timestamp 都可能由动态 descriptor 提供；一个字段失败
        # 不能阻止组合键继续使用其余平台、群、发送者和正文字段。
        return None


def _safe_text(value: Any) -> str:
    """把 ID 组成字段安全转换为去除首尾空白的字符串。"""

    try:
        return str(value or "").strip()
    except Exception:
        # 极端代理值连 __str__ 都可能失败；该字段按缺失处理，其余组合键继续保留。
        return ""
