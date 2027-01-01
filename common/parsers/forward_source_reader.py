"""从 Forward/Nodes/Node/dict/list/JSON 输入中读取内联节点和转发 ID。"""

from __future__ import annotations

from itertools import islice
from typing import Any

from .component_normalizer import Node, Nodes, normalize_segment
from .value_reader import normalize_id, safe_json_loads


_MESSAGE_SEGMENT_TYPES = frozenset(
    {
        "text", "plain", "image", "video", "record", "audio", "voice", "file",
        "face", "at", "reply", "poke", "forward", "forward_msg", "nodes", "json",
        "share", "music", "contact", "location", "notice", "group_increase",
    }
)


def read_forward_source(value: Any) -> tuple[list[Any] | None, str]:
    """读取一个完整转发输入，返回 ``(内联节点, forward_id)``。

    JSON 字符串会先解析结构；普通字符串只可能作为 ID 使用，不会被误包装为正文节点。
    """

    parsed = _parse_json_container(value)
    if parsed is not value:
        return read_forward_source(parsed)

    try:
        seg_type, data = normalize_segment(value)
    except Exception:
        seg_type, data = "", {}

    source = data if seg_type else value
    if seg_type == "node":
        nodes = [value]
    else:
        nodes = extract_inline_nodes(source)
    # Node.message_id / Node.id 描述的是“这一条历史节点消息”，不是承载它的合并转发
    # 资源 ID。若把两者混用，节点正文里的 Forward 恰好使用同值时会被 active_forward_ids
    # 错判成自循环，甚至在调用 get_forward_msg 前就停止。显式 Node/Nodes 以及能确认是
    # 单节点的无 type 字典因此不提取 forward_id；真正 Forward/forward_msg 或转发容器仍
    # 继续兼容 id/forward_id/message_id/res_id 四种平台字段。
    is_single_node_source = seg_type == "node" or (
        not seg_type and looks_like_node_data(source)
    )
    if is_single_node_source or seg_type == "nodes":
        forward_id = ""
    else:
        forward_id = extract_forward_id(data if isinstance(data, dict) else value)
    if not forward_id and isinstance(value, str):
        # 非 JSON 字符串兼容旧公共入口把转发 ID 直接传入的用法。
        forward_id = normalize_id(value)
    return nodes, forward_id


def read_forward_source_sample(
    value: Any,
    *,
    max_nodes: int = 8,
) -> tuple[list[Any] | None, str]:
    """为候选选择有界读取内联节点样本和转发 ID。

    本函数只服务于 raw/source/current 三个同序号候选的信息量比较，不替代正式解析使用的
    ``read_forward_source``。节点容器最多读取 ``max_nodes`` 项；因此候选评分不会在真正
    的节点数限制生效前先复制或遍历一个超大列表。
    """

    # 候选评分当前固定查看 8 项；这里仍防御手工调用传入负数或异常值。
    try:
        node_limit = max(1, min(int(max_nodes), 32))
    except (TypeError, ValueError, OverflowError):
        node_limit = 8

    parsed = _parse_json_container(value)
    if parsed is not value:
        return read_forward_source_sample(parsed, max_nodes=node_limit)

    # AstrBot Nodes 的普通归一化会先 ``list(nodes)``，这正是评分阶段需要避免的全量复制。
    # 因此两个标准节点对象在调用 normalize_segment 前单独走有界读取。
    if isinstance(value, Node):
        return [value], ""
    if isinstance(value, Nodes):
        try:
            raw_nodes = getattr(value, "nodes", []) or []
        except Exception:
            return None, ""
        return _sample_nodes_list(raw_nodes, max_nodes=node_limit), ""

    try:
        seg_type, data = normalize_segment(value)
    except Exception:
        seg_type, data = "", {}

    source = data if seg_type else value
    if seg_type == "node":
        nodes = [value]
    else:
        nodes = _extract_inline_nodes_sample(source, max_nodes=node_limit)

    is_single_node_source = seg_type == "node" or (
        not seg_type and looks_like_node_data(source)
    )
    if is_single_node_source or seg_type == "nodes":
        forward_id = ""
    else:
        forward_id = extract_forward_id(data if isinstance(data, dict) else value)
    if not forward_id and isinstance(value, str):
        forward_id = normalize_id(value)
    return nodes, forward_id


def _extract_inline_nodes_sample(
    value: Any,
    *,
    max_nodes: int,
    _seen: set[int] | None = None,
) -> list[Any] | None:
    """递归寻找首个内联节点容器，但每个列表只采样固定数量。"""

    parsed = _parse_json_container(value)
    if parsed is not value:
        return _extract_inline_nodes_sample(
            parsed,
            max_nodes=max_nodes,
            _seen=_seen,
        )

    seen = _seen if isinstance(_seen, set) else set()
    trackable = isinstance(value, (dict, list, Nodes, Node))
    object_id = id(value) if trackable else 0
    if object_id and object_id in seen:
        return None
    if object_id:
        seen.add(object_id)
    try:
        if isinstance(value, Node):
            return [value]
        if isinstance(value, Nodes):
            try:
                raw_nodes = getattr(value, "nodes", []) or []
            except Exception:
                return None
            return _sample_nodes_list(raw_nodes, max_nodes=max_nodes)
        if isinstance(value, list):
            return _sample_nodes_list(value, max_nodes=max_nodes)
        if not isinstance(value, dict):
            return None

        value_type = str(_safe_dict_get(value, "type", "") or "").strip().lower()
        raw_data = _safe_dict_get(value, "data")
        data = raw_data if isinstance(raw_data, dict) else value
        if value_type == "node":
            return [value]

        # 键集合与完整读取器保持一致，但每次遇到 list 都只消费固定样本。
        for target in (data, value):
            if not isinstance(target, dict):
                continue
            for key in ("messages", "nodes", "nodeList", "content", "message", "node", "data"):
                nested = _safe_dict_get(target, key)
                if nested is None:
                    continue
                if key == "node" and isinstance(nested, dict):
                    return [nested]
                if isinstance(nested, list):
                    found = _sample_nodes_list(
                        nested,
                        max_nodes=max_nodes,
                        parent_data=target,
                    )
                else:
                    found = _extract_inline_nodes_sample(
                        nested,
                        max_nodes=max_nodes,
                        _seen=seen,
                    )
                if found is not None:
                    return found
        if looks_like_node_data(data):
            return [value]
        return None
    finally:
        if object_id:
            seen.discard(object_id)


def _sample_nodes_list(
    items: Any,
    *,
    max_nodes: int,
    parent_data: dict[str, Any] | None = None,
) -> list[Any] | None:
    """只消费列表前 ``max_nodes`` 项，并复用节点/消息链判别规则。"""

    if not isinstance(items, list):
        return None
    try:
        # islice 在取得上限项后不会再向动态列表替身请求下一项。
        sample = list(islice(items, max_nodes))
    except Exception:
        return None
    # coerce_nodes_list 此时面对的最多是 32 项样本；即使它需要判别并浅拷贝也仍有硬上限。
    return coerce_nodes_list(sample, parent_data=parent_data)


def extract_inline_nodes(value: Any, _seen: set[int] | None = None) -> list[Any] | None:
    """递归读取内联节点；遇到 Python 容器自引用时失败关闭而不是无限递归。"""

    parsed = _parse_json_container(value)
    if parsed is not value:
        return extract_inline_nodes(parsed, _seen)

    seen = _seen if isinstance(_seen, set) else set()
    trackable = isinstance(value, (dict, list, Nodes, Node))
    object_id = id(value) if trackable else 0
    if object_id and object_id in seen:
        return None
    if object_id:
        seen.add(object_id)
    try:
        if isinstance(value, Node):
            return [value]
        if isinstance(value, Nodes):
            return coerce_nodes_list(list(getattr(value, "nodes", []) or []))
        if isinstance(value, list):
            return coerce_nodes_list(value)
        if not isinstance(value, dict):
            return None

        value_type = str(_safe_dict_get(value, "type", "") or "").strip().lower()
        raw_data = _safe_dict_get(value, "data")
        data = raw_data if isinstance(raw_data, dict) else value
        if value_type == "node":
            return [value]
        if value_type == "nodes":
            for key in ("nodes", "nodeList", "content", "message", "data"):
                nested = _safe_dict_get(data, key)
                found = extract_inline_nodes(nested, seen)
                if found is not None:
                    return found

        # API、OneBot 和 AstrBot 版本使用过多种节点容器键，逐个独立尝试。
        for target in (data, value):
            if not isinstance(target, dict):
                continue
            for key in ("messages", "nodes", "nodeList", "content", "message", "node"):
                nested = _safe_dict_get(target, key)
                if nested is None:
                    continue
                if key == "node" and isinstance(nested, dict):
                    return [nested]
                if isinstance(nested, list):
                    # 无 ``type`` 的单节点平台字典常见形态是
                    # ``{sender, time, group_id, message: [segments...]}``。列表本身只包含
                    # 正文槽位；如果脱离父字典递归处理，coerce_nodes_list 虽能识别它是
                    # 一条消息链，却会丢掉同一节点的发送者、时间和环境元数据。因此这里
                    # 把当前父字段一起交给包装逻辑。若 nested 实际是多节点列表，
                    # coerce_nodes_list 会原样返回节点集合，不会把父容器误塞进每个节点。
                    found = coerce_nodes_list(nested, parent_data=target)
                else:
                    found = extract_inline_nodes(nested, seen)
                if found is not None:
                    return found
        if looks_like_node_data(data):
            return [value]
        return None
    finally:
        if object_id:
            seen.discard(object_id)


def coerce_nodes_list(items: Any, parent_data: dict[str, Any] | None = None) -> list[Any] | None:
    """区分“节点列表”和“单个节点的普通消息段列表”。"""

    if not isinstance(items, list):
        return None
    if not items:
        return []
    if looks_like_message_chain(items):
        node_data: dict[str, Any] = {"content": list(items)}
        if isinstance(parent_data, dict):
            missing = object()
            for key in (
                "sender", "time", "timestamp", "date", "nickname", "name", "user_name",
                "user_id", "uin", "qq", "group_id", "group_name", "message_id",
            ):
                # 使用内建 dict.get 的安全包装，避免 dict 子类覆写 ``get``/``__contains__``
                # 后让一个坏元数据字段阻断正文恢复。缺失字段和显式值 None 必须区分：
                # 前者不写入，后者仍保留给下游逐字段回退逻辑判断。
                value = _safe_dict_get(parent_data, key, missing)
                if value is not missing:
                    node_data[key] = value
        return [{"type": "node", "data": node_data}]
    return list(items)


def looks_like_message_chain(items: list[Any]) -> bool:
    """判断列表更像一条消息链，而不是多条节点。"""

    segment_count = 0
    node_count = 0
    for item in items:
        if isinstance(item, Node) or (isinstance(item, dict) and looks_like_node_data(item)):
            node_count += 1
            continue
        try:
            seg_type, _ = normalize_segment(item)
        except Exception:
            seg_type = ""
        if seg_type in _MESSAGE_SEGMENT_TYPES:
            segment_count += 1
    return segment_count > 0 and node_count == 0


def looks_like_node_data(value: Any) -> bool:
    """按正文载荷加节点身份/时间字段识别无 type 的节点字典。"""

    if not isinstance(value, dict):
        return False
    if str(_safe_dict_get(value, "type", "") or "").lower() == "node":
        return True
    data = _safe_dict_get(value, "data")
    candidate = data if isinstance(data, dict) else value
    # dict 子类可能覆写 ``__contains__`` 并抛错；节点识别只能读取内建底层键集合。
    has_body = any(
        _safe_dict_contains(candidate, key)
        for key in ("message", "content", "chain")
    )
    has_metadata = any(
        _safe_dict_contains(candidate, key)
        for key in (
            "sender", "user_id", "uin", "qq", "nickname", "name", "user_name",
            "time", "timestamp", "date", "message_id",
        )
    )
    return has_body and has_metadata


def extract_forward_id(value: Any) -> str:
    """从转发组件或 API 数据中读取稳定 ID。"""

    if not isinstance(value, dict):
        return ""
    nested = _safe_dict_get(value, "data")
    candidates = [nested, value] if isinstance(nested, dict) else [value]
    for candidate in candidates:
        for key in ("id", "forward_id", "message_id", "res_id"):
            resolved = normalize_id(_safe_dict_get(candidate, key))
            if resolved:
                return resolved
    return ""


def _parse_json_container(value: Any) -> Any:
    """只把可解析 JSON 的字符串转换为结构，普通文本保持原对象。"""

    if not isinstance(value, str):
        return value
    parsed = safe_json_loads(value.strip())
    return parsed if parsed is not None else value


def _safe_dict_get(value: dict[str, Any], key: str, default: Any = None) -> Any:
    """绕过恶意 dict 子类覆盖的 get；读取失败返回默认值。"""

    try:
        return dict.get(value, key, default)
    except Exception:
        return default


def _safe_dict_contains(value: dict[str, Any], key: str) -> bool:
    """绕过 dict 子类覆写的成员判断；底层键集合不可读时返回 ``False``。"""

    try:
        return bool(dict.__contains__(value, key))
    except Exception:
        return False
