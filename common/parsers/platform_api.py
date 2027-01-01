"""解析连续链共用的平台公开 API 辅助函数。

当前发送者、Reply、At、Poke、成员加入事件和合并转发都可能需要查询平台资料
或按 ID 拉取原消息。
本模块统一封装这些“可选且不可靠”的 API 调用：
1. 优先从 event.bot.api 找到官方文档展示的 call_action，再兼容 bot.call_action。
2. 给平台调用加超时和异常保护。
3. 对 get_msg 返回值做统一消息节点归一化。
4. 用同一个 parse_context 共享成员/消息缓存和 API 次数限制，避免连续链或嵌套解析失控。

入口选择、一次调用和业务重试分别负责自己的职责：resolve_call_action 只选一个入口，
call_action_safely 只执行一次请求，带缓存的获取函数才按需要尝试参数变体。任何备用
调用同样先占用共享额度；调用失败后不会暗中切换入口重发，也不会转向 AstrBot 内部模块。
"""

from __future__ import annotations

import asyncio
from types import MethodType
from typing import Any

from .value_reader import normalize_id, safe_json_loads
from ..utils.log_alerts import log_degradation, log_recovery
from ..utils.logging import log_detail


_LOG_ACTIONS = frozenset({
    "get_login_info", "get_group_info", "get_group_member_info",
    "get_stranger_info", "get_msg", "get_forward_msg",
})


API_TIMEOUT_SECONDS = 5.0
"""单次平台公开 API 调用超时时间。"""

API_CALL_HARD_LIMIT = 30
"""单条消息内身份、发送者、Reply、At、Poke、成员加入和转发共用的 API 调用总硬上限。"""


def resolve_call_action(*, event: Any = None, bot: Any = None) -> Any:
    """从 event 或 bot 中解析公开 call_action 调用入口。

    参数:
        event: 当前 AstrBot 事件，可能带 bot。
        bot: 显式平台 bot 对象，优先于 event.bot。

    返回:
        可调用的 call_action；找不到时返回 None。

    优先级:
        显式 bot 优先于 event.bot；在选定 bot 上，api.call_action 优先于 call_action。
        这里只判断属性是否可读、是否可调用，不发送探测请求。公开入口存在但实际调用
        失败时，由上层按预算决定下一步，不能在这里隐式重发一次相同请求。
    """

    target_bot = bot
    if target_bot is None and event is not None:
        # event.bot 是最常见的 AstrBot 访问平台 bot 的路径。
        try:
            target_bot = getattr(event, "bot", None)
        except Exception as exc:
            log_detail(None, "[ChatPlus] 读取事件 bot 失败，跳过平台查询: %s", exc)
            target_bot = None
    if target_bot is None:
        # 没有 bot 就不可能找到 call_action。返回 None，让调用方走“无法拉取内容”的占位。
        return None

    # AstrBot 开发文档的 QQ 协议端入口是 event.bot.api.call_action。
    # 这里只选择一个入口，不在调用失败时隐式重试，确保每次平台请求都由上层计入预算。
    try:
        api = getattr(target_bot, "api", None)
    except Exception as exc:
        log_detail(None, "[ChatPlus] bot.api 不可读，尝试兼容入口: %s", exc)
        api = None
    try:
        call_action = getattr(api, "call_action", None) if api is not None else None
    except Exception as exc:
        log_detail(None, "[ChatPlus] api.call_action 不可读，尝试兼容入口: %s", exc)
        call_action = None
    if callable(call_action):
        return call_action

    # 旧适配器及离线替身可能仅提供 bot.call_action；公开入口缺失、读取失败或不是
    # 可调用对象时继续兼容。这是同一平台对象的备用入口，不导入 AstrBot 内部实现。
    try:
        call_action = getattr(target_bot, "call_action", None)
    except Exception as exc:
        log_detail(None, "[ChatPlus] 兼容入口读取失败，跳过平台查询: %s", exc)
        call_action = None
    if callable(call_action):
        log_detail(None, "[ChatPlus] 使用兼容入口 bot.call_action")
        return call_action
    log_detail(None, "[ChatPlus] 无可用平台查询入口，保留本地可读字段")
    return None


async def call_action_safely(
    call_action: Any,
    action: str,
    *,
    timeout: float = API_TIMEOUT_SECONDS,
    **params: Any,
) -> Any:
    """安全调用平台公开 action。

    参数:
        call_action: 平台公开 API 调用入口。
        action: 要调用的 action 名称，例如 get_msg 或 get_group_member_info。
        timeout: 本次调用的最大等待秒数。
        **params: 传给平台 API 的参数。

    返回:
        平台 API 原始返回值；入口不可调用或调用报错时返回 None。

    本函数不处理缓存、参数变体或额度预留，也不判断 status/retcode 的业务成败。
    这些职责由具体获取函数承担；否则内部自动重试会使一次预算实际发出多个请求。
    """

    if not callable(call_action):
        # call_action 缺失时直接返回 None，避免调用方每次都写 callable 判断。
        # None 会被上层具体解析器解释为“平台资料不可用”，再按组件语义回退名称、身份或正文。
        return None
    # 动作仅展示已知名称，调用参数绝不进日志。按调用对象隔离平台连接故障。
    label = action if type(action) is str and action in _LOG_ACTIONS else "其他动作"
    capability = f"平台调用 {label}"
    owner = call_action.__self__ if type(call_action) is MethodType else call_action
    scope = str(id(owner))
    try:
        result = await asyncio.wait_for(call_action(action, **params), timeout=timeout)
    except asyncio.TimeoutError:
        # 超时是平台常见波动，按良性降级处理：只在详细日志模式留下观测痕迹。
        log_detail(
            None,
            "[ChatPlus] 平台 API 超时（%s 秒）: action=%s",
            timeout if type(timeout) in (int, float) else "未知",
            label,
        )
        return None
    except Exception as exc:
        log_degradation(None, capability, scope, "调用异常，交给组件选择备用路径: %s", exc)
        return None
    # 只确认调用不再抛异常，返回值能否使用仍由上层判定。
    log_recovery(None, capability, scope)
    log_detail(None, "[ChatPlus] 平台调用返回，action=%s，非空=%s", label, result is not None)
    return result


async def fetch_message_node_by_id(
    call_action: Any,
    message_id: str,
    parse_context: dict[str, Any] | None = None,
    *,
    self_id: Any = "",
) -> dict[str, Any] | None:
    """通过 get_msg 获取一条消息，并归一化成转发节点形态。

    参数:
        call_action: 平台公开 API 调用入口。
        message_id: 要获取的消息 ID。
        parse_context: 整条连续链共享上下文，用于消息缓存和统一 API 次数限制。
        self_id: 执行查询的机器人账号，用于平台路由和账号隔离的缓存键。

    返回:
        消息节点字典，包含 sender/time/message；获取失败时返回 None。

    先用 OneBot 文档规定的 message_id 参数，再尝试兼容键名和字符串/整数变体。
    成功与失败都会缓存；后续元数据补齐和正文兜底复用同一结果，不反复查询同一消息。
    """

    # message_id 是引用消息要拉取的原始消息 ID。空值没有 API 意义。
    message_id = _safe_normalize_id(message_id)
    resolved_self_id = _safe_normalize_id(self_id)
    if not message_id or not callable(call_action):
        # message_id 为空或 API 入口不可用时，不做任何平台调用。
        # 返回 None 后，reply_parser 会输出“无法获取引用内容”的占位。
        return None

    context = parse_context if isinstance(parse_context, dict) else {}
    # context 应与发送者、At、Poke 和转发查询共用；没有传 dict 时使用本次调用的临时上下文。
    cache = context.setdefault("message_cache", {})
    if not isinstance(cache, dict):
        # parse_context 可能由外部调用方复用；缓存字段形态异常时重建，避免解析链路崩溃。
        cache = {}
        context["message_cache"] = cache
    # 多账号连接必须把 self_id 纳入缓存键，避免另一机器人账号的成功/失败结果串线。
    cache_key = (resolved_self_id, message_id)
    if cache_key in cache:
        # 同一个引用 ID 在转发嵌套里可能多次出现，缓存可以减少平台 API 调用。
        # 缓存值可能是 None，表示之前已经尝试失败；直接返回可避免反复调用平台。
        return cache[cache_key]

    for params in message_id_param_variants(message_id):
        # 文档标准参数排在第一位，只有响应无法得到节点时才尝试兼容形态；参数序列
        # 已去重，负数消息 ID 也会优先按 OneBot 的有符号整数类型发送。
        if not reserve_api_call(context):
            # 每一种参数形态都会产生一次真实平台调用，因此必须逐次计数；达到限制后立即停止。
            break
        routed_params = dict(params)
        if resolved_self_id:
            routed_params["self_id"] = resolved_self_id
        result = await call_action_safely(call_action, "get_msg", **routed_params)
        try:
            node = extract_message_node_from_get_msg_response(result)
        except Exception as exc:
            # 单个异常响应代理只让当前参数变体失败，后续 id/message_id 形态仍继续尝试。
            log_detail(
                None,
                "[ChatPlus] 消息节点响应提取失败，继续尝试下一参数形态: %s",
                exc,
            )
            node = None
        if node is not None:
            # node 是统一后的 {"sender": ..., "time": ..., "message": ...} 结构。
            cache[cache_key] = node
            return node

    cache[cache_key] = None
    # 所有参数形态都失败后缓存 None。后续再遇到同一 message_id 可以直接失败返回。
    return None


async def fetch_login_info(
    call_action: Any,
    *,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """获取当前账号资料，与其他身份及正文查询共用缓存、超时和 API 总预算。

    参数:
        call_action: 上游已选择的平台公开 API 入口；本函数不另选入口或隐式重试。
        self_id: 执行查询的机器人账号，同时用于多账号路由、缓存隔离和响应校验。
        parse_context: 整条消息共用的缓存与 API 计数；缺失时仅在本次调用内计数。

    get_login_info 没有目标成员参数，返回的 user_id 就是被查询的登录账号。响应明确
    指向其他 user_id/self_id 或声明失败时都缓存 None，不能把错误账号昵称写成 AI
    自身身份。无账号 ID 的旧调用仍可查询，使用独立的空账号缓存键且不发送路由参数。
    """

    if not callable(call_action):
        return None
    resolved_self_id = _safe_normalize_id(self_id)
    context = parse_context if isinstance(parse_context, dict) else {}
    cache = context.setdefault("login_info_cache", {})
    if not isinstance(cache, dict):
        # 只重建本模块负责的缓存，不影响其他槽位已经累计的额度与查询结果。
        cache = {}
        context["login_info_cache"] = cache
    cache_key = (resolved_self_id,)
    if cache_key in cache:
        cached = cache[cache_key]
        return cached if isinstance(cached, dict) else None
    if not reserve_api_call(context):
        cache[cache_key] = None
        return None

    params = {"self_id": resolved_self_id} if resolved_self_id else {}
    result = await call_action_safely(call_action, "get_login_info", **params)
    payload = _extract_info_payload(result)
    if _payload_id_conflicts(payload, resolved_self_id, ("user_id", "self_id")):
        payload = None
    # 失败也写缓存，避免同一条消息的多个身份槽位重复请求同一账号资料。
    cache[cache_key] = payload
    return payload


async def fetch_group_member_info(
    call_action: Any,
    *,
    group_id: Any,
    user_id: Any,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
    no_cache: bool = False,
) -> dict[str, Any] | None:
    """安全获取群成员信息，并与发送者、Reply、At、Poke、转发共享缓存和调用上限。

    返回值会把平台响应顶层字段和 ``data`` 子字典合并，调用方可以统一读取
    ``card``、``nickname``、``role``。``self_id`` 是可选的平台账号路由参数；在同一
    OneBot 连接承载多个机器人账号时，它能避免成员查询被路由到错误账号。
    ``no_cache=True`` 会把同名参数传给 OneBot，并使用独立的本地缓存键，适合刚发生的
    成员加入事件读取最新成员资料。参数不足、调用失败或达到硬上限时返回 None。
    """

    resolved_group_id = _safe_normalize_id(group_id)
    resolved_user_id = _safe_normalize_id(user_id)
    resolved_self_id = _safe_normalize_id(self_id)
    if not resolved_group_id or not resolved_user_id or not callable(call_action):
        return None

    context = parse_context if isinstance(parse_context, dict) else {}
    # 当前发送者、引用发送者/内部 At、主消息 At 和 Poke 双方都使用这一个成员缓存。
    # 同一成员查询成功或失败后均可复用，既减少平台请求，也保证各解析入口回退一致。
    cache = context.setdefault("group_member_cache", {})
    if not isinstance(cache, dict):
        cache = {}
        context["group_member_cache"] = cache

    # self_id 可用时把它纳入本条消息的成员缓存键。通常 parse_context 只服务于一个事件，
    # 但公共解析入口允许调用方显式复用上下文；加入账号维度可以防止多账号场景把另一账号
    # 的失败/成功查询结果误复用到当前账号。没有 self_id 时保留旧二元键，兼容离线调用。
    base_cache_key = (
        (resolved_self_id, resolved_group_id, resolved_user_id)
        if resolved_self_id
        else (resolved_group_id, resolved_user_id)
    )
    # 强制刷新请求不能误复用本条消息稍早的普通成员查询结果；否则刚入群成员可能继续
    # 命中平台建立成员关系前产生的失败缓存。相同 no_cache 请求仍共享结果，避免成员与
    # 操作人是同一用户时重复调用平台。
    cache_key = (*base_cache_key, "no_cache") if no_cache else base_cache_key
    if cache_key in cache:
        cached = cache[cache_key]
        return cached if isinstance(cached, dict) else None

    if not reserve_api_call(context):
        cache[cache_key] = None
        return None

    params = {
        "group_id": int(resolved_group_id)
        if resolved_group_id.isdigit()
        else resolved_group_id,
        "user_id": int(resolved_user_id)
        if resolved_user_id.isdigit()
        else resolved_user_id,
    }
    if resolved_self_id:
        # AstrBot aiocqhttp 自身调用群成员接口时也会携带 self_id。这里保持字符串形态，
        # 让平台路由层自行决定是否需要转换；不应把机器人账号误当成目标 user_id。
        params["self_id"] = resolved_self_id
    if no_cache:
        # OneBot v11 的 get_group_member_info 支持 no_cache。普通解析路径不传此参数，
        # 保持现有适配器兼容；成员刚加入时才显式要求协议端刷新资料。
        params["no_cache"] = True
    result = await call_action_safely(
        call_action,
        "get_group_member_info",
        **params,
    )
    payload = _extract_group_member_payload(result)
    if (
        _payload_id_conflicts(payload, resolved_user_id, ("user_id",))
        or _payload_id_conflicts(payload, resolved_group_id, ("group_id",))
        or _payload_id_conflicts(payload, resolved_self_id, ("self_id",))
    ):
        # 返回资料如果明确声明了另一个用户、环境或机器人账号，说明平台路由/响应已经
        # 错位。宁可缓存失败并让上层回退，也不能把别人的名称或身份写入系统提示。
        payload = None
    cache[cache_key] = payload
    return payload


async def fetch_stranger_info(
    call_action: Any,
    *,
    user_id: Any,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
    no_cache: bool = False,
) -> dict[str, Any] | None:
    """安全获取用户基础资料，作为环境成员查询失败后的名称回退渠道。

    该接口不提供可信的环境内身份，只允许调用方读取 nickname/name 等基础名称字段。
    查询同样受本条消息的 API 总上限、5 秒超时、多账号路由和成功/失败缓存保护。
    """

    resolved_user_id = _safe_normalize_id(user_id)
    resolved_self_id = _safe_normalize_id(self_id)
    if not resolved_user_id or not callable(call_action):
        # 没有目标 ID 时无法向平台查询；保留 None 让具体解析器使用未知名称占位。
        return None

    context = parse_context if isinstance(parse_context, dict) else {}
    cache = context.setdefault("stranger_info_cache", {})
    if not isinstance(cache, dict):
        # 外部调用方可能复用并污染 parse_context；只重建本辅助函数自己的缓存槽位。
        cache = {}
        context["stranger_info_cache"] = cache

    base_cache_key = (
        (resolved_self_id, resolved_user_id)
        if resolved_self_id
        else (resolved_user_id,)
    )
    cache_key = (*base_cache_key, "no_cache") if no_cache else base_cache_key
    if cache_key in cache:
        cached = cache[cache_key]
        return cached if isinstance(cached, dict) else None

    if not reserve_api_call(context):
        # API 总额度耗尽时缓存失败，避免同一目标在后续回退分支反复尝试。
        cache[cache_key] = None
        return None

    params: dict[str, Any] = {
        "user_id": int(resolved_user_id)
        if resolved_user_id.isdigit()
        else resolved_user_id,
    }
    if resolved_self_id:
        # self_id 只负责选择执行查询的机器人连接，不是被查询用户 ID。
        params["self_id"] = resolved_self_id
    if no_cache:
        params["no_cache"] = True

    result = await call_action_safely(
        call_action,
        "get_stranger_info",
        **params,
    )
    payload = _extract_info_payload(result)
    if (
        _payload_id_conflicts(payload, resolved_user_id, ("user_id",))
        or _payload_id_conflicts(payload, resolved_self_id, ("self_id",))
    ):
        # 陌生人资料只能给当前目标补名称；响应明确指向其他用户/账号时失败关闭。
        payload = None
    cache[cache_key] = payload
    return payload


async def fetch_group_info(
    call_action: Any,
    *,
    group_id: Any,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
    no_cache: bool = False,
) -> dict[str, Any] | None:
    """安全获取指定聊天环境资料，用于补齐当前群或明确指定的历史群名称。

    参数:
        call_action: 已选定的平台公开 API 入口。
        group_id: 目标环境 ID，必须来自调用方已确认的环境，不能用用户 ID 代替。
        self_id: 执行查询的机器人账号；同时参与缓存隔离和响应账号核对。
        parse_context: 与正文、发送者、引用、转发共用的本条消息缓存和 API 计数。
        no_cache: 是否要求协议端刷新；刷新请求使用单独的本地缓存键。

    每个未缓存目标最多调用一次 ``get_group_info``，不会像 ``event.get_group`` 的部分
    适配实现那样连带拉取完整成员列表。命中缓存不消耗新额度；请求失败、响应明确
    指向其他群或额度耗尽时缓存 None，后续只保留上层已知环境 ID，并使用未知名称。
    """

    resolved_group_id = _safe_normalize_id(group_id)
    resolved_self_id = _safe_normalize_id(self_id)
    if not resolved_group_id or not callable(call_action):
        return None

    context = parse_context if isinstance(parse_context, dict) else {}
    cache = context.setdefault("group_info_cache", {})
    if not isinstance(cache, dict):
        cache = {}
        context["group_info_cache"] = cache

    # 名称只属于这个账号可见的目标群；不能让同名群、其他账号或刷新请求共用普通键。
    base_cache_key = (
        (resolved_self_id, resolved_group_id)
        if resolved_self_id
        else (resolved_group_id,)
    )
    cache_key = (*base_cache_key, "no_cache") if no_cache else base_cache_key
    if cache_key in cache:
        cached = cache[cache_key]
        return cached if isinstance(cached, dict) else None

    if not reserve_api_call(context):
        # 额度耗尽也记录为本轮失败，阻止后续其他资料补齐入口不断重试同一个目标群。
        cache[cache_key] = None
        return None

    params: dict[str, Any] = {
        "group_id": int(resolved_group_id)
        if resolved_group_id.isdigit()
        else resolved_group_id,
    }
    if resolved_self_id:
        params["self_id"] = resolved_self_id
    if no_cache:
        params["no_cache"] = True

    result = await call_action_safely(
        call_action,
        "get_group_info",
        **params,
    )
    payload = _extract_info_payload(result)
    if (
        _payload_id_conflicts(payload, resolved_group_id, ("group_id",))
        or _payload_id_conflicts(payload, resolved_self_id, ("self_id",))
    ):
        # 环境资料明确返回另一个 group_id/self_id 时不能拿来补当前提示的环境名称。
        payload = None
    cache[cache_key] = payload
    return payload


def _extract_group_member_payload(result: Any) -> dict[str, Any] | None:
    """把群成员接口的顶层或 data 包装响应整理成一个字典。"""

    return _extract_info_payload(result)


def _extract_info_payload(result: Any) -> dict[str, Any] | None:
    """把资料接口的顶层、JSON 字符串或 ``data`` 包装响应整理成独立字典。"""

    if isinstance(result, str):
        # 少数代理会把 action 响应再次 JSON 序列化。只接受能还原成 dict 的字符串；
        # 普通文本不能作为资料响应，避免把异常消息误当名称字段。
        parsed = safe_json_loads(result)
        return _extract_info_payload(parsed) if parsed is not None else None
    if not isinstance(result, dict):
        return None
    if _info_response_declares_failure(result):
        # 部分代理不会对 OneBot 动作失败响应抛异常，而是把 status/retcode 和一个
        # 带错误说明的 data 一并返回。即使 data 恰好包含 nickname/card/group_name，
        # 也不能把失败载荷写入可信系统元数据；统一返回 None 让上层逐字段回退。
        return None
    try:
        payload = dict(result)
        data = result.get("data")
    except Exception:
        return None
    if isinstance(data, str):
        parsed_data = safe_json_loads(data)
        data = parsed_data if isinstance(parsed_data, dict) else data
    if isinstance(data, dict):
        # data 子字典通常比顶层更接近真实 payload，但空字符串/None 不应反向覆盖
        # 顶层已有的有效资料。逐键合并也能把单个异常值隔离在自己的字段内。
        for key, value in data.items():
            if _is_missing_info_value(value) and not _is_missing_info_value(
                payload.get(key)
            ):
                continue
            payload[key] = value
    return payload


def _info_response_declares_failure(result: dict[str, Any]) -> bool:
    """识别资料接口显式声明的 OneBot 失败响应；无法解释的失败标记也失败关闭。"""

    try:
        status_value = result.get("status")
    except Exception:
        # 响应声称是 dict 却无法读取控制字段时，不能继续信任其中的资料文本。
        return True
    if status_value is not None:
        try:
            status = str(status_value).strip().lower()
        except Exception:
            return True
        if status in {"failed", "failure", "error"}:
            return True

    try:
        has_retcode = "retcode" in result
        retcode_value = result.get("retcode") if has_retcode else None
    except Exception:
        return True
    if not has_retcode or retcode_value is None:
        return False
    try:
        retcode_text = str(retcode_value).strip()
    except Exception:
        return True
    if not retcode_text:
        # 空 retcode 没有表达明确失败；为兼容只返回 data 的非标准代理，继续让后续
        # payload 和 ID 校验决定是否接受。
        return False
    try:
        return int(retcode_text) != 0
    except (TypeError, ValueError, OverflowError):
        # 显式提供却不可解释的 retcode 不能被当作成功响应。
        return True


def _safe_normalize_id(value: Any) -> str:
    """安全归一化平台 ID；异常字符串对象按缺失参数处理。"""

    try:
        return normalize_id(value)
    except Exception:
        return ""


def _payload_id_conflicts(
    payload: dict[str, Any] | None,
    expected_id: str,
    field_names: tuple[str, ...],
) -> bool:
    """仅当响应明确携带另一个有效 ID 时报告错配；缺失 ID 不阻断兼容响应。"""

    if not isinstance(payload, dict) or not expected_id:
        return False
    for field_name in field_names:
        try:
            actual_id = _safe_normalize_id(payload.get(field_name))
        except Exception:
            actual_id = ""
        if actual_id and actual_id != expected_id:
            return True
    return False


def _is_missing_info_value(value: Any) -> bool:
    """判断资料字段是否只是 None/空字符串；异常值视为缺失而不向外抛。"""

    if value is None:
        return True
    if isinstance(value, str):
        try:
            return not value.strip()
        except Exception:
            return True
    return False


def reserve_api_call(context: dict[str, Any]) -> bool:
    """在一次真实平台请求之前扣除共享额度，允许请求时返回 True。

    context 必须沿本条消息的发送者、群资料、Reply、At、Poke、成员加入和转发链路共享。
    计数达到 API_CALL_HARD_LIMIT 时返回 False，调用方应立即使用缓存、已有字段或占位；
    不能为备用分支新建计数器绕过上限。超时和失败也已经消耗请求额度，不返还计数。
    """

    try:
        api_count = int(context.get("api_call_count", 0) or 0)
    except (TypeError, ValueError):
        api_count = 0
    if api_count >= API_CALL_HARD_LIMIT:
        return False
    context["api_call_count"] = api_count + 1
    return True


def extract_message_node_from_get_msg_response(response: Any) -> dict[str, Any] | None:
    """把 get_msg 返回值归一化成统一消息节点字典。

    参数:
        response: 平台 get_msg 的返回值，可能包在 data 字段里。

    返回:
        包含 sender/time/message 的字典；响应无法识别或没有消息内容时返回 None。
    """

    if isinstance(response, str):
        # 部分平台把 API 响应包成 JSON 字符串返回，先尝试解析。
        parsed = safe_json_loads(response)
        if parsed is not None:
            return extract_message_node_from_get_msg_response(parsed)
        # 字符串不是 JSON 时无法作为 get_msg 响应理解，返回 None 让上层占位。
        return None

    if not isinstance(response, dict):
        # get_msg 正常响应应是 dict 或 JSON 字符串解析成 dict；其他类型无法识别。
        return None

    status = str(response.get("status", "") or "").strip().lower()
    if status and status not in {"ok", "success"}:
        # 平台明确声明失败时不能继续解析错误包里的 data，避免把错误描述当引用正文。
        return None
    if "retcode" in response:
        try:
            if int(response.get("retcode") or 0) != 0:
                return None
        except (TypeError, ValueError, OverflowError):
            return None

    data = response.get("data")
    target = data if isinstance(data, dict) else response
    # target 是真正承载消息字段的 dict。平台可能包一层 data，也可能直接返回字段。

    if str(target.get("type", "") or "").lower() == "node":
        # 已经是消息节点结构时直接返回，让调用方继续按节点解析。
        return target

    raw_message = target.get("message")
    # raw_message 是消息正文载荷，优先读 message。
    if raw_message is None:
        raw_message = target.get("content")
    if raw_message is None:
        raw_message = target.get("raw_message")
    if raw_message is None:
        # 三个常见正文载荷字段都没有，说明这个响应不能作为可解析消息节点。
        return None

    # get_msg 响应统一转成转发节点形态，这样 reply_parser 可以复用节点正文解析逻辑。
    node = {
        "sender": target.get("sender", {}),
        "time": target.get("time") or target.get("timestamp") or target.get("date") or 0,
        "message": raw_message,
    }
    for key in (
        "group_id", "group_name", "guild_id", "channel_id", "group", "message_id", "id",
    ):
        # 引用消息的扩展前缀可能需要展示被引用消息对应的聊天环境。
        # 如果平台 get_msg 已经返回这些字段，需要保留下来给 reply_parser 使用。
        if key in target:
            node[key] = target.get(key)
    return node


def message_id_param_variants(
    message_id: str,
    *,
    action: str = "get_msg",
    self_id: str = "",
) -> list[dict[str, Any]]:
    """优先 OneBot 文档参数，再兼容另一键名和字符串/整数形态。

    ``get_msg`` 规定 ``message_id: int32``，允许负数；``get_forward_msg`` 规定
    ``id: string``。兼容变体仍保留，由调用方在每次真实请求前分别预留共享 API 额度。

    返回值只是去重后的候选参数列表，不发起请求。self_id 非空时附加到每个候选，保证
    主调用与后续备用使用相同机器人账号；空 ID 返回空列表，不产生无意义的平台查询。
    """

    text_id = _safe_normalize_id(message_id)
    if not text_id:
        return []
    int_id = None
    # 消息 ID 可以带正负号；只把 ASCII 十进制串转成整数，避免把其他 Unicode 数字
    # 或不透明资源标识误当作 OneBot 数值。原字符串始终保留给兼容候选使用。
    digits = text_id[1:] if text_id.startswith(("-", "+")) else text_id
    if digits and digits.isascii() and digits.isdecimal():
        try:
            int_id = int(text_id)
        except ValueError:
            # 超长数字字符串也可能是平台资源 ID；无法转为整数时保留字符串兼容分支。
            pass

    variants: list[dict[str, Any]] = []
    preferred = (
        {"id": text_id}
        if action == "get_forward_msg"
        else {"message_id": int_id if int_id is not None else text_id}
    )
    candidates = [preferred, {"message_id": text_id}, {"id": text_id}]
    if int_id is not None:
        candidates.extend([{"message_id": int_id}, {"id": int_id}])
    for params in candidates:
        if self_id:
            params["self_id"] = self_id
        if params not in variants:
            # 标准候选通常也出现在兼容列表中，去重才能保证每一种实际参数只尝试一次。
            variants.append(params)
    return variants
