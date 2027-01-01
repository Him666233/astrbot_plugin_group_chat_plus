"""从平台事件安全读取结构化消息内容。

AstrBot 包装后的 ``message_obj.message`` 通常已经足够处理普通组件，但合并转发在部分
适配器中只会保留一个精简 ``Forward(id=...)``；同一事件的 ``raw_message`` 里却仍可能
保存完整 ``nodes/content``。因此这里分别提供“包装消息链”和“平台 raw 消息链”两个
只读入口，交由转发链展开器按槽位序号配对，而不是把两份来源粗暴拼成一条消息。
"""

from __future__ import annotations

from typing import Any

from ..utils.logging import log_always, log_detail


def extract_event_message_content(event: Any) -> Any:
    """按公开消息 getter、包装链、文本方法和文本字段的顺序读取正文。

    参数:
        event: 当前平台事件；每个方法/属性都可能缺失或在读取时抛错。

    返回:
        第一个按本层规则有效的消息来源；保留原对象，不改写或拼接不同来源。
        所有来源不可用时返回空字符串，由调用方决定按空消息退出还是继续其专用处理。

    get_messages 成功返回的非 None 值拥有优先权，空列表也不再读取旧包装链。
    包装链为空时则允许退到纯文本；文本方法成功返回空值后同样停止，不复活旧字段。
    本函数不读取 raw、不恢复丢失槽位，OneBot At/File 恢复由调用方独立执行。
    """

    try:
        get_messages = getattr(event, "get_messages", None)
        if callable(get_messages):
            messages = get_messages()
            if messages is not None:
                # 成功返回空链也属于明确结果，不能复活上游已主动清除的包装内容。
                return messages
    except Exception as exc:
        log_detail(None, "[ChatPlus] get_messages 读取失败，继续尝试消息对象: %s", exc)

    message_obj = None
    try:
        message_obj = getattr(event, "message_obj", None)
        chain = (
            getattr(message_obj, "message", None)
            if message_obj is not None
            else None
        )
    except Exception as exc:
        # 消息对象字段也是公开文档定义的来源，失败后仍保留纯文本备用路径。
        log_detail(None, "[ChatPlus] 消息链属性读取失败，继续尝试纯文本: %s", exc)
        chain = None
    if chain is not None:
        # 公开 getter 缺失时，空的包装链不阻断最后一层纯文本读取。
        try:
            if bool(chain):
                return chain
        except Exception:
            # 链容器真值不可读时不丢弃它；后续解析器可以继续对该对象做自己的隔离回退。
            return chain

    try:
        get_message_str = getattr(event, "get_message_str", None)
    except Exception as exc:
        log_detail(None, "[ChatPlus] 文本读取方法不可用，继续尝试文本字段: %s", exc)
        get_message_str = None
    if callable(get_message_str):
        try:
            # 调用成功但无文字属于合法结果；只有方法不可用或异常才继续读低优先级字段。
            text = get_message_str() or ""
            log_detail(None, "[ChatPlus] 采用事件纯文本备用结果")
            return text
        except Exception as exc:
            # 方法层均失败后只能尝试文本字段；字段也不可读时按空处理。
            log_always(
                None,
                "warning",
                "[ChatPlus] 事件文本方法读取失败，继续尝试文本字段: %s",
                exc,
            )
            # 方法失败仍可读取官方消息对象/事件的文本字段。
            pass
    for source in (event, message_obj):
        try:
            text = getattr(source, "message_str", None)
            if isinstance(text, str):
                # 空字符串也是来源的明确结果，不能因为为空又采用后一个对象的旧文本。
                log_detail(None, "[ChatPlus] 采用备用文本字段")
                return text
        except Exception as exc:
            log_detail(None, "[ChatPlus] 备用文本字段不可读，继续检查剩余来源: %s", exc)
            continue
    log_detail(None, "[ChatPlus] 无可读消息内容，返回空文本")
    return ""


def extract_event_raw_message_content(event: Any) -> Any:
    """安全读取平台 raw 事件中保存的原始消息内容。

    返回值只用于补足包装组件丢失的结构字段。函数不会修改 ``raw_message``，也不会把
    notice 的任意字段当成正文；只有明确的消息承载字段或 raw 本身就是消息链时才返回。
    读取失败时返回 ``None``，让调用方继续使用包装后的 ``source_content``。
    """

    try:
        message_obj = getattr(event, "message_obj", None)
    except Exception as exc:
        log_detail(None, "[ChatPlus] raw 消息对象不可读，跳过 raw 增强来源: %s", exc)
        message_obj = None
    if message_obj is None:
        return None

    try:
        raw_message = getattr(message_obj, "raw_message", None)
    except Exception as exc:
        # 动态平台代理读取 raw_message 也可能抛错；raw 来源只是增强信息，失败不能影响
        # 已经能够从 message_obj.message 读取的主链。
        log_detail(None, "[ChatPlus] raw_message 不可读，跳过 raw 增强来源: %s", exc)
        return None

    return _extract_raw_message_payload(raw_message)


def _extract_raw_message_payload(raw_message: Any) -> Any:
    """从 raw 事件外壳中提取明确的消息链载荷。"""

    if raw_message is None:
        return None
    if isinstance(raw_message, (list, str)):
        # 部分适配器直接把 OneBot message 数组或 JSON 字符串放进 raw_message。
        return raw_message
    if not isinstance(raw_message, dict):
        # 未知代理对象不做反射式深挖，避免把不可信业务属性误当正文。
        return None

    # OneBot v11 常用 message；其他适配器可能使用 content/chain/messages。只接受这些
    # 明确表示消息内容的键，不读取 raw_message/event/message_str 等纯摘要字段来替代组件链。
    for key in ("message", "content", "chain", "messages"):
        try:
            # 直接调用内建 dict.get，绕开字典子类可能覆写并抛错的实例方法。
            value = dict.get(raw_message, key)
        except Exception:
            return None
        if value is not None:
            return value
    return None
