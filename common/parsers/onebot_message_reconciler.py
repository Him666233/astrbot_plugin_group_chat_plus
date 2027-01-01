"""补回 OneBot 适配器查询失败时丢弃的 At/File，保留已包装组件及其顺序。

普通逐槽兜底只能处理仍存在的组件；如果适配器已经丢掉整个槽位，就必须先恢复槽位。
本模块利用公开事件对象保留的 raw_message 与包装链做有界、唯一的顺序对齐，成功时
只补缺失的 At/File，后续仍由各自解析器完成资料查询和未知占位。这里不直接调用平台
API，也不把原始链整体覆盖回工作链，避免覆盖语音转写、媒体本地路径或上游文字处理。
"""

from __future__ import annotations

from typing import Any

from ..platform.host_version import core_version
from ..utils.logging import log_detail
from .component_normalizer import normalize_segment
from .onebot_adapter_slots import build_onebot_alignment_slots

_MAX_RECONCILE_SEGMENTS = 512
# 原始链和包装链分别受此上限约束，使对齐表最多为 513 × 513 个状态。
# 超限只跳过这项可选恢复，原链仍交给后续正常解析和逐槽兜底。


def recover_onebot_message_chain(chain: Any, *, event: Any) -> Any:
    """只在可靠对齐的 aiocqhttp 普通消息中补回缺失槽位，不调用 API、不修改原链。

    4.30.4 可能在查询异常时丢失 At，4.30.5 即使查不到昵称也保留有效 At。
    两版都可能缺失 File。包装链必须是按适配器规则转换后的原始槽位的有序子序列。
    语音转写、文字改写、不可读字段、超限或歧义均保持原包装链，不猜测对应位置。
    新版或无法核实版本时不从原始链复活被上游移除的点名，避免改变回复权重。

    参数:
        chain: AstrBot 已包装的消息链。只接受列表形态，不枚举未知容器。
        event: 当前事件，提供平台名、原始 OneBot 消息和可选的身份核对字段。

    返回:
        恢复成功时返回新列表；其中已有组件保留原对象，新增槽位为标准字典消息段。
        无需恢复、不满足条件或任一读取异常时，返回传入的 chain 对象本身。
    """

    try:
        if not isinstance(chain, list) or len(chain) > _MAX_RECONCILE_SEGMENTS:
            return chain
        if event.get_platform_name() != "aiocqhttp":
            return chain
        raw = event.message_obj.raw_message
        if not isinstance(raw, dict) or dict.get(raw, "post_type") != "message":
            return chain
        segments = dict.get(raw, "message")
        if not isinstance(segments, list) or len(segments) > _MAX_RECONCILE_SEGMENTS:
            return chain
        # raw 和包装来源的账号、群、发送者同时可读时必须一致；明确冲突说明两条链
        # 不能绑定为同一消息。字段缺失只表示无法补充核对，不凭空生成新的身份字段。
        for raw_key, method in (
            ("self_id", "get_self_id"),
            ("group_id", "get_group_id"),
            ("user_id", "get_sender_id"),
        ):
            getter = getattr(event, method, None)
            value = str(getter() or "") if callable(getter) else ""
            raw_value = str(dict.get(raw, raw_key) or "")
            if value and raw_value and value != raw_value:
                return chain

        # 转换只会合并或减少槽位。原始段数已不足时，无需读取包装组件的属性。
        if len(segments) <= len(chain):
            return chain
        wrapped_slots = [normalize_segment(segment) for segment in chain]
        raw_slots = build_onebot_alignment_slots(
            segments,
            wrapped_types={kind for kind, _ in wrapped_slots},
        )
        if len(raw_slots) <= len(chain):
            return chain
        # 只在确实缺少 At 时检查版本。新版缺口来源不明，整条保留原包装链。
        if sum(t == "at" for t, _ in raw_slots) > sum(t == "at" for t, _ in wrapped_slots):
            if core_version() != "4.30.4":
                log_detail(None, "[ChatPlus] 当前适配器无法证明点名丢失，保留 OneBot 包装链")
                return chain
        match_indices = _unique_alignment(raw_slots, wrapped_slots)
        if match_indices is None:
            return chain
        result: list[Any] = []
        matched = dict(zip(match_indices, chain))
        # match_indices 将包装链每个对象绑定到唯一的原始位置。已匹配位置原样复用对象，
        # 未匹配位置已经由对齐算法证明是可恢复的 At/File；保留它们的原始相对顺序。
        for index, (raw_type, raw_data) in enumerate(raw_slots):
            if index in matched:
                result.append(matched[index])
            else:
                result.append({"type": raw_type, "data": raw_data})
        log_detail(None, "[ChatPlus] 从 OneBot raw 补回 %s 个 At/File 槽位", len(result) - len(chain))
        return result
    except Exception as exc:
        log_detail(None, "[ChatPlus] OneBot 槽位对齐失败，保留包装链: %s", exc)
    return chain


def _unique_alignment(
    raw: list[tuple[str, dict[str, Any]]],
    wrapped: list[tuple[str, dict[str, Any]]],
) -> list[int] | None:
    """寻找包装链在原始链中的唯一有序对齐；无解或多解时返回 None。

    raw 和 wrapped 都是归一化后的 ``(类型, 字段字典)`` 列表。原始槽位只有两种去向：
    与当前包装槽位匹配，或被确认为可恢复的缺口；包装槽位没有被跳过、替换的分支。
    返回值按包装链顺序记录各组件的原始下标，供调用方原样复用包装对象。
    """

    n, m = len(raw), len(wrapped)
    # ways[i][j] 表示 raw[i:] 与 wrapped[j:] 的合法对齐数量：0 为无解，1 为唯一解，
    # 2 表示至少两解。只需要判断唯一性，因此超过 2 的计数都截为 2，避免大整数增长。
    # 空原始后缀只能对应空包装后缀，所以末端 ways[n][m] 是唯一成立的基础状态。
    ways = [[0] * (m + 1) for _ in range(n + 1)]
    ways[n][m] = 1
    for i in range(n - 1, -1, -1):
        recoverable = _is_recoverable(*raw[i])
        for j in range(m, -1, -1):
            # 跳过当前原始槽位代表它在包装阶段丢失，仅 At/File 的有效槽位允许这样做；
            # 同时消费两个槽位代表保留的组件匹配成功。两条分支相加后即可识别歧义。
            count = ways[i + 1][j] if recoverable else 0
            if j < m and _same_slot(*raw[i], *wrapped[j]):
                count += ways[i + 1][j + 1]
            ways[i][j] = min(count, 2)
    if ways[0][0] != 1:
        # 即使每个局部字段看起来都能匹配，重复目标或同名文件也可能有多种全局位置。
        # 此时不能选择其中一种猜测，否则恢复出的原始顺序可能错误。
        return None
    indices: list[int] = []
    j = 0
    # 已确认全局只有一条路径，才从头重建。匹配分支若仍能到达终点，就必然是唯一路径；
    # 否则当前 raw[i] 只能走可恢复缺口分支，j 保持不变，等待下一个原始槽位。
    for i in range(n):
        if j < m and _same_slot(*raw[i], *wrapped[j]) and ways[i + 1][j + 1]:
            indices.append(i)
            j += 1
    return indices


def _same_slot(
    raw_type: str,
    raw: dict[str, Any],
    wrapped_type: str,
    wrapped: dict[str, Any],
) -> bool:
    """判断两个槽位能否视为同一组件，不负责确认整条链是否唯一。

    文字必须一致，At/Reply/Forward 必须具有相同目标或引用 ID。文件先比较两侧共有的
    ID、URL 类引用，再考虑名称；其他同类型组件允许适配器改变媒体路径，匹配成功后
    仍保留包装对象。局部可匹配并不代表立即接受，重复位置由全链动态规划拒绝。
    """

    wrapped_type = "text" if wrapped_type == "plain" else wrapped_type
    if raw_type != wrapped_type:
        return False
    if raw_type == "text":
        return raw.get("text") == wrapped.get("text")
    if raw_type in {"markdown", "mface", "inline_keyboard"}:
        # 只有包装链明确保留原类型时才会到这里。内容已改写时不猜测对应关系。
        return raw == wrapped
    if raw_type in {"at", "reply", "forward"}:
        key = "qq" if raw_type == "at" else "id"
        return bool(raw.get(key)) and str(raw[key]) == str(wrapped.get(key))
    if raw_type == "file":
        matched_reference = False
        # ID/URL 冲突不能被相同名称掩盖，不同字段类别也不能互相冒充。某类稳定引用
        # 只有一侧提供时不据此否定；两侧都有却没有交集则立即拒绝，包括“ID 相同而 URL
        # 明确不同”的情况。这样同名文件不会掩盖已经可见的资源冲突。
        for keys in (("id", "file_id"), ("url",)):
            raw_refs = {str(raw[k]) for k in keys if raw.get(k)}
            wrapped_refs = {str(wrapped[k]) for k in keys if wrapped.get(k)}
            if raw_refs and wrapped_refs:
                if not raw_refs & wrapped_refs:
                    return False
                matched_reference = True
        if matched_reference:
            return True
        # 没有共同可比的稳定引用时才尝试适配器保留的名称或文件字段。名称匹配只是
        # 候选关系，同名造成多个位置可选时仍会被 _unique_alignment 拒绝。
        keys = ("name", "file_name", "file", "file_")
        raw_names = {str(raw[k]) for k in keys if raw.get(k)}
        wrapped_names = {str(wrapped[k]) for k in keys if wrapped.get(k)}
        return bool(raw_names & wrapped_names)
    return True


def _is_recoverable(kind: str, data: dict[str, Any]) -> bool:
    """只恢复适配器会因资料查询失败丢弃的组件，不提升 notice/Poke 或任意文本。"""

    if kind == "at":
        target = str(data.get("qq") or "").strip()
        return target == "all" or (target.isdigit() and int(target) > 0)
    if kind == "file":
        return any(data.get(key) for key in ("name", "file_name", "file", "url", "file_id", "id"))
    return False
