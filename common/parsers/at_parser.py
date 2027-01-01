"""@ 消息解析器。

本模块只负责 @ 组件本身的文本表达，不负责判断“是否应该回复”。
也就是说，@AI、@全体、@其他人都会被解析成可读文本；真正的触发策略应放在
上层决策/触发检测模块，而不是在消息解析层吞掉信息。
"""

from __future__ import annotations

from typing import Any

from .at_target_resolver import is_at_all_target, read_at_target_fields
from .component_normalizer import normalize_segment, normalize_segments
from .identity_parser import parse_at_target_identity
from .value_reader import clean_text, normalize_id, same_id
from ..utils.logging import log_detail


AT_DIRECTION_WITH_AI_NOTICE = (
    "【@指向说明】这条消息除了@你，也@了其他用户，不一定只是在对你一个人说。"
)
AT_DIRECTION_OTHERS_NOTICE = (
    "【@指向说明】这条消息通过@符号指定了其他用户，并非只发给你本人。"
)
AT_ALL_NOTICE = (
    "【@全体成员说明】这是一条@全体成员消息。"
    "它也包含你，但不一定是专门只对你说的。"
)


def parse_at_segment(
    at_segment: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """解析单个 @ 消息段为可读文本。

    参数:
        at_segment: 单个 @ 组件或平台字典消息段。
        self_id/self_name: AI 当前账号信息，用于把 @AI 标成“你”。

    返回:
        形如 “@昵称(ID:xxx)” 的文本；@ 全体返回 “@全体成员”。
    """

    target_id, target_name = read_at_target_fields(at_segment)

    if is_at_all_target(target_id=target_id, target_name=target_name):
        # @全体没有具体用户 ID，不进入普通身份解析，直接使用固定文本。
        return "@全体成员"

    # 身份格式化统一走 identity_parser，保证 @、引用、转发里的用户展示风格一致。
    display = parse_at_target_identity(
        target_name=target_name,
        target_id=target_id,
        self_id=self_id,
        self_name=self_name,
    )
    return f"@{display}"


def parse_at_message(
    segments: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """提取消息链里所有 @ 目标的摘要文本。

    参数:
        segments: 任意可归一化消息内容。
        self_id/self_name: AI 当前账号信息，用于标记 @AI。

    返回:
        所有 @ 目标用空格拼接后的摘要。这个函数只适合做摘要；
        构建完整正文时应使用 message_parser，让每个 @ 留在原位置。
    """

    # mentions 收集所有 @ 目标的短文本。这个函数做摘要，不改变原始消息链。
    mentions = []
    for segment in normalize_segments(segments):
        try:
            seg_type, _ = normalize_segment(segment)
        except Exception as exc:
            # 顶层链可能含尚未轮到本步骤处理的异常组件；它不应让固定 @ 方向说明扫描失败。
            log_detail(None, "[ChatPlus] @ 摘要跳过不可读槽位: %s", exc)
            continue
        if seg_type == "at":
            # 这里只做摘要提取，不改变原消息链；完整正文解析应由 message_parser 处理。
            mentions.append(
                parse_at_segment(segment, self_id=self_id, self_name=self_name)
            )
    # 没有 @ 时 join 结果为 ""，语义是“没有摘要可注入”，不是解析失败。
    return " ".join(mentions)


def parse_at_others_hint(
    segments: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """解析这条消息中 @ 了其他人的摘要提示。

    参数:
        segments: 任意可归一化消息内容。
        self_id/self_name: AI 当前账号信息；会排除 @AI 自己和 @全体。

    返回:
        没有 @ 他人时返回空字符串；存在时返回“这条消息还提到了谁”的提示。
        这个提示不能表达“消息不是发给你”，只表达额外提及对象。
    """

    # others 只保存“除了 AI 自己和全体以外”的 @ 目标，用于在提示词里补充额外提及对象。
    others = []
    for segment in normalize_segments(segments):
        try:
            seg_type, _ = normalize_segment(segment)
        except Exception as exc:
            log_detail(None, "[ChatPlus] @ 他人提示跳过不可读槽位: %s", exc)
            continue
        if seg_type != "at":
            # 负向判断：不是 @ 组件就跳过。这里不返回，因为一条消息里可能还有后续 @。
            continue
        target_id, target_name = read_at_target_fields(segment)
        if (
            not target_id
            or is_at_all_target(target_id=target_id, target_name=target_name)
            or same_id(target_id, self_id)
        ):
            # 负向判断集中在这里：
            # 1. 没有 target_id：无法确认被 @ 的具体人，不能写入“他人提示”。
            # 2. target_id=all：@全体不是某个“其他人”。
            # 3. target_id == self_id：这是 @AI 自己，属于触发/正文信息，不属于“还提到了谁”。
            continue
        others.append(
            parse_at_segment(segment, self_id=self_id, self_name=self_name)
        )

    if not others:
        # 返回空字符串表示没有额外提示要拼进上下文。调用方可以直接 `if hint:` 判断。
        return ""
    # 这个提示只说明“消息额外提到了这些人”，不能被用于判断机器人是否应该回复。
    return f"[艾特他人提示: 这条消息还提到了 {'、'.join(others)}]"


def parse_at_direction_notice(
    segments: Any,
    *,
    self_id: Any = "",
    self_name: Any = "",
) -> str:
    """构建当前主消息的 @ 指向系统说明。

    本函数只扫描传入列表的顶层 At 槽位，不递归进入 Reply 或 Forward。这样主消息提示
    不会把引用/转发内部的 @ 误判成用户当前正在指向谁。

    返回空字符串表示没有额外指向说明；返回非空字符串时由消息前缀构造器放到最终冒号前。
    """

    has_at_ai = False
    has_at_others = False
    resolved_self_id = normalize_id(self_id)
    resolved_self_name = clean_text(self_name)

    for segment in normalize_segments(segments):
        try:
            seg_type, _ = normalize_segment(segment)
        except Exception as exc:
            # 顶层链可能含尚未轮到本步骤处理的异常组件；它不应让固定 @ 方向说明扫描失败。
            log_detail(None, "[ChatPlus] @ 方向说明跳过不可读槽位（可能影响说明完整性）: %s", exc)
            continue
        if seg_type != "at":
            continue

        target_id, target_name = read_at_target_fields(segment)
        if is_at_all_target(target_id=target_id, target_name=target_name):
            # @全体有独立说明，不把它重复计入 @他人方向提示。
            continue
        if same_id(target_id, resolved_self_id) or (
            not target_id
            and resolved_self_name
            and target_name == resolved_self_name
        ):
            has_at_ai = True
        else:
            # 无法识别 ID 的普通 At 仍属于“指向了某个对象”，保守按 @他人处理。
            has_at_others = True

    if not has_at_others:
        return ""
    if has_at_ai:
        return AT_DIRECTION_WITH_AI_NOTICE
    return AT_DIRECTION_OTHERS_NOTICE


def parse_at_all_notice(segments: Any) -> str:
    """检测当前主消息顶层是否包含 @全体，并返回固定系统说明。"""

    for segment in normalize_segments(segments):
        try:
            seg_type, _ = normalize_segment(segment)
        except Exception as exc:
            log_detail(None, "[ChatPlus] @ 全体说明跳过不可读槽位（可能漏检）: %s", exc)
            continue
        if seg_type != "at":
            continue
        target_id, target_name = read_at_target_fields(segment)
        if is_at_all_target(target_id=target_id, target_name=target_name):
            return AT_ALL_NOTICE
    return ""
