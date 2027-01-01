"""旧合并转发解析器（仅作为迁移兼容参考，不再由公共入口调用）。

合并转发是解析层最复杂的组件之一，因为平台可能给出：
1. 一个 Forward ID，需要调用 get_forward_msg 拉节点。
2. 一个 Nodes/Node 对象，节点内容已经内联。
3. 一个 dict/list/JSON 字符串，结构可能来自 OneBot、AstrBot 或平台 API。

本模块的策略是：
    先找内联节点 -> 没有再按 forward_id 拉 API -> 节点逐个归一化 -> 节点正文按 forward 作用域解析。

parse_context 贯穿引用和转发解析，用于缓存、API 调用硬限制和未来递归保护。
max_depth/depth 则防止转发里继续套转发导致无限展开。
"""

from __future__ import annotations

from typing import Any

from .component_normalizer import (
    At,
    AtAll,
    Face,
    File,
    Forward,
    Image,
    Node,
    Nodes,
    Plain,
    Poke,
    Record,
    Reply,
    Video,
    normalize_segment,
    normalize_segments,
)
from .placeholders import FORWARD_UNKNOWN, NESTED_FORWARD_UNKNOWN
from .platform_api import call_action_safely, reserve_api_call
from .forward_chain_parser import parse_forward_node_chain_text
from .parser_runtime import build_parser_runtime
from .identity_parser import parse_forward_sender_identity
from .sender_parser import (
    parse_sender_context_prefix,
    resolve_sender_info,
)
from .timestamp_parser import format_timestamp
from .value_reader import first_non_empty, normalize_id, safe_json_loads, safe_int


FORWARD_NESTING_HARD_LIMIT = 10


def create_forward_parse_context() -> dict[str, Any]:
    """创建一次转发/引用解析共享上下文。

    返回:
        包含 API 调用计数、转发缓存、消息缓存和递归保护集合的字典。
    """

    return {
        # 引用和转发共用 API 调用计数，避免一条消息里嵌套大量内容时打爆平台接口。
        "api_call_count": 0,
        # 预留递归保护集合：未来可用于检测同一个 forward_id 正在展开时再次遇到自身。
        "active_forward_ids": set(),
        # forward_id -> nodes 的缓存。
        "forward_cache": {},
        # message_id -> get_msg node-like 结果的缓存，reply_parser/platform_api 也会使用。
        "message_cache": {},
        # (group_id, user_id) -> 群成员信息；引用发送者和引用内部 @ 目标共享。
        "group_member_cache": {},
    }


async def parse_forward_segment(
    forward_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    forwarder_name: Any = "",
    forwarder_id: Any = "",
    timestamp: Any = 0,
    include_sender: bool = True,
    include_timestamp: bool = True,
    max_depth: int = 3,
    depth: int = 0,
    parse_context: dict[str, Any] | None = None,
) -> str:
    """解析单个 Forward、Nodes 或 Node 消息段。

    参数:
        forward_segment: 转发组件、nodes/node 字典，或 AstrBot Forward/Nodes/Node 对象。
        self_id/self_name: AI 当前账号信息，用于识别节点内 @AI 或引用 AI。
        call_action: 平台公开 API 调用入口；只有转发 ID 时会尝试 get_forward_msg/get_msg。
        forwarder_name/forwarder_id/timestamp: 当前转发消息本身的发送者和时间。
        include_sender/include_timestamp: 控制转发标题和节点前缀是否显示发送者/时间。
        max_depth/depth: 嵌套转发展开深度控制。
        parse_context: 共享缓存和 API 次数计数；不传会新建。

    返回:
        完整转发文本块；无法获取内容时返回转发占位文本。
    """

    effective_max_depth = _clamp_max_depth(max_depth)
    # effective_max_depth 是经过安全夹紧后的最大深度。
    # 用户传负数会变成 0，传超大数会被 FORWARD_NESTING_HARD_LIMIT 限住。
    if depth > effective_max_depth:
        # 当前 depth 已经超过允许展开深度时，不再解析节点内容，直接返回省略占位。
        # 这个负向判断是递归保护，防止转发套转发无限展开。
        return _depth_limited_placeholder(depth)

    context = _ensure_parse_context(parse_context)
    # context 是本次转发/引用共享的缓存和 API 计数容器。
    # 如果外部没传，_ensure_parse_context 会创建一份；如果传了但缺字段，会补字段。
    seg_type, data = normalize_segment(forward_segment)
    # seg_type 表示 forward_segment 的归一化类型，data 是后续读取 id/content/nodes 的字段来源。
    # 第一优先级：组件本身已经带 nodes/node/content/message 等内联节点。
    nodes = _extract_inline_nodes_from_forward_segment(data if seg_type != "node" else {"type": "node", "data": data})

    forward_id = _extract_forward_id(data)
    # forward_id 是平台转发消息 ID。只有内联 nodes 找不到时，才需要拿这个 ID 调 API。
    if nodes is None and forward_id and callable(call_action):
        # 第二优先级：只有 forward_id 时才调用平台 API。API 调用会走缓存和硬限制。
        nodes = await _get_forward_nodes_by_id(call_action, forward_id, context)

    if nodes is None:
        # 找不到节点时返回占位，而不是抛异常中断整条消息解析。
        return _missing_forward_placeholder(depth)

    return await parse_forward_nodes(
        nodes,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        forwarder_name=forwarder_name,
        forwarder_id=forwarder_id,
        timestamp=timestamp,
        include_sender=include_sender,
        include_timestamp=include_timestamp,
        max_depth=effective_max_depth,
        depth=depth,
        parse_context=context,
    )


async def parse_forward_nodes(
    nodes: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    forwarder_name: Any = "",
    forwarder_id: Any = "",
    timestamp: Any = 0,
    include_sender: bool = True,
    include_timestamp: bool = True,
    max_depth: int = 3,
    depth: int = 0,
    parse_context: dict[str, Any] | None = None,
) -> str:
    """解析一组合并转发节点。

    参数:
        nodes: 节点列表、Nodes 对象、Node 对象，或可被识别为节点列表的数据。
        其余参数与 parse_forward_segment 相同，用于标题、节点前缀和嵌套解析。

    返回:
        包含转发标题、节点正文和结束线的多行文本。
    """

    effective_max_depth = _clamp_max_depth(max_depth)
    if depth > effective_max_depth:
        return _depth_limited_placeholder(depth)

    context = _ensure_parse_context(parse_context)
    # nodes 可能是 Nodes 对象、Node 对象、普通 list 或“其实是普通消息段列表”的 list。
    # normalized_nodes 是真正准备逐个解析的节点列表。_coerce_inline_nodes_list 会把
    # AstrBot Nodes/Node、普通 list、误放进 content 的消息段链都整理成统一节点形态。
    normalized_nodes = _coerce_inline_nodes_list(nodes)
    if not normalized_nodes:
        # normalized_nodes 为空表示输入不是可识别节点集合，或者本来就是空转发。
        # 返回占位比返回空字符串更好，因为上游/模型能知道这里有转发但内容不可得。
        return _missing_forward_placeholder(depth)

    indent = "  " * depth
    # indent 用两个空格乘以 depth，视觉上表达嵌套转发层级。
    header = _build_forward_header(
        forwarder_name=forwarder_name,
        forwarder_id=forwarder_id,
        timestamp=timestamp,
        include_sender=include_sender,
        include_timestamp=include_timestamp,
        depth=depth,
    )
    sep_label = "嵌套转发" if depth > 0 else "转发"
    # sep_label 用于分隔线文字。depth>0 表示这是转发里的转发。
    body_lines = []
    # body_lines 收集每个节点解析后的文本。单个节点失败会跳过，不影响其他节点。
    for node in normalized_nodes:
        # 每个节点单独解析，单个节点失败不会阻断整个转发块。
        node_text = await _parse_forward_node(
            node,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            include_sender=include_sender,
            include_timestamp=include_timestamp,
            max_depth=effective_max_depth,
            depth=depth,
            parse_context=context,
        )
        if node_text:
            body_lines.append(node_text)

    if not body_lines:
        # 有节点集合但没有任何节点解析出正文时，保留一个明确空内容提示。
        body_lines.append(f"{indent}（转发内容为空或解析失败）")

    return (
        f"{indent}{header}\n"
        f"{indent}--- {sep_label}内容 ---\n"
        f"{chr(10).join(body_lines)}\n"
        f"{indent}--- {sep_label}结束 ---"
    )


async def _parse_forward_node(
    node: Any,
    *,
    self_id: Any,
    self_name: Any,
    call_action: Any,
    include_sender: bool,
    include_timestamp: bool,
    max_depth: int,
    depth: int,
    parse_context: dict[str, Any],
) -> str:
    """解析一个转发节点为单行或多行节点文本。

    参数:
        node: 单个节点对象或 node-like 字典。
        self_id/self_name: AI 当前账号信息。
        call_action/parse_context/max_depth/depth: 节点内部引用、嵌套转发解析所需上下文。
        include_sender/include_timestamp: 控制节点前缀中是否显示节点发送者和节点时间。

    返回:
        “节点时间 节点发送者: 节点正文”格式文本；无效节点返回空字符串。
    """

    # normalized_node 是单个节点的标准形态，至少要能提供正文 segments。
    # 如果原始 node 是坏数据，_normalize_forward_node 会返回 None。
    normalized_node = _normalize_forward_node(node)
    if not normalized_node:
        # 无法归一化的节点没有可靠 sender/time/content，返回空字符串让外层跳过它。
        # 外层 parse_forward_nodes 会在所有节点都为空时补“转发内容为空或解析失败”。
        return ""

    # 节点元数据和节点正文分开处理：前缀由本函数拼，正文交给 forward_chain_parser。
    sender_name = normalized_node.get("sender_name", "")
    # sender_name 是节点原发送者昵称，不是当前转发者昵称。
    sender_id = normalized_node.get("sender_id", "")
    # sender_id 是节点原发送者用户 ID。
    sender_role = normalized_node.get("sender_role", "")
    # sender_role 是节点发送者角色；很多平台拿不到，空值也允许。
    node_time = normalized_node.get("timestamp", 0)
    # node_time 是节点自己的发送时间，不是当前用户转发这条合并转发的时间。
    segments = normalized_node.get("segments", [])
    # segments 是节点正文消息链，后面会按 forward 作用域解析。

    runtime = build_parser_runtime(
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth + 1,
    )
    # 进入节点正文时 depth + 1，节点内部如果再遇到转发，会被视为下一层嵌套。
    body = await parse_forward_node_chain_text(segments, runtime)
    body = body.strip() or "（空消息）"
    # body.strip() 去掉渲染器可能产生的边界空白；如果节点没有正文，用“空消息”明确占位。

    indent = "  " * depth
    prefix = parse_sender_context_prefix(
        sender_name=sender_name,
        sender_id=sender_id,
        timestamp=node_time,
        self_id=self_id,
        self_name=self_name,
        group_role=sender_role,
        include_sender=include_sender,
        include_timestamp=include_timestamp,
    )
    # prefix 是节点级“时间 + 发送者:”前缀，和转发块 header 不是同一个东西。
    if prefix:
        return f"{indent}{prefix} {body}"
    return f"{indent}{body}"


def _normalize_forward_node(node: Any) -> dict[str, Any]:
    """把一个转发节点归一化成统一 node dict。

    参数:
        node: AstrBot Node、平台 node 字典，或外层包着 data 的 node 消息段。

    返回:
        包含 sender_name、sender_id、sender_role、timestamp、segments 的字典。
        无法识别时返回空字典。
    """

    coerced = _coerce_forward_node(node)
    if not isinstance(coerced, dict):
        # node 不是 dict，也不是 AstrBot Node 对象，就无法识别为转发节点。
        return {}

    candidate = dict(coerced)
    # candidate 是可修改的节点候选数据副本，避免直接改调用方传入的 dict。
    inner_data = candidate.get("data") if isinstance(candidate.get("data"), dict) else None
    # inner_data 是 {"type": "node", "data": {...}} 外壳里的真正节点数据。
    if str(candidate.get("type", "") or "").lower() == "node" and inner_data:
        # {"type": "node", "data": {...}} 是常见外壳。把 data 提出来后，
        # 再把外层可能存在的 sender/time/message/content 补进去。
        merged = dict(inner_data)
        for key in ("sender", "time", "timestamp", "message", "content"):
            if key in candidate and key not in merged:
                merged[key] = candidate[key]
        candidate = merged
    elif inner_data and not any(
        key in candidate for key in ("sender", "message", "content", "nickname", "user_id")
    ):
        # 有些响应只是在 data 里放完整节点，外层没有有效字段，直接使用 data。
        candidate = dict(inner_data)

    # 发送者、时间戳、正文分别用各自 helper 归一化，方便兼容不同平台字段名。
    sender_info = resolve_sender_info(data=candidate)
    timestamp = _extract_node_timestamp(candidate)
    raw_content = candidate.get("message")
    if raw_content is None:
        # message 是 OneBot 常见字段，content 是 AstrBot Nodes/部分 API 常见字段。
        raw_content = candidate.get("content")
    segments = _normalize_node_segments(raw_content)

    return {
        "sender_name": sender_info.name,
        "sender_id": sender_info.user_id,
        "sender_role": sender_info.group_role,
        "timestamp": timestamp,
        "segments": segments,
    }


def _coerce_forward_node(node: Any) -> dict[str, Any] | None:
    """把 AstrBot Node 对象或 dict 转为基础节点字典。

    参数:
        node: Node 对象或 dict。

    返回:
        dict 节点数据；不能识别时返回 None。
    """

    if isinstance(node, dict):
        # dict 已经是平台/API 的节点形态，直接交给后续归一化。
        return node
    if isinstance(node, Node):
        # AstrBot Node 对象转成和平台 dict 类似的基础结构，后续逻辑只处理 dict。
        return {
            "sender": {
                "nickname": getattr(node, "name", "") or "",
                "user_id": getattr(node, "uin", "") or "",
            },
            "time": getattr(node, "time", 0) or 0,
            "message": list(getattr(node, "content", []) or []),
        }
    return None


def _normalize_node_segments(raw_content: Any) -> list[Any]:
    """归一化转发节点正文消息链。

    参数:
        raw_content: 节点 message/content 字段。

    返回:
        消息段列表。若内容本身像嵌套转发节点集合，会包装成 nodes 段。
    """

    segments = normalize_segments(raw_content)
    if segments:
        # normalize_segments 能识别普通消息链时，直接作为节点正文返回。
        return segments
    # 如果正文不是普通消息段，而是另一组内联转发节点，包装成 nodes 段交给槽位解析器。
    nested_nodes = _extract_inline_nodes_from_forward_segment(raw_content)
    if nested_nodes is not None:
        return [{"type": "nodes", "data": {"content": nested_nodes}}]
    return []


async def _get_forward_nodes_by_id(
    call_action: Any,
    forward_id: str,
    parse_context: dict[str, Any],
) -> list[Any] | None:
    """按转发 ID 获取并缓存转发节点列表。

    参数:
        call_action: 平台公开 API 调用入口。
        forward_id: 转发消息 ID。
        parse_context: 共享上下文，保存缓存和 API 调用次数。

    返回:
        节点列表；超过 API 限制、调用失败或内容不存在时返回 None。
    """

    # forward_id 是平台合并转发的 ID。空字符串不能调用 API，也不能作为缓存 key。
    forward_id = str(forward_id or "").strip()
    if not forward_id:
        # 空 forward_id 没法调用平台 API，也不能作为缓存 key。
        return None

    cache = parse_context.setdefault("forward_cache", {})
    # cache 是 forward_id -> nodes 的缓存表，存成功结果，也存失败 None。
    if forward_id in cache:
        # 同一个 forward_id 在嵌套内容中重复出现时复用结果，减少 API 调用。
        # 缓存值为 None 表示之前已经失败，直接返回可以避免循环重试同一个坏 ID。
        return cache[forward_id]

    nodes = await _fetch_forward_nodes(call_action, forward_id, parse_context)
    # nodes 可能是 list，也可能是 None。None 也缓存，表示这个 ID 已经尝试过但失败。
    cache[forward_id] = nodes
    return nodes


async def _fetch_forward_nodes(
    call_action: Any,
    forward_id: str,
    parse_context: dict[str, Any],
) -> list[Any] | None:
    """通过平台公开 API 拉取转发节点。

    参数:
        call_action: 平台公开 API 调用入口。
        forward_id: 转发消息 ID。

    返回:
        优先返回 get_forward_msg 的节点列表；必要时尝试 get_msg 兜底。
    """

    for params in _message_id_param_variants(forward_id):
        # get_forward_msg 是合并转发最直接的 API，优先尝试。
        if not reserve_api_call(parse_context):
            return None
        result = await call_action_safely(call_action, "get_forward_msg", **params)
        # result 是平台原始响应，可能是 dict/list/JSON 字符串/None。
        nodes = _extract_nodes_from_response(result)
        if nodes is not None:
            # nodes 非 None 表示至少识别出一种节点集合形态；即使后续单节点为空，
            # 也交给 parse_forward_nodes 统一输出空内容提示。
            return nodes

    for params in _message_id_param_variants(forward_id):
        # 某些适配器没有 get_forward_msg，但 get_msg 可以拿到包含 message 的节点。
        if not reserve_api_call(parse_context):
            return None
        result = await call_action_safely(call_action, "get_msg", **params)
        if isinstance(result, dict):
            data = result.get("data") if isinstance(result.get("data"), dict) else result
            # data 是剥掉外层 {"data": {...}} 后的消息对象。
            message = data.get("message") if isinstance(data, dict) else None
            if isinstance(message, list):
                # get_msg 兜底只能构造一个单节点转发，因为它拿到的是一条消息，不是一组转发节点。
                return [
                    {
                        "sender": data.get("sender", {}),
                        "time": data.get("time", 0),
                        "message": message,
                    }
                ]
    # 两类 API 都没取到节点，返回 None。上层会缓存失败并输出转发占位。
    return None


def _extract_nodes_from_response(response: Any) -> list[Any] | None:
    """从平台 API 响应中提取转发节点列表。

    参数:
        response: get_forward_msg/get_msg 返回值，可能是 dict、list 或 JSON 字符串。

    返回:
        归一化前的节点列表；无法识别时返回 None。
    """

    if isinstance(response, list) and response:
        # 有的平台直接返回节点列表。
        return _coerce_inline_nodes_list(response)
    if isinstance(response, str):
        # 响应可能是 JSON 字符串。
        parsed = safe_json_loads(response)
        if parsed is not None:
            return _extract_nodes_from_response(parsed)
        # 字符串不是 JSON 时无法提取节点，返回 None 让上层继续尝试其它 API 参数。
        return None
    if not isinstance(response, dict):
        # 不是 list/str/dict 的响应无法提取节点。
        return None

    data = response.get("data")
    # data 是许多平台 API 的外层载荷字段。它可能直接是节点列表，也可能是 dict。
    if isinstance(data, list) and data:
        return _coerce_inline_nodes_list(data)

    for target in (data, response):
        # 先看 data，再看 response 本身。这样兼容有 data 包装和无 data 包装两类响应。
        if not isinstance(target, dict):
            continue
        target_type = str(target.get("type", "") or "").lower()
        if target_type == "node":
            return [target]
        if target_type == "nodes":
            # nodes 外壳通常把真正节点放在 data/content/nodes 里。
            nested = _extract_inline_nodes_from_forward_segment(target.get("data", target))
            if nested is not None:
                return nested
        for key in ("messages", "message", "nodes", "nodeList", "content"):
            nested = target.get(key)
            # nested 是当前字段里可能藏着的节点列表/消息链/JSON 字符串。
            if isinstance(nested, list) and nested:
                # parent_data 传给 _coerce_inline_nodes_list，便于普通消息段列表包装成节点时补元数据。
                return _coerce_inline_nodes_list(nested, target)
            if isinstance(nested, str):
                parsed = safe_json_loads(nested)
                if parsed is not None:
                    extracted = _extract_inline_nodes_from_forward_segment(parsed)
                    if extracted is not None:
                        return extracted
                # 字段是普通字符串但不是可解析 JSON 时，不能当节点列表处理，继续看其它字段。
    return None


def _extract_inline_nodes_from_forward_segment(seg_data: Any) -> list[Any] | None:
    """从内联转发组件数据中提取节点列表。

    参数:
        seg_data: Forward/Nodes/Node 数据、节点列表、JSON 字符串或平台字典。

    返回:
        节点列表；没有内联节点时返回 None。
    """

    if isinstance(seg_data, list):
        # list 既可能是节点列表，也可能是一条普通消息段链，交给 _coerce_inline_nodes_list 判断。
        return _coerce_inline_nodes_list(seg_data)
    if isinstance(seg_data, Nodes):
        # AstrBot Nodes 对象直接展开成节点列表。
        return list(getattr(seg_data, "nodes", []) or [])
    if isinstance(seg_data, Node):
        return [seg_data]
    if isinstance(seg_data, str):
        # 字符串可能是 JSON 序列化的节点数据；解析失败时表示没有内联节点。
        parsed = safe_json_loads(seg_data)
        if parsed is not None:
            return _extract_inline_nodes_from_forward_segment(parsed)
        return None
    if not isinstance(seg_data, dict):
        # 不是 list/Nodes/Node/str/dict 的值，没有可提取的转发节点。
        return None

    if _looks_like_single_node_data(seg_data):
        # 这是一个没有 type=node 外壳的节点数据体，补上标准外壳。
        return [{"type": "node", "data": seg_data}]

    if str(seg_data.get("type", "") or "").lower() == "node":
        return [seg_data]

    for key in ("content", "messages", "nodes", "nodeList", "message"):
        nested = seg_data.get(key)
        if isinstance(nested, list):
            return _coerce_inline_nodes_list(nested, seg_data)
        if isinstance(nested, str):
            parsed = safe_json_loads(nested)
            if parsed is not None:
                extracted = _extract_inline_nodes_from_forward_segment(parsed)
                if extracted is not None:
                    return extracted
        if isinstance(nested, dict):
            extracted = _extract_inline_nodes_from_forward_segment(nested)
            if extracted is not None:
                return extracted

    nested_data = seg_data.get("data")
    if nested_data is not None:
        # 很多平台都喜欢再套一层 data，递归剥开。
        return _extract_inline_nodes_from_forward_segment(nested_data)
    return None


def _coerce_inline_nodes_list(
    items: Any,
    parent_data: dict[str, Any] | None = None,
) -> list[Any] | None:
    """把任意节点集合输入整理成节点列表。

    参数:
        items: Nodes 对象、Node 对象或 list。
        parent_data: 父级数据；当 list 实际是普通消息段链时用于补节点元数据。

    返回:
        节点列表；空列表或无法识别时返回 None。
    """

    if isinstance(items, Nodes):
        # AstrBot Nodes 是节点集合对象，nodes 属性就是实际节点列表。
        return list(getattr(items, "nodes", []) or [])
    if isinstance(items, Node):
        # 单个 AstrBot Node 也允许作为一条只有一个节点的转发解析。
        return [items]
    if not isinstance(items, list) or not items:
        # 空列表没有节点内容；非列表也不是节点集合。
        return None
    if _looks_like_message_segment_list(items):
        # 这是“普通消息段列表被放进转发字段”的情况，包装成一个节点，避免误当节点数组。
        # parent_data 会给这个临时节点补 sender/time，防止包装过程中丢掉节点元数据。
        return [_build_inline_node_from_segments(items, parent_data)]
    # 走到这里说明 items 已经更像节点列表，原样返回给后续 _normalize_forward_node 逐个处理。
    return items


def _looks_like_message_segment_list(items: Any) -> bool:
    """判断一个列表是否更像普通消息段链而不是节点列表。

    参数:
        items: 任意列表。

    返回:
        列表里存在消息段且存在非节点项时返回 True。
    """

    if not isinstance(items, list) or not items:
        # 不是列表或空列表，不可能是“消息段列表”。
        return False
    # has_message_segment 表示列表里至少有一个元素看起来像 text/image/at/reply 等消息段。
    has_message_segment = any(_looks_like_message_segment_item(item) for item in items)
    # has_non_node_item 表示列表里至少有一个元素不像转发节点。
    # 两个条件同时成立，才判断它更像“一条普通消息链”。
    has_non_node_item = any(not _looks_like_forward_node_item(item) for item in items)
    # 同时存在消息段特征和非节点项，说明它更像一条消息链，而不是节点列表。
    return has_message_segment and has_non_node_item


def _looks_like_message_segment_item(item: Any) -> bool:
    """判断单项是否像普通消息段。

    参数:
        item: 列表中的单个对象。

    返回:
        文本、媒体、@、引用、转发、戳一戳等消息段返回 True。
    """

    if isinstance(item, (Plain, AtAll, At, Face, Image, Video, Record, File, Reply, Forward, Nodes, Poke)):
        return True
    if isinstance(item, Node):
        return False
    if not isinstance(item, dict):
        # 普通消息段对象已在上面的 isinstance 里判断；其他对象不按消息段处理。
        return False
    item_type = str(item.get("type", "") or "").lower()
    # 列出所有当前槽位解析器认识的消息段类型。
    return item_type in {
        "text",
        "plain",
        "image",
        "video",
        "record",
        "audio",
        "voice",
        "file",
        "face",
        "at",
        "reply",
        "poke",
        "forward",
        "forward_msg",
        "nodes",
        "json",
        "share",
        "music",
        "contact",
        "location",
    }


def _looks_like_forward_node_item(item: Any) -> bool:
    """判断单项是否像转发节点。

    参数:
        item: 列表中的单个对象。

    返回:
        AstrBot Node、type=node 字典或含节点身份和正文的数据返回 True。
    """

    if isinstance(item, Node):
        return True
    if not isinstance(item, dict):
        # 非 dict 且不是 AstrBot Node，就不能按节点字段判断。
        return False
    item_type = str(item.get("type", "") or "").lower()
    if item_type == "node":
        return True
    data = item.get("data")
    if isinstance(data, dict) and _looks_like_single_node_data(data):
        return True
    # 没有 type=node 外壳时，按字段组合判断是否像节点。
    return _looks_like_single_node_data(item)


def _build_inline_node_from_segments(
    segments: list[Any],
    parent_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把普通消息段链包装成一个内联转发节点。

    参数:
        segments: 被误放在转发 content/message 中的普通消息段链。
        parent_data: 父级节点或转发数据，用来补 sender/time 等元数据。

    返回:
        {"type": "node", "data": ...} 形式的节点字典。
    """

    node_data: dict[str, Any] = {"content": segments}
    # node_data 的 content 保存原普通消息段链，让后续节点正文解析还能按原位置展开组件。
    if isinstance(parent_data, dict):
        # 父级数据里可能带发送者和时间，把它补进临时节点，避免包装后丢元数据。
        for key in (
            "sender",
            "time",
            "timestamp",
            "date",
            "nickname",
            "name",
            "user_name",
            "user_id",
            "uin",
            "qq",
        ):
            if key in parent_data and key not in node_data:
                node_data[key] = parent_data[key]
    return {"type": "node", "data": node_data}


def _looks_like_single_node_data(data: Any) -> bool:
    """判断一个字典是否像单个转发节点的数据体。

    参数:
        data: 任意字典。

    返回:
        同时包含正文载荷和节点身份/时间字段时返回 True。
    """

    if not isinstance(data, dict):
        # 只有 dict 才能通过字段组合判断是否像节点数据体。
        return False
    has_message_payload = any(key in data for key in ("content", "message"))
    # has_message_payload 表示这个 dict 里有正文载荷。
    has_node_identity = any(
        key in data
        for key in (
            "sender",
            "user_id",
            "uin",
            "qq",
            "nickname",
            "name",
            "user_name",
            "time",
            "timestamp",
            "date",
        )
    )
    # has_node_identity 表示这个 dict 里有发送者或时间等节点元数据。
    # 单有 content 可能只是普通消息段；单有 sender/time 没正文也不是节点。
    return has_message_payload and has_node_identity


def _extract_forward_id(data: dict[str, Any]) -> str:
    """从转发组件数据中读取转发消息 ID。

    参数:
        data: Forward 组件归一化后的数据字典。

    返回:
        id/message_id 字段的标准化字符串；缺失时返回空字符串。
    """

    # id/message_id 是常见转发 ID 字段名。normalize_id 会把 None/"null" 等清成空字符串。
    return normalize_id(first_non_empty(data, ("id", "message_id")))


def _extract_node_timestamp(data: dict[str, Any]) -> int:
    """从转发节点数据中读取节点自己的发送时间戳。

    参数:
        data: 单个节点的数据字典。

    返回:
        time/timestamp/date 中第一个可转整数的值；失败时返回 0。
    """

    # time/timestamp/date 是节点时间常见字段。转换失败时返回 0，表示时间不可得。
    return safe_int(first_non_empty(data, ("time", "timestamp", "date")))


def _build_forward_header(
    *,
    forwarder_name: Any,
    forwarder_id: Any,
    timestamp: Any,
    include_sender: bool,
    include_timestamp: bool,
    depth: int,
) -> str:
    """构建转发消息块标题。

    参数:
        forwarder_name/forwarder_id: 当前转发动作的发起者。
        timestamp: 当前转发消息本身的时间，不是节点时间。
        include_sender/include_timestamp: 控制标题中是否显示发起者和时间。
        depth: 嵌套层级，决定标题写“转发消息”还是“嵌套转发消息”。

    返回:
        转发块第一行标题文本。
    """

    label = "[嵌套转发消息]" if depth > 0 else "[转发消息]"
    # label 是标题里的块类型。depth>0 说明它不是用户当前直接发的转发，而是转发内部的嵌套转发。
    parts: list[str] = []

    if include_timestamp:
        time_text = format_timestamp(timestamp)
        if time_text:
            parts.append(f"[{time_text}]")
    parts.append(label)

    resolved_forwarder_id = normalize_id(forwarder_id)
    # resolved_forwarder_id 是当前“转发动作发起者”的 ID，不是节点原发送者 ID。
    if include_sender and (forwarder_name or resolved_forwarder_id):
        # 转发标题里的“由谁转发”描述的是当前转发动作，不是每个节点的原发送者。
        sender_text = parse_forward_sender_identity(
            sender_name=forwarder_name,
            sender_id=resolved_forwarder_id,
        )
        parts.append(f"由 {sender_text} 转发的消息：")
    else:
        parts.append("：")
    return " ".join(parts)


def _message_id_param_variants(message_id: str) -> list[dict[str, Any]]:
    """生成平台消息 ID 参数的多种兼容写法。

    参数:
        message_id: 平台消息 ID。

    返回:
        [{"message_id": ...}, {"id": ...}]，纯数字 ID 会额外提供 int 版本。
    """

    params = [{"message_id": message_id}, {"id": message_id}]
    # params 先放字符串版本，适配接受字符串 ID 的平台。
    if message_id.isdigit():
        # 兼容要求 int ID 的适配器。
        int_id = int(message_id)
        params.extend([{"message_id": int_id}, {"id": int_id}])
    return params


def _ensure_parse_context(parse_context: dict[str, Any] | None) -> dict[str, Any]:
    """确保转发解析上下文包含全部必要字段。

    参数:
        parse_context: 调用方传入的共享上下文，或 None。

    返回:
        可直接使用的上下文字典；缺失字段会被补齐。
    """

    context = parse_context if isinstance(parse_context, dict) else create_forward_parse_context()
    # context 会直接复用调用方传入的 dict，确保引用/转发共享同一份缓存和计数。
    # 调用方传来的 parse_context 可能来自旧路径或测试，缺字段时补齐。
    context.setdefault("api_call_count", 0)
    context.setdefault("active_forward_ids", set())
    context.setdefault("forward_cache", {})
    context.setdefault("message_cache", {})
    context.setdefault("group_member_cache", {})
    return context


def _clamp_max_depth(max_depth: int) -> int:
    """把配置的嵌套深度限制在安全范围内。

    参数:
        max_depth: 调用方传入的最大展开深度。

    返回:
        0 到 FORWARD_NESTING_HARD_LIMIT 之间的整数。
    """

    requested_depth = safe_int(max_depth, 3)
    # requested_depth 是调用方传入值转 int 后的结果；转换失败时用默认 3。
    non_negative_depth = max(requested_depth, 0)
    # non_negative_depth 防止负数深度。负数没有展开意义，按 0 处理表示不展开更深层。
    return min(non_negative_depth, FORWARD_NESTING_HARD_LIMIT)


def _depth_limited_placeholder(depth: int) -> str:
    """生成嵌套深度超限时的占位文本。

    参数:
        depth: 当前嵌套层级，用于缩进。

    返回:
        表示已省略详细内容的转发占位文本。
    """

    indent = "  " * depth
    # indent 保持和正常转发块相同的缩进层级，即使内容被省略也能看出它在哪一层。
    return f"{indent}[嵌套转发消息]（嵌套层级过深，已省略详细内容）"


def _missing_forward_placeholder(depth: int) -> str:
    """生成无法获取转发内容时的占位文本。

    参数:
        depth: 当前嵌套层级，用于区分普通转发和嵌套转发。

    返回:
        普通转发或嵌套转发的缺失内容占位文本。
    """

    indent = "  " * depth
    if depth > 0:
        # depth>0 说明缺失的是嵌套转发内容。
        return f"{indent}{NESTED_FORWARD_UNKNOWN}"
    # depth==0 说明缺失的是用户当前直接发送的转发内容。
    return f"{indent}{FORWARD_UNKNOWN}"
