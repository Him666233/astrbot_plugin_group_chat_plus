"""当前消息元数据前缀构建器。

当前主消息最终会被格式化成：
    [时间] 发送者 [可选环境]: 正文

这里单独负责前缀，是为了让正文解析和元数据格式化解耦。引用、转发节点也有自己的
前缀构造方式，不能全部混用当前消息前缀。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .placeholders import UNKNOWN_GROUP_ID, UNKNOWN_GROUP_NAME
from .sender_parser import parse_sender_display
from .timestamp_parser import format_timestamp_or_unknown
from .value_reader import clean_text, normalize_id, safe_metadata_atom


def build_current_message_prefix(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = 0,
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    include_sender: bool = True,
    include_timestamp: bool = True,
    include_environment: bool = False,
) -> str:
    """构建当前主消息专用元数据前缀。

    参数:
        sender_name/sender_id: 当前消息发送者信息。
        timestamp: 当前消息自己的接收/发送时间戳，不应传实时当前时间。
        self_id/self_name: AI 当前账号信息，用于把发送者是 AI 自己的情况标成"你"。
        group_role: 当前发送者在环境里的角色。
        group_name/group_id: 当前聊天环境名称和环境 ID，仅 include_environment 为真时使用。
        include_sender/include_timestamp/include_environment: 控制冒号前元数据内容。

    返回:
        有元数据时返回以冒号结尾的前缀；全部开关关闭时返回空字符串。
        调用方（parse_current_message_text）会在 prefix 为空时直接返回 body，不产生孤立冒号。
    """

    parts: list[str] = []
    # parts 按顺序保存冒号前的元数据片段，例如 [时间]、发送者、环境标签。

    if include_timestamp:
        # 当前消息前缀中时间缺失时写 UNKNOWN_TIME，而不是直接省略。
        # 这样模型知道"时间字段不可得"，不是维护者忘记传。
        parts.append(f"[{format_timestamp_or_unknown(timestamp)}]")

    if include_sender:
        # sender_text 是当前消息发送者，不是被引用消息发送者，也不是转发节点发送者。
        # parse_sender_display 会在 sender_id 命中 self_id 时把它标成"你"。
        sender_text = parse_sender_display(
            sender_name=sender_name,
            sender_id=sender_id,
            self_id=self_id,
            self_name=self_name,
            group_role=group_role,
        )
        # sender_text 是当前消息发送者展示文本，例如 Alice(ID:123)[管理员]。
        if include_environment:
            # 环境标签只在调用方明确要求时拼到发送者旁边，避免默认提示词过重。
            environment_text = format_environment_label(
                group_name=group_name,
                group_id=group_id,
            )
            # environment_text 是当前聊天环境标签，例如 [环境: 群名(环境ID:123)]。
            if environment_text:
                sender_text = f"{sender_text} {environment_text}"
        parts.append(sender_text)

    prefix = " ".join(part for part in parts if part).strip()
    # prefix 是过滤空片段后拼好的元数据区，不含最后冒号。
    if prefix:
        # 有任意元数据片段时，冒号紧跟在元数据后面，正文由调用方再拼一个空格。
        return f"{prefix}:"
    # 元数据区为空时返回空字符串。旧版逻辑是"有元数据才加冒号"，没有元数据就不应该
    # 产生孤立冒号。parse_current_message_text 会在 prefix 为空时直接返回 body。
    return ""


def format_environment_label(*, group_name: Any = "", group_id: Any = "") -> str:
    """格式化当前聊天环境标注。

    参数:
        group_name/group_id: 当前聊天环境名称和环境 ID。

    返回:
        形如 "[环境: 群名(环境ID:123)]" 的文本；名称和 ID 都缺失时返回空字符串。
    """

    resolved_group_name = safe_metadata_atom(clean_text(group_name), max_len=120)
    # resolved_group_name 是群/频道/会话名称，空字符串表示未知。
    resolved_group_id = safe_metadata_atom(normalize_id(group_id), max_len=80)
    # resolved_group_id 是环境 ID，不是用户 ID。
    if not resolved_group_name and not resolved_group_id:
        # 两者都缺失时不生成环境标签，避免输出无意义的 [环境: 未知群名(未知群ID)]。
        # 空字符串会让 build_current_message_prefix 跳过环境片段。
        return ""
    # 这里明确写"环境ID"，避免维护者或 LLM 把群 ID 误读成用户 ID。
    return (
        f"[环境: {resolved_group_name or UNKNOWN_GROUP_NAME}"
        f"(环境ID:{resolved_group_id or UNKNOWN_GROUP_ID})]"
    )


def append_current_message_notices(
    prefix: Any,
    notices: Iterable[Any],
) -> str:
    """把系统提示片段追加到当前消息前缀的最终冒号之前。

    本函数不会在整条用户消息里搜索冒号。它只接收由
    :func:`build_current_message_prefix` 生成的独立前缀，并且只移除该前缀末尾的一个
    ASCII 冒号，再按结构重新追加。用户正文中的任意冒号完全不参与本操作。

    当前发送者/时间都关闭但 notices 非空时，提示本身会成为系统前缀并追加冒号；
    prefix 和 notices 都为空时返回空字符串，不制造孤立冒号。
    """

    normalized_prefix = clean_text(prefix)
    # build_current_message_prefix 的约定是有系统元数据时以冒号结尾；只处理这个末尾边界。
    base_prefix = (
        normalized_prefix[:-1].rstrip()
        if normalized_prefix.endswith(":")
        else normalized_prefix
    )
    normalized_notices = [
        clean_text(notice)
        for notice in notices
        if clean_text(notice)
    ]

    parts = [part for part in (base_prefix, *normalized_notices) if part]
    if not parts:
        return ""
    return " ".join(parts) + ":"
