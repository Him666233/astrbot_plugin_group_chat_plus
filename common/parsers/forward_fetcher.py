"""按转发 ID 拉取节点，并处理多账号路由、缓存、预算和失败响应。

这里只负责可选的平台取数，不负责递归展开或决定最终占位文本。主路线使用 OneBot
公开 get_forward_msg；它不能提供节点时，再用公开 get_msg 获取单条消息作为备用。
两层路线共用缓存和 API 总预算，均失败后返回 None，由转发解析层明确表达内容不可得。
"""

from __future__ import annotations

from typing import Any

from .forward_source_reader import coerce_nodes_list, extract_inline_nodes
from .platform_api import (
    call_action_safely,
    message_id_param_variants,
    reserve_api_call,
)
from .value_reader import normalize_id, safe_json_loads
from ..utils.logging import log_detail


async def fetch_forward_nodes(
    call_action: Any,
    forward_id: Any,
    *,
    self_id: Any = "",
    parse_context: dict[str, Any],
) -> list[Any] | None:
    """优先 ``get_forward_msg``，失败后用 ``get_msg`` 构造单节点转发。

    参数:
        call_action: 由平台 API 辅助层选定的公开调用入口，不在本层重新选择入口。
        forward_id: 转发资源 ID；标准 get_forward_msg 请求优先保留字符串形态。
        self_id: 执行查询的机器人账号，同时参与响应缓存的账号隔离。
        parse_context: 整条消息共享上下文，保存 forward_cache 和 API 调用计数。

    返回:
        可识别的节点列表；ID 不可读、调用不受支持、响应不可用或预算耗尽时返回 None。
        列表只做浅复制，使调用方修改外层顺序不会改动缓存；节点本身由下游只读解析。
    """

    try:
        resolved_id = normalize_id(forward_id)
        resolved_self_id = normalize_id(self_id)
    except Exception:
        return None
    if not resolved_id or not callable(call_action):
        return None

    cache = parse_context.setdefault("forward_cache", {})
    if not isinstance(cache, dict):
        cache = {}
        parse_context["forward_cache"] = cache
    cache_key = (resolved_self_id, resolved_id)
    if cache_key in cache:
        # 成功列表和失败 None 都缓存；同一转发在多层引用中再次出现时直接复用结果，
        # 不因进入“备用解析”又发出同样的网络请求。
        cached = cache[cache_key]
        return list(cached) if isinstance(cached, list) else None

    nodes = await _fetch_action_variants(
        call_action,
        "get_forward_msg",
        resolved_id,
        self_id=resolved_self_id,
        parse_context=parse_context,
        extractor=extract_nodes_from_response,
    )
    if nodes is None:
        # 只有无法提取节点时才切换到第二个公开 action。空列表是已识别的返回结果，
        # 不在这里自行认定失败并重发；其展示方式由上层解析器决定。
        nodes = await _fetch_action_variants(
            call_action,
            "get_msg",
            resolved_id,
            self_id=resolved_self_id,
            parse_context=parse_context,
            extractor=extract_single_message_node,
        )
    cache[cache_key] = list(nodes) if isinstance(nodes, list) else None
    return list(nodes) if isinstance(nodes, list) else None


async def _fetch_action_variants(
    call_action: Any,
    action: str,
    message_id: str,
    *,
    self_id: str,
    parse_context: dict[str, Any],
    extractor: Any,
) -> list[Any] | None:
    """按标准参数、兼容参数顺序调用同一 action，返回首个可识别的节点结果。

    message_id_param_variants 按 action 选择文档规定的首选键名和类型，并去重剩余候选。
    每次真实请求都单独占用共享的 30 次预算；入口异常、超时、明确失败响应、提取异常
    或无可用节点都只使当前候选失败。候选耗尽或预算耗尽时返回 None，不暗中追加请求。
    """

    for params in message_id_param_variants(message_id, action=action, self_id=self_id):
        if not reserve_api_call(parse_context):
            return None
        response = await call_action_safely(call_action, action, **params)
        try:
            # 失败响应中的 data 可能仍含文字或类似节点的字段，必须先检查控制字段，
            # 再交给结构提取器，避免把平台报错说明当作历史消息内容。
            if response_explicitly_failed(response):
                continue
            nodes = extractor(response)
        except Exception as exc:
            # 响应提取失败会让当前参数形态继续尝试下一形态；不同平台响应形态差异可能
            # 高频触发，因此观测走详细日志，最终“内容缺失”仍由稳定占位表达。
            log_detail(
                None,
                "[ChatPlus] 转发响应提取失败: %s",
                exc,
            )
            nodes = None
        if nodes is not None:
            return nodes
    return None


def extract_nodes_from_response(response: Any) -> list[Any] | None:
    """从不同包装形态中提取节点列表，不发起 API 查询。

    依次兼容 JSON 字符串、直接列表、data 包装及 messages/message/nodes/nodeList/content
    字段；字段内容仍须满足公共节点读取器的结构要求。找不到可识别节点时返回 None。
    平台 status/retcode 的失败检查由调用它的 _fetch_action_variants 先行完成。
    """

    parsed = _parse_json(response)
    if parsed is not response:
        return extract_nodes_from_response(parsed)
    if isinstance(response, list):
        return coerce_nodes_list(response)
    response = _plain_dict(response)
    if response is None:
        return None
    for target in (_safe_get(response, "data"), response):
        if isinstance(target, list):
            return coerce_nodes_list(target)
        target = _plain_dict(target)
        if target is None:
            continue
        direct = extract_inline_nodes(target)
        if direct is not None:
            return direct
        for key in ("messages", "message", "nodes", "nodeList", "content"):
            nested = _safe_get(target, key)
            direct = extract_inline_nodes(nested)
            if direct is not None:
                return direct
    return None


def extract_single_message_node(response: Any) -> list[Any] | None:
    """把 get_msg 响应包装成单节点列表，缺少正文或结构不可读时返回 None。

    依次读取 message、content、raw_message，保留已有发送者、原时间和环境字段；
    不用当前事件的元数据替代历史消息字段。显式失败响应由上层调用器提前拦截，
    本函数只负责结构转换，不能单独用它判断一个平台请求是否成功。
    """

    parsed = _parse_json(response)
    if parsed is not response:
        return extract_single_message_node(parsed)
    response = _plain_dict(response)
    if response is None:
        return None
    raw_data = _safe_get(response, "data")
    target = _plain_dict(raw_data) if isinstance(raw_data, dict) else response
    if target is None:
        return None
    raw_message = _safe_get(target, "message")
    if raw_message is None:
        raw_message = _safe_get(target, "content")
    if raw_message is None:
        raw_message = _safe_get(target, "raw_message")
    if raw_message is None:
        return None
    node = {
        "sender": _safe_get(target, "sender", {}),
        "time": _safe_get(target, "time") or _safe_get(target, "timestamp") or _safe_get(target, "date") or 0,
        "message": raw_message,
    }
    for key in (
        "group_id", "group_name", "guild_id", "channel_id", "message_id", "id", "role",
    ):
        if key in target:
            node[key] = _safe_get(target, key)
    return [node]


def response_explicitly_failed(response: Any) -> bool:
    """识别 status/retcode 的明确失败，防止解析错误包中的 data。

    缺少这些字段或响应根本不是字典时返回 False，仅表示没有发现明确失败声明，
    不表示内容有效；调用方还要继续经过节点结构提取。显式非成功 status、非零或
    无法解释的 retcode 返回 True，本次参数候选应放弃。
    """

    parsed = _parse_json(response)
    if parsed is not response:
        return response_explicitly_failed(parsed)
    response = _plain_dict(response)
    if response is None:
        return False
    status = str(_safe_get(response, "status", "") or "").strip().lower()
    if status and status not in {"ok", "success"}:
        return True
    if "retcode" in response:
        try:
            return int(_safe_get(response, "retcode") or 0) != 0
        except (TypeError, ValueError, OverflowError):
            return True
    return False


def _parse_json(value: Any) -> Any:
    """解析 JSON 字符串；普通字符串保持原值。"""

    if not isinstance(value, str):
        return value
    parsed = safe_json_loads(value.strip())
    return parsed if parsed is not None else value


def _plain_dict(value: Any) -> dict[str, Any] | None:
    """把 dict 子类复制为普通 dict；枚举/代理异常时失败关闭。"""

    if not isinstance(value, dict):
        return None
    try:
        return {key: item for key, item in dict.items(value)}
    except Exception:
        return None


def _safe_get(value: dict[str, Any], key: str, default: Any = None) -> Any:
    """直接调用内建 dict.get，绕开子类覆盖。"""

    try:
        return dict.get(value, key, default)
    except Exception:
        return default
