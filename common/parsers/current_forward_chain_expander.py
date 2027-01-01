"""当前消息顶层 Forward 的公共链级展开器。

本模块只扫描调用方工作链的顶层槽位，不递归进入 Reply、Forward 节点或普通字典字段。
每一个 ``Forward/forward_msg/Nodes/Node`` 槽位独立归一化、独立选取 raw 增强来源、独立
解析并原位替换；某一槽失败不会阻断后面的同类槽位或普通正文。

平台包装层有时只留下 ``Forward(id=...)``，raw OneBot 消息段却仍带完整内联节点。为避免
丢失，解析候选优先按相同转发资源 ID 配对；仅当两侧 Forward 数量一致、已有 ID 没有
冲突时，才保留无 ID 内联节点的同序号兼容路径。适配器可能丢弃无效 Forward，因此不能
在数量变化后继续盲用序号。已配对候选再比较信息量，同分时 raw 优先、source 次之，
最后才是当前槽位。这个配对只替换 Forward 自己，其他槽位绝不合并、删除或重排。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
from typing import Any

from ..models.config import ForwardMessageParsingConfig
from .component_normalizer import Node, Nodes, normalize_segment
from .forward_parser import (
    FORWARD_DISABLED_PLACEHOLDER,
    parse_forward_segment,
)
from .forward_node_normalizer import normalize_forward_node
from .forward_source_reader import extract_forward_id, read_forward_source_sample
from .parser_runtime import build_parser_runtime
from .placeholders import FORWARD_UNKNOWN
from .replacement_text import block_text
from .safe_component_type import safe_component_type_name
from .text_segment import make_text_segment
from .working_chain import build_working_chain
from ..utils.logging import log_detail


_FORWARD_TYPES = frozenset({"forward", "forward_msg", "nodes", "node"})


@dataclass(frozen=True, slots=True)
class CurrentForwardExpansionResult:
    """顶层 Forward 展开后的工作链和逐槽计数。"""

    chain: list[Any]
    parsed_count: int = 0
    failed_count: int = 0


async def expand_current_forward_chain(
    chain: list[Any],
    *,
    source_content: Any = None,
    raw_event_content: Any = None,
    event: Any = None,
    bot: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    forward_config: ForwardMessageParsingConfig | None = None,
) -> CurrentForwardExpansionResult:
    """逐槽原位展开当前工作链的全部顶层 Forward。

    ``chain`` 必须是可修改的顶层工作副本。函数仅赋值 ``chain[index]``，不会修改原始
    组件对象，也不会把转发节点内部 notice 返回给外层当前消息前缀。
    """

    config = forward_config or ForwardMessageParsingConfig()
    context = parse_context if isinstance(parse_context, dict) else {}
    runtime = build_parser_runtime(
        event=event,
        bot=bot,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=context,
        max_depth=max_depth,
        depth=depth,
        forward_message_config=config,
    )
    # runtime 让节点解析能继续读取 event/bot，并把转发专用配置粘性传入
    # Forward -> Reply -> Forward；外层工作链本身仍保持 current 作用域。
    raw_forward_slots = _collect_top_level_forward_slots(raw_event_content)
    source_forward_slots = _collect_top_level_forward_slots(source_content)
    current_forward_slots = _collect_top_level_forward_slots(chain)
    source_forward_matches = _pair_forward_slots(current_forward_slots, source_forward_slots)
    # 前序步骤通常保留 Forward 对象；若某个包装层去掉了资源 ID，可从已确认属于同槽的
    # source 恢复配对锚点。这样 raw 与 source 都带明确 ID 时也必须一致，不能通过无 ID
    # current 绕过冲突检查。所有匹配在原位替换前完成，避免前面的替换改变后面的序号。
    identity_slots = [
        current
        if _forward_resource_id(current) or source_match is None
        else source_match
        for current, source_match in zip(current_forward_slots, source_forward_matches)
    ]
    raw_forward_matches = _pair_forward_slots(identity_slots, raw_forward_slots)
    parsed_count = 0
    failed_count = 0
    forward_ordinal = 0

    for index in range(len(chain)):
        current_segment = chain[index]
        current_normalization_failed = False
        try:
            seg_type, _ = normalize_segment(current_segment)
            is_forward = seg_type in _FORWARD_TYPES
        except Exception:
            # 完整归一化失败时只使用低风险类型线索。无法确认类型的槽位必须原样保留，
            # 不能因为“看起来复杂”就把普通组件误替换成转发占位。
            is_forward = _looks_like_top_level_forward(current_segment)
            current_normalization_failed = is_forward
        if not is_forward and _looks_like_top_level_forward(current_segment):
            # 某些损坏代理会让 normalize_segment 安全返回空类型而不是抛异常。低风险类型
            # 线索仍明确属于 Forward 时继续进入本槽位处理；若 raw/source 有可配对的完整
            # 候选则先尝试救回，所有来源都不可读时才写稳定占位。
            is_forward = True
            current_normalization_failed = True
        if not is_forward:
            continue

        parse_candidate = _select_forward_candidate(
            forward_ordinal,
            raw_forward_matches=raw_forward_matches,
            source_forward_matches=source_forward_matches,
            current_segment=current_segment,
        )
        forward_ordinal += 1
        parsed_count += 1

        if not bool(getattr(config, "enabled", True)):
            # 禁用必须发生在调用核心解析器之前，保证只有 ID 的 Forward 也绝不会触发
            # get_forward_msg/get_msg；槽位仍写入明确占位，避免 renderer 静默吞掉消息。
            chain[index] = make_text_segment(block_text(FORWARD_DISABLED_PLACEHOLDER))
            continue

        if current_normalization_failed and _forward_candidate_score(parse_candidate) <= 1:
            # 当前槽和双来源候选都只剩安全类型事实，没有可交给核心的业务字段。
            log_detail(None, "[ChatPlus] 当前 Forward 槽位无可读业务字段，已写稳定占位")
            chain[index] = make_text_segment(block_text(FORWARD_UNKNOWN))
            failed_count += 1
            continue

        try:
            forward_text = await parse_forward_segment(
                parse_candidate,
                self_id=self_id,
                self_name=self_name,
                call_action=call_action,
                parse_context=context,
                max_depth=max_depth,
                depth=depth,
                forward_message_config=config,
                runtime=runtime,
            )
            normalized_text = str(forward_text or "").strip()
            if not normalized_text:
                # 核心解析器返回空字符串同样属于该槽位失败；使用稳定占位并继续后续槽位。
                log_detail(None, "[ChatPlus] 当前 Forward 槽位返回空文本，已写稳定占位")
                normalized_text = FORWARD_UNKNOWN
                failed_count += 1
            elif normalized_text == FORWARD_UNKNOWN:
                # 核心已完成所有内联/API 回退仍只能返回统一缺失占位，计入失败槽但继续解析。
                log_detail(None, "[ChatPlus] 当前 Forward 槽位解析降级为缺失占位")
                failed_count += 1
        except Exception as exc:
            # 顶层 Forward 主失败：占位保留槽位存在、failed_count 有计数；坏转发组件
            # 可能高频触发，因此观测走详细日志，阶段级失败仍由编排器恒显告警。
            log_detail(
                None,
                "[ChatPlus] 当前顶层 Forward 槽位解析失败，已写稳定占位: %s",
                exc,
            )
            normalized_text = FORWARD_UNKNOWN
            failed_count += 1
        chain[index] = make_text_segment(block_text(normalized_text))

    return CurrentForwardExpansionResult(
        chain=chain,
        parsed_count=parsed_count,
        failed_count=failed_count,
    )


def build_fallback_current_forward_expansion(
    chain: list[Any],
) -> CurrentForwardExpansionResult:
    """链级入口异常时逐槽替换仍可识别的顶层 Forward。

    该兜底不读取 ID、节点或其他业务字段，也绝不调用平台 API；它只保证外层适配器
    即使异常，也不会把 Forward 原组件交给 renderer 后静默消失。
    """

    parsed_count = 0
    for index in range(len(chain)):
        segment = chain[index]
        try:
            seg_type, _ = normalize_segment(segment)
            is_forward = seg_type in _FORWARD_TYPES
        except Exception:
            is_forward = _looks_like_top_level_forward(segment)
        if not is_forward and _looks_like_top_level_forward(segment):
            is_forward = True
        if not is_forward:
            continue
        chain[index] = make_text_segment(block_text(FORWARD_UNKNOWN))
        parsed_count += 1
    return CurrentForwardExpansionResult(
        chain=chain,
        parsed_count=parsed_count,
        failed_count=parsed_count,
    )


def _collect_top_level_forward_slots(content: Any) -> list[Any]:
    """安全收集一个来源中的顶层 Forward 槽位，保持出现顺序。"""

    if content is None:
        return []
    try:
        source_chain = build_working_chain(content)
    except Exception as exc:
        # raw/source 链构建失败只失去增强候选，不丢当前槽位；详细日志保留原因。
        log_detail(None, "[ChatPlus] Forward 来源链构建失败，按无候选处理: %s", exc)
        return []

    slots: list[Any] = []
    for segment in source_chain:
        try:
            seg_type, _ = normalize_segment(segment)
            if seg_type in _FORWARD_TYPES:
                slots.append(segment)
        except Exception:
            # raw/source 中不可读但类型明确的 Forward 也保留为候选；核心调用若仍失败，
            # 主循环会只给当前槽位写占位，不会影响下一个序号。
            if _looks_like_top_level_forward(segment):
                slots.append(segment)
        else:
            if seg_type not in _FORWARD_TYPES and _looks_like_top_level_forward(segment):
                slots.append(segment)
    return slots


def _forward_resource_id(segment: Any) -> str:
    """仅提取转发资源 ID；Node 的历史消息 ID 不能参与资源配对。"""

    # 标准 Node/Nodes 没有合并转发资源 ID。提前返回也避免为了身份检查复制节点正文。
    if isinstance(segment, (Node, Nodes)):
        return ""
    try:
        seg_type, data = normalize_segment(segment)
        if seg_type not in {"forward", "forward_msg"}:
            return ""
        return extract_forward_id(data)
    except Exception:
        # 包装对象不可读只失去 ID 证据，仍可尝试无冲突、数量相等的同槽恢复路径。
        return ""


def _pair_forward_slots(reference: list[Any], candidates: list[Any]) -> list[Any | None]:
    """为每个目标 Forward 找同一资源候选，不跨错位槽借用未知身份的内联正文。

    ID 命中不要求序号一致，因此包装层丢弃前面的无效 Forward 后仍能找回完整 raw 节点。
    无 ID 兼容只在两侧数量相同且全部已知 ID 锚点一致时开启；一旦数量或锚点不符，就
    无法证明同序号是同一资源，此时交回当前组件，由正式解析器执行既有 API/占位兜底。
    本阶段只读身份字段，不增加 API 请求，也不展开或评分节点内容。
    """

    reference_ids = [_forward_resource_id(segment) for segment in reference]
    candidate_ids = [_forward_resource_id(segment) for segment in candidates]
    ids_to_ordinals: dict[str, list[int]] = {}
    for index, resource_id in enumerate(candidate_ids):
        if resource_id:
            ids_to_ordinals.setdefault(resource_id, []).append(index)
    position_is_safe = len(reference) == len(candidates) and all(
        not left or not right or left == right
        for left, right in zip(reference_ids, candidate_ids)
    )
    # 某个 ID 能在另一序号找到，也已经证明两侧发生错位；不能因为原序号恰好缺 ID
    # 就仍宣布位置安全，否则那个 raw 会先按 ID 配给前槽、又按位置重复借给后槽。
    if position_is_safe:
        position_is_safe = all(
            not resource_id
            or resource_id not in ids_to_ordinals
            or candidate_ids[ordinal] == resource_id
            for ordinal, resource_id in enumerate(reference_ids)
        )
    matches: list[Any | None] = []
    for ordinal, resource_id in enumerate(reference_ids):
        matching_ordinals = ids_to_ordinals.get(resource_id, []) if resource_id else []
        if matching_ordinals:
            # 同 ID 重复出现时优先保留原槽；若本槽没有该 ID 且出现多次，缺少唯一证据，
            # 不任选某一份节点。正常的单个资源 ID 则允许跨序号找回。
            if ordinal in matching_ordinals:
                matches.append(candidates[ordinal])
            elif len(matching_ordinals) == 1:
                matches.append(candidates[matching_ordinals[0]])
            else:
                matches.append(None)
        elif position_is_safe:
            matches.append(candidates[ordinal])
        else:
            matches.append(None)
    return matches


def _select_forward_candidate(
    ordinal: int,
    *,
    raw_forward_matches: list[Any | None],
    source_forward_matches: list[Any | None],
    current_segment: Any,
) -> Any:
    """只在已确认可以配对的来源之间选择信息最完整的 Forward 候选。"""

    # 顺序同时表达同一序号上的来源优先级：raw 与其他候选信息量相同时胜出；但 source
    # 带内联 nodes 而 raw 只剩 ID 时，不能让 raw 反向覆盖更完整的数据。
    candidates: list[tuple[int, int, Any]] = []
    if 0 <= ordinal < len(raw_forward_matches):
        raw_candidate = raw_forward_matches[ordinal]
        if raw_candidate is not None:
            candidates.append((_forward_candidate_score(raw_candidate), 2, raw_candidate))
    if 0 <= ordinal < len(source_forward_matches):
        source_candidate = source_forward_matches[ordinal]
        if source_candidate is not None:
            candidates.append((_forward_candidate_score(source_candidate), 1, source_candidate))
    candidates.append((_forward_candidate_score(current_segment), 0, current_segment))
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


def _forward_candidate_score(segment: Any) -> int:
    """有限估算候选的可解析信息量；只用于已配对的同一资源来源选择。

    评分最多查看前八个节点，并且只做节点归一化与字段存在性判断，不调用平台 API、
    不递归展开 Reply/Forward，也不按正文字符长度放大分数。这样 raw/source 同时带内联
    nodes 时，真正含更多发送者、时间、环境和正文槽位的候选会胜出，同时恶意超大节点
    集合也不能让候选选择阶段产生无界遍历。
    """

    try:
        seg_type, data = normalize_segment(segment)
    except Exception:
        return 1 if _looks_like_top_level_forward(segment) else 0
    if seg_type not in _FORWARD_TYPES or not isinstance(data, dict):
        return 0

    score = 2
    try:
        nodes, forward_id = read_forward_source_sample(segment, max_nodes=8)
    except Exception:
        nodes, forward_id = None, ""
    if forward_id:
        score += 3
    if nodes is not None:
        # “存在可读内联节点容器”本身远比只有资源 ID 完整；节点总量只小幅、封顶计分，
        # 防止数量压倒单节点中更关键的身份/时间/正文信息。
        score += 20 + min(len(nodes), 8)
        for node in nodes[:8]:
            score += _forward_node_information_score(_bounded_node_score_view(node))
    return score


def _forward_node_information_score(node: Any) -> int:
    """对单节点做无 API、无嵌套展开的有界信息量评分。"""

    try:
        normalized = normalize_forward_node(node)
    except Exception:
        return 0
    if normalized is None:
        return 0
    metadata, segments = normalized
    score = 0
    # 发送者名称/ID与历史时间是用户最关心、也最容易在包装层丢失的节点事实，权重高于
    # 可选角色和环境。每个字段只按“可用/不可用”计分，不把外部文本长度带入排序。
    score += 4 if metadata.sender_name else 0
    score += 4 if metadata.sender_id else 0
    score += 3 if metadata.timestamp > 0 else 0
    score += 1 if metadata.sender_role else 0
    score += 2 if metadata.environment_name else 0
    score += 2 if metadata.environment_id else 0
    score += 1 if metadata.message_id else 0
    if segments:
        # 正文存在给固定基础分，再按最多八个顶层槽位小幅加分；这里不会解析槽位内部。
        score += 4 + min(len(segments), 8)
    return score


def _bounded_node_score_view(node: Any, *, max_components: int = 8) -> Any:
    """构造仅供评分的节点浅视图，避免归一化时复制完整组件链。"""

    component_limit = max(1, min(int(max_components), 32))
    if isinstance(node, Node):
        try:
            raw_content = getattr(node, "content", []) or []
            sampled_content = list(islice(raw_content, component_limit))
        except Exception:
            sampled_content = []
        return {
            "type": "node",
            "data": {
                "user_id": _safe_object_field(node, "uin"),
                "nickname": _safe_object_field(node, "name"),
                "time": _safe_object_field(node, "time"),
                "content": sampled_content,
            },
        }
    if not isinstance(node, dict):
        return node

    # 只复制评分会读取的固定元数据键；恶意超大 dict 不会因为 ``dict(node)`` 被全量复制。
    raw_data = _safe_dict_field(node, "data")
    source = raw_data if isinstance(raw_data, dict) else node
    bounded: dict[str, Any] = {}
    for key in (
        "sender", "nickname", "name", "user_name", "user_id", "uin", "qq",
        "role", "group_role", "time", "timestamp", "date", "group", "group_id",
        "environment_id", "guild_id", "channel_id", "group_name", "environment_name",
        "guild_name", "channel_name", "message_id", "id", "seq",
    ):
        value = _safe_dict_field(source, key, _MISSING_SCORE_FIELD)
        if value is not _MISSING_SCORE_FIELD:
            bounded[key] = value

    for body_key in ("message", "content", "chain", "origin", "raw_message"):
        body = _safe_dict_field(source, body_key, _MISSING_SCORE_FIELD)
        if body is _MISSING_SCORE_FIELD or body is None:
            continue
        if isinstance(body, list):
            try:
                body = list(islice(body, component_limit))
            except Exception:
                body = []
        bounded[body_key] = body
        break
    return {"type": "node", "data": bounded}


_MISSING_SCORE_FIELD = object()
"""区分评分字段缺失与平台显式提供 ``None`` 的私有哨兵。"""


def _safe_dict_field(value: dict[str, Any], key: str, default: Any = None) -> Any:
    """绕过 dict 子类覆写，读取单个评分字段。"""

    try:
        return dict.get(value, key, default)
    except Exception:
        return default


def _safe_object_field(value: Any, name: str) -> Any:
    """读取标准 Node 的单个评分字段；动态属性失败时返回空值。"""

    try:
        return getattr(value, name, "")
    except Exception:
        return ""


def _looks_like_top_level_forward(segment: Any) -> bool:
    """仅凭低风险类型线索识别四种顶层合并转发形态。"""

    try:
        # safe_component_type_name 当前会把这些别名收敛为 forward；保留完整集合判断，
        # 即使未来公共安全类型模块改为保留原名，本展开器仍不会漏掉 Node/Nodes。
        return safe_component_type_name(segment) in _FORWARD_TYPES
    except Exception:
        return False
