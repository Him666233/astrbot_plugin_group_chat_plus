"""引用消息解析器。

Reply 组件有两种常见形态：
1. 组件里已经带了被引用消息的 chain/message/content，可以直接解析。
2. 组件里只有引用 ID，需要通过平台 get_msg 拉取原消息。

本模块先尽量解析组件自带内容，再按需调用 platform_api.fetch_message_node_by_id。
解析到的引用内容会使用 reply 专用作用域，避免把当前主消息的身份/环境误套到引用内部。

正文与元数据分别降级：内联正文优先，缺失正文再取 get_msg；发送者和环境字段按需要
从同一消息查询或成员资料补齐，最后保留已知字段并输出未知占位。已确认来自 aiocqhttp
当前顶层包装组件的接收时间会被清除并核实，不能在查询失败后重新当作历史发送时间。
全部 API 备用继续共用解析上下文、缓存、总预算和递归保护，不会无限增加重试路线。
"""

from __future__ import annotations

from typing import Any

from .component_normalizer import normalize_segment
from .forward_context import forward_bool
from .parser_runtime import build_parser_runtime
from .placeholders import (
    REPLY_UNKNOWN,
    UNKNOWN_GROUP_ID,
    UNKNOWN_GROUP_NAME,
    UNKNOWN_ID,
    UNKNOWN_USER,
)
from .platform_api import fetch_group_member_info, fetch_message_node_by_id
from .reply_chain_parser import parse_reply_inner_chain_text
from .identity_parser import (
    parse_reply_sender_identity,
    resolve_group_info,
)
from .sender_parser import (
    SenderInfo,
    normalize_role_label,
    parse_sender_context_prefix,
    resolve_sender_info,
)
from .timestamp_parser import format_timestamp_or_unknown
from .value_reader import (
    clean_text,
    first_non_empty,
    normalize_id,
    safe_metadata_atom,
    safe_int,
    same_id,
)


REPLY_NESTING_HARD_LIMIT = 10


async def _parse_reply_segment_impl(
    reply_segment: Any,
    *,
    event: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    force_required_metadata: bool = False,
    include_group_role: bool = False,
    include_group_name: bool = False,
    include_group_id: bool = False,
    include_reply_sender: bool = True,
    include_reply_timestamp: bool = True,
    verify_timestamp: bool = False,
    runtime: Any = None,
) -> str:
    """解析单个 Reply 引用消息段。

    参数:
        reply_segment: Reply 组件或平台字典消息段。
        event: 当前消息事件，仅在引用扩展配置需要环境或角色时作为兜底来源。
        self_id/self_name: AI 当前账号信息，用于识别被引用消息是否来自自己。
        call_action: 平台公开 API 调用入口；引用组件只有 ID 时会尝试 get_msg。
        parse_context: 引用/转发共享缓存和 API 次数计数。
        max_depth/depth: 嵌套解析深度控制。
        force_required_metadata: 为 True 时强制输出引用发送者名称、ID 和引用消息时间；
            默认 False，保持公共解析器旧行为，避免影响转发内部引用。
        include_group_role/include_group_name/include_group_id: 引用扩展信息开关。当前
            主消息普通引用会配合 force_required_metadata 使用；默认公共解析路径不展示这些
            当前环境扩展信息。
        include_reply_sender/include_reply_timestamp: 控制引用发送者和时间的展示；隐藏时间
            时不为了核实时间单独请求 get_msg，正文或其他已启用元数据仍可按需查询。
        verify_timestamp: 当前顶层适配器明确使用接收时间时，忽略包装时间并通过
            共享缓存和预算读取 get_msg 的原始时间；失败时保持未知时间。该标志由顶层
            展开器针对已知适配器设置，默认关闭，不重新判定普通字典里的显式历史时间。
        runtime: 父级解析运行时，提供共享上下文及转发内部的历史环境和配置。

    返回:
        引用块文本。引用内部的 @、媒体等会用 reply 专用链路原位解析。
    """

    if runtime is not None:
        # 父 runtime 负责让 Forward -> Reply -> Forward 一直继承同一套历史环境和配置；
        # 已显式传入的参数仍保持优先级，只补齐缺失的共享字段。
        self_id = self_id or getattr(runtime, "self_id", "")
        self_name = self_name or getattr(runtime, "self_name", "")
        call_action = call_action or getattr(runtime, "call_action", None)
        if not isinstance(parse_context, dict):
            parse_context = getattr(runtime, "parse_context", None)
    effective_max_depth = _clamp_reply_max_depth(max_depth)
    current_depth = max(safe_int(depth), 0)
    if current_depth > effective_max_depth:
        # Reply 和 Forward 一样属于可嵌套组件；超过限制时返回明确占位，不能继续递归。
        return "[引用 >>> (嵌套层级过深，已省略详细内容)]\n"

    _, data = normalize_segment(reply_segment)
    # data 是 Reply 组件归一化后的字段来源，后面所有 sender/time/content/id 都从这里优先取。
    reply_id = normalize_id(first_non_empty(data, ("id", "message_id", "seq")))
    # reply_id 是被引用消息的 ID。seq 是部分平台引用消息使用的字段名。
    # reply_id 为空时，只能解析组件内联内容，不能再调用 get_msg。
    # 先从 Reply 组件自身读取发送者/时间。若后续 get_msg 成功，会用更完整的数据补齐。
    sender_info = _resolve_reply_sender_info(data, self_id=self_id)
    # sender_info 是当前能从 Reply 组件里读到的“被引用消息发送者”。
    # 它可能不完整，所以后面 fetched_node 成功时会尝试替换。
    reply_timestamp = safe_int(first_non_empty(data, ("time", "timestamp", "date")))
    # 先读取候选时间，尚不能仅凭字段存在就认定它是历史发送时间；顶层调用方可能已知
    # 该包装值实际上是适配器接收时刻，需要下面的核实分支把它作废。
    verify_timestamp = verify_timestamp and include_reply_timestamp
    if verify_timestamp:
        # 只有仍显示时间时才核实，避免用户关闭时间后因这一项额外查询。清零发生在
        # 获取原消息之前：查询失败、预算耗尽或正文已有值时都不能把接收时间恢复回来。
        reply_timestamp = 0

    group_name, group_id = await _resolve_reply_group_info(
        reply_data=data,
        fetched_node=None,
        event=event,
        call_action=call_action,
        self_id=self_id,
        parse_context=parse_context,
        need_group_name=include_group_name,
        need_group_id=include_group_id,
        need_group_role=include_group_role,
        need_member_lookup=True,
    )
    # group_name/group_id 先尝试从 Reply 组件自身和当前 event 解析。
    # 这里发生在解析内联引用内容之前，是因为引用内容内部可能马上遇到 @ 槽位，
    # 名称补齐和身份查询都必须提前知道“被引用消息对应的环境 ID”。

    fetched_node: dict[str, Any] | None = None
    # fetch_missing_content 同时约束 Forward 本体和 Forward 内 ID-only Reply；关闭后零 get_msg。
    allow_fetch_missing = not (
        runtime is not None
        and bool(getattr(runtime, "inside_forward", False))
        and not forward_bool(getattr(runtime, "forward_message_config", None), "fetch_missing_content")
    )
    should_fetch_node = allow_fetch_missing and bool(
        reply_id
        and (
            verify_timestamp
            or not _has_reply_content_hint(data)
            or (
                force_required_metadata
                and (
                    not sender_info.name
                    or not sender_info.user_id
                    or (include_reply_timestamp and reply_timestamp <= 0)
                )
            )
            or (include_group_role and not group_id)
            or (include_group_name and not group_name)
            or (include_group_id and not group_id)
        )
    )
    # 时间核实、缺正文和已启用元数据的缺字段共用这一次 get_msg 路线。不能为每个
    # 缺字段各建一个请求；后续正文再尝试时仍必须复用相同 parse_context 中的缓存。
    if should_fetch_node:
        # 引用有内联正文但基础元数据不完整时也尝试 get_msg，避免只能输出未知名称/ID/时间。
        fetched_node = await fetch_message_node_by_id(
            call_action,
            reply_id,
            parse_context=parse_context,
            self_id=self_id,
        )
        if fetched_node is not None:
            fetched_sender = _resolve_reply_sender_info(
                fetched_node,
                self_id=self_id,
            )
            sender_info = _merge_sender_info(
                sender_info,
                fetched_sender,
                self_id=self_id,
            )
            # 普通组件的显式时间已有值时保留；启用核实的包装时间此前已清零，因此
            # 会接收 get_msg 的原消息时间。API 同样缺失时间时保持 0，最终展示未知时间。
            reply_timestamp = reply_timestamp or safe_int(
                first_non_empty(fetched_node, ("time", "timestamp", "date"))
            )
            group_name, group_id = await _resolve_reply_group_info(
                reply_data=data,
                fetched_node=fetched_node,
                event=event,
                call_action=call_action,
                self_id=self_id,
                parse_context=parse_context,
                need_group_name=include_group_name,
                need_group_id=include_group_id,
                need_group_role=include_group_role,
                need_member_lookup=True,
            )

    if runtime is not None and bool(getattr(runtime, "inside_forward", False)):
        # Reply 自身字段/get_msg 优先；只有仍缺失时才继承同一个历史转发节点的环境。
        # 这不是当前外层聊天群，而是节点已经解析出的历史环境边界。
        group_name = group_name or clean_text(getattr(runtime, "forward_environment_name", ""))
        group_id = group_id or normalize_id(getattr(runtime, "forward_environment_id", ""))
        forward_config = getattr(runtime, "forward_message_config", None)
        need_notice_sender_role = forward_bool(forward_config, "include_poke_group_role")
        if sender_info.user_id and group_id and (
            not sender_info.name
            or ((include_group_role or need_notice_sender_role) and not sender_info.group_role)
        ):
            reply_member_info = await fetch_group_member_info(
                call_action,
                group_id=group_id,
                user_id=sender_info.user_id,
                self_id=self_id,
                parse_context=parse_context,
            )
            if isinstance(reply_member_info, dict):
                enriched_name = sender_info.name or clean_text(
                    first_non_empty(
                        reply_member_info,
                        ("card", "nickname", "name", "display_name", "nick"),
                    )
                )
                enriched_role = sender_info.group_role
                if include_group_role or need_notice_sender_role:
                    enriched_role = enriched_role or normalize_role_label(
                        reply_member_info.get("role")
                    )
                sender_info = resolve_sender_info(
                    sender_name=enriched_name,
                    sender_id=sender_info.user_id,
                    data={"group_role": enriched_role},
                    self_id=self_id,
                )
    reply_content_runtime = _build_forward_reply_runtime(
        runtime,
        sender_info=sender_info,
        group_name=group_name,
        group_id=group_id,
        depth=current_depth,
    )

    # 第一优先级仍是 Reply 组件内联正文；前面只是在必要时先用 get_msg 补齐元数据。
    forward_notices: list[str] = []
    message_content = await _extract_reply_content(
        data,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=effective_max_depth,
        depth=current_depth,
        include_at_group_role=include_group_role,
        at_group_id=group_id,
        parent_runtime=reply_content_runtime,
        forward_notice_sink=forward_notices,
    )

    if allow_fetch_missing and not message_content and reply_id and fetched_node is None:
        # 内联内容实际不可用时再进入按 ID 获取路线，而不是立即丢弃整块引用。若上面
        # 已经查询失败，message_cache 中的 None 也会命中，所以这里不会重复耗费额度。
        fetched_node = await fetch_message_node_by_id(
            call_action,
            reply_id,
            parse_context=parse_context,
            self_id=self_id,
        )
        if fetched_node is not None:
            fetched_sender = _resolve_reply_sender_info(
                fetched_node,
                self_id=self_id,
            )
            sender_info = _merge_sender_info(
                sender_info,
                fetched_sender,
                self_id=self_id,
            )
            reply_timestamp = reply_timestamp or safe_int(
                first_non_empty(fetched_node, ("time", "timestamp", "date"))
            )
            group_name, group_id = await _resolve_reply_group_info(
                reply_data=data,
                fetched_node=fetched_node,
                event=event,
                call_action=call_action,
                self_id=self_id,
                parse_context=parse_context,
                need_group_name=include_group_name,
                need_group_id=include_group_id,
                need_group_role=include_group_role,
                need_member_lookup=True,
            )

    if runtime is not None and bool(getattr(runtime, "inside_forward", False)):
        group_name = group_name or clean_text(getattr(runtime, "forward_environment_name", ""))
        group_id = group_id or normalize_id(getattr(runtime, "forward_environment_id", ""))

    if not message_content and fetched_node is not None:
        reply_content_runtime = _build_forward_reply_runtime(
            runtime,
            sender_info=sender_info,
            group_name=group_name,
            group_id=group_id,
            depth=current_depth,
        )
        message_content = await _parse_reply_segments(
            fetched_node.get("message"),
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            max_depth=effective_max_depth,
            depth=current_depth + 1,
            include_at_group_role=include_group_role,
            at_group_id=group_id,
            parent_runtime=reply_content_runtime,
            forward_notice_sink=forward_notices,
        )

    sender_member_info: dict[str, Any] | None = None
    needs_sender_name = not sender_info.name
    needs_sender_role = include_group_role and not sender_info.group_role
    if sender_info.user_id and group_id and (needs_sender_name or needs_sender_role):
        # get_msg 仍未补齐名称时，用群成员信息作最后一层名称回退；角色也复用同一次查询。
        sender_member_info = await fetch_group_member_info(
            call_action,
            group_id=group_id,
            user_id=sender_info.user_id,
            self_id=self_id,
            parse_context=parse_context,
        )

    if needs_sender_name and isinstance(sender_member_info, dict):
        member_name = clean_text(
            first_non_empty(
                sender_member_info,
                ("card", "nickname", "name", "display_name", "nick"),
            )
        )
        if member_name:
            sender_info = resolve_sender_info(
                sender_name=member_name,
                sender_id=sender_info.user_id,
                data={"group_role": sender_info.group_role},
                self_id=self_id,
            )

    group_role = sender_info.group_role if include_group_role else ""
    # group_role 是被引用消息原发送者的群身份。配置未开启时保持空字符串，不展示身份标签。
    if include_group_role and not group_role and isinstance(sender_member_info, dict):
        group_role = normalize_role_label(sender_member_info.get("role"))

    return build_reply_text(
        sender_name=sender_info.name,
        sender_id=sender_info.user_id,
        timestamp=reply_timestamp,
        message_content=message_content,
        reply_id=reply_id,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
        force_required_metadata=force_required_metadata,
        include_group_name=include_group_name,
        include_group_id=include_group_id,
        include_reply_sender=include_reply_sender,
        include_reply_timestamp=include_reply_timestamp,
        system_notices=forward_notices,
    )


async def parse_reply_segment(
    reply_segment: Any,
    *,
    event: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    force_required_metadata: bool = False,
    include_group_role: bool = False,
    include_group_name: bool = False,
    include_group_id: bool = False,
    include_reply_sender: bool = True,
    include_reply_timestamp: bool = True,
    verify_timestamp: bool = False,
    runtime: Any = None,
) -> str:
    """公共 Reply 入口，为正在递归展开的消息 ID 提供账号隔离的循环保护。

    active_message_ids 只记录当前调用栈中的 ``(机器人账号, 引用消息 ID)``，与保存查询
    结果的 message_cache 分工不同：前者阻断 A 引用 B 再引用 A，后者复用取数结果。
    成功或异常退出都在 finally 移除当前标记，使后续相邻槽位引用同一消息时仍可正常
    解析。无法读取引用 ID 时保留深度限制作为另一层约束，不构造虚假的循环键。
    """

    resolved_self_id = self_id or (getattr(runtime, "self_id", "") if runtime else "")
    context = parse_context
    if not isinstance(context, dict) and runtime is not None:
        context = getattr(runtime, "parse_context", None)
    if not isinstance(context, dict):
        context = {}
    active_ids = context.setdefault("active_message_ids", set())
    if not isinstance(active_ids, set):
        active_ids = set()
        context["active_message_ids"] = active_ids
    try:
        _, data = normalize_segment(reply_segment)
        reply_id = normalize_id(first_non_empty(data, ("id", "message_id", "seq")))
    except Exception:
        reply_id = ""
    active_key = (normalize_id(resolved_self_id), reply_id)
    if reply_id and active_key in active_ids:
        # 只有同一账号下仍在展开的同一 ID 才构成循环；另一账号的相同平台 ID 不冲突。
        return "[引用 >>> (检测到循环引用，已停止展开)]\n"
    if reply_id:
        active_ids.add(active_key)
    try:
        return await _parse_reply_segment_impl(
            reply_segment,
            event=event,
            self_id=resolved_self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=context,
            max_depth=max_depth,
            depth=depth,
            force_required_metadata=force_required_metadata,
            include_group_role=include_group_role,
            include_group_name=include_group_name,
            include_group_id=include_group_id,
            include_reply_sender=include_reply_sender,
            include_reply_timestamp=include_reply_timestamp,
            verify_timestamp=verify_timestamp,
            runtime=runtime,
        )
    finally:
        if reply_id:
            # 不论正文、平台调用还是渲染发生异常，都释放本层标记，避免同一消息后续
            # 正常出现时被误判为循环。异常本身仍交由当前槽位或链级兜底处理。
            active_ids.discard(active_key)


def _build_forward_reply_runtime(
    runtime: Any,
    *,
    sender_info: SenderInfo,
    group_name: Any,
    group_id: Any,
    depth: int,
) -> Any:
    """为 Forward 内 Reply 创建被引用消息自己的发送者/环境帧。"""

    if runtime is None or not bool(getattr(runtime, "inside_forward", False)):
        return runtime
    return runtime.for_forward_frame(
        scope="reply",
        depth=depth,
        sender_name=sender_info.name,
        sender_id=sender_info.user_id,
        sender_role=sender_info.group_role,
        environment_name=group_name,
        environment_id=group_id,
    )


def _resolve_reply_sender_info(
    data: dict[str, Any],
    *,
    self_id: Any = "",
) -> SenderInfo:
    """只从 Reply 明确的发送者字段解析身份，绝不把消息 ID 当成用户 ID。"""

    source = data if isinstance(data, dict) else {}
    nested_sender = source.get("sender")
    nested = nested_sender if isinstance(nested_sender, dict) else {}

    sender_name = first_non_empty(
        source,
        ("sender_nickname", "sender_name", "nickname", "card", "name"),
    )
    if not sender_name:
        sender_name = first_non_empty(
            nested,
            ("nickname", "card", "name", "sender_nickname", "sender_name"),
        )

    sender_id = _first_valid_reply_sender_id(
        source,
        ("sender_id", "user_id", "uin", "qq"),
    )
    if not sender_id:
        sender_id = _first_valid_reply_sender_id(
            nested,
            ("user_id", "uin", "id", "qq"),
        )

    group_role = first_non_empty(source, ("group_role", "role"))
    if not group_role:
        group_role = first_non_empty(nested, ("role", "group_role"))

    return resolve_sender_info(
        sender_name=sender_name,
        sender_id=sender_id,
        data={"group_role": group_role},
        self_id=self_id,
    )


def _first_valid_reply_sender_id(
    data: dict[str, Any],
    keys: tuple[str, ...],
) -> str:
    """读取 Reply 发送者 ID，并把 AstrBot 的默认 0 当作缺失值。"""

    for key in keys:
        if key not in data:
            continue
        candidate = normalize_id(data.get(key))
        if candidate and candidate != "0":
            return candidate
    return ""


def _merge_sender_info(
    primary: SenderInfo,
    fallback: SenderInfo,
    *,
    self_id: Any = "",
) -> SenderInfo:
    """用 get_msg 结果补齐 Reply 组件缺失的发送者字段，不覆盖已有可靠值。"""

    return resolve_sender_info(
        sender_name=primary.name or fallback.name,
        sender_id=primary.user_id or fallback.user_id,
        data={"group_role": primary.group_role or fallback.group_role},
        self_id=self_id,
    )


def _has_reply_content_hint(data: dict[str, Any]) -> bool:
    """判断 Reply 组件是否看起来携带可用的内联正文。"""

    for key in (
        "chain",
        "message",
        "content",
        "origin",
        "message_str",
        "text",
        "raw_message",
    ):
        value = data.get(key)
        if isinstance(value, str):
            normalized = value.strip()
            # 平台/旧链路有时只内联了引用或 Forward 占位。它不是实际正文，仍应继续 get_msg。
            if normalized and not _is_placeholder_only_reply_content(normalized):
                return True
            continue
        if value:
            return True
    return False


def _is_placeholder_only_reply_content(value: Any) -> bool:
    """识别不能替代真实引用正文的占位字符串。"""

    text = " ".join(str(value or "").strip().lower().split())
    if not text:
        return True
    if "无法获取引用内容" in text:
        return True
    compact = text.replace(" ", "")
    return compact in {
        REPLY_UNKNOWN.strip().lower().replace(" ", ""),
        "[forwardmessage]",
        "[forward]",
        "[转发消息]",
        "[合并转发]",
    }


def _clamp_reply_max_depth(max_depth: Any) -> int:
    """把 Reply 最大嵌套深度限制在安全范围。"""

    requested_depth = max(safe_int(max_depth, 3), 0)
    return min(requested_depth, REPLY_NESTING_HARD_LIMIT)


def build_reply_text(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = 0,
    message_content: Any = "",
    reply_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    force_required_metadata: bool = False,
    include_group_name: bool = False,
    include_group_id: bool = False,
    include_reply_sender: bool = True,
    include_reply_timestamp: bool = True,
    system_notices: list[str] | None = None,
) -> str:
    """构建引用消息最终文本块。

    参数:
        sender_name/sender_id: 被引用消息原发送者。
        timestamp: 被引用消息自己的发送时间戳，不是当前消息时间。
        message_content: 已解析好的被引用消息正文。
        reply_id: 引用消息 ID；内容缺失时会放进兜底提示。
        self_id/self_name: 用于把被引用发送者识别为 AI 自己。
        group_role: 可选的被引用发送者群身份标签。
        group_name/group_id: 可选的被引用消息对应环境。
        force_required_metadata: 为 True 时强制输出名称、ID 和时间的未知占位。
        include_group_name/include_group_id: 是否展示环境名称和环境 ID。

    返回:
        形如 “[引用 >>> 时间 发送者: 内容]” 的文本；内容缺失时返回明确占位。
    """

    content = str(message_content or "").strip()
    # content 是最终准备展示的引用正文。strip 是为了清掉链路渲染产生的首尾换行。
    resolved_notices = [str(item).strip() for item in (system_notices or []) if str(item).strip()]
    if not force_required_metadata and not resolved_notices:
        # 公共解析器默认保持旧格式：信息缺失时不强制补未知占位，也不附加当前环境扩展信息。
        # 这样转发节点内部、单段解析测试等旧调用不会被“当前主消息普通引用”的新规则污染。
        return _build_legacy_reply_text(
            sender_name=sender_name,
            sender_id=sender_id,
            timestamp=timestamp,
            message_content=content,
            reply_id=reply_id,
            self_id=self_id,
            self_name=self_name,
            group_role=group_role,
        )

    sender_context = _build_reply_context_prefix(
        sender_name=sender_name,
        sender_id=sender_id,
        timestamp=timestamp,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
        include_group_name=include_group_name,
        include_group_id=include_group_id,
        include_reply_sender=include_reply_sender,
        include_reply_timestamp=include_reply_timestamp,
        system_notices=resolved_notices,
    )
    # sender_context 是“[时间] 发送者(ID):”形式的强制基础前缀。
    # 被引用消息发送者名称/ID和时间戳是被动解析的基础信息，缺失时使用未知占位。

    if content:
        if sender_context:
            return f"[引用 >>> {sender_context} {content}]\n"
        return f"[引用 >>> {content}]\n"

    missing = "(无法获取引用内容)"
    # missing 是内容缺失时的默认提示。后面如果有 reply_id，会把 ID 加进去方便排查。
    resolved_reply_id = normalize_id(reply_id)
    if resolved_reply_id:
        # 内容缺失但 ID 存在时，把 ID 写进占位，方便维护者排查 API 拉取失败。
        missing = f"(无法获取引用内容, ID:{resolved_reply_id})"
    if sender_context:
        return f"[引用 >>> {sender_context} {missing}]\n"
    return f"[引用 >>> {missing}]\n"


def _build_legacy_reply_text(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = 0,
    message_content: Any = "",
    reply_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """构建公共 Reply 解析器的旧格式输出。

    该路径用于转发节点内部等公共解析场景，不强制补未知占位，也不附加当前聊天环境。
    当前主消息的普通 Reply 展开会显式打开 force_required_metadata 使用新格式。
    """

    content = str(message_content or "").strip()
    # content 是旧格式路径下的引用正文；这里再次 strip，保证调用方传入已 strip 或未 strip 都稳定。
    resolved_sender_id = normalize_id(sender_id)
    # resolved_sender_id 用于旧格式身份展示和 self_id 比较；空字符串表示没有可靠发送者 ID。
    sender_part = ""
    if sender_name or resolved_sender_id:
        # 只有能读到名称或 ID 时才构造发送者短身份，否则旧格式会退化为只输出正文或未知引用占位。
        sender_part = parse_reply_sender_identity(
            sender_name=sender_name,
            sender_id=resolved_sender_id,
            self_id=self_id,
            self_name=self_name,
            group_role=group_role,
        )
    sender_context = parse_sender_context_prefix(
        # sender_context 是旧格式 “[时间] 发送者:” 前缀。它不会强制输出未知 ID，
        # 保持旧公共解析行为。
        sender_name=sender_name,
        sender_id=resolved_sender_id,
        timestamp=timestamp,
        self_id=self_id,
        self_name=self_name,
        group_role=group_role,
        include_sender=bool(sender_part),
        include_timestamp=True,
    )

    if content:
        # 旧格式按信息完整程度逐级降级：有上下文前缀优先，其次只有发送者，最后只有正文。
        if sender_context:
            return f"[引用 >>> {sender_context} {content}]\n"
        if sender_part:
            return f"[引用 >>> {sender_part}: {content}]\n"
        return f"[引用 >>> {content}]\n"

    missing = "(无法获取引用内容)"
    # missing 是旧格式内容缺失兜底。下面会尽量附加 reply_id 方便排查平台 API 失败。
    resolved_reply_id = normalize_id(reply_id)
    if resolved_reply_id:
        missing = f"(无法获取引用内容, ID:{resolved_reply_id})"
    if sender_context:
        return f"[引用 >>> {sender_context} {missing}]\n"
    if sender_part:
        return f"[引用 >>> {sender_part}: {missing}]\n"
    if resolved_reply_id:
        return f"[引用 >>> {missing}]\n"
    return REPLY_UNKNOWN


def _build_reply_context_prefix(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = 0,
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    include_group_name: bool = False,
    include_group_id: bool = False,
    include_reply_sender: bool = True,
    include_reply_timestamp: bool = True,
    system_notices: list[str] | None = None,
) -> str:
    """构建引用消息强制基础前缀。

    引用消息的发送者名称、发送者 ID 和被引用消息时间是被动解析基础信息。字段缺失时
    使用未知占位，而不是省略；群身份、群名称和群环境 ID 只在配置开启时展示。
    """

    time_text = format_timestamp_or_unknown(timestamp)
    # time_text 使用未知时间占位，避免引用消息缺时间时静默消失。
    sender_text = ""
    if include_reply_sender:
        sender_text = _format_required_reply_sender(
            sender_name=sender_name,
            sender_id=sender_id,
            self_id=self_id,
            self_name=self_name,
            group_role=group_role,
        )
    elif group_role:
        # 即使调用方隐藏发送者，单独开启身份时仍保留一个明确、不冒充发送者名称的标签。
        role_atom = safe_metadata_atom(normalize_role_label(group_role))
        if role_atom:
            sender_text = f"[引用发送者身份:{role_atom}]"
    environment_text = _format_reply_environment_label(
        group_name=group_name,
        group_id=group_id,
        include_group_name=include_group_name,
        include_group_id=include_group_id,
    )
    parts: list[str] = []
    if include_reply_timestamp:
        parts.append(f"[{time_text}]")
    if sender_text:
        parts.append(sender_text)
    if environment_text:
        # environment_text 只受 include_group_name/include_group_id 控制；不开时不写环境噪音。
        parts.append(environment_text)
    # Forward 内引用正文产生的历史说明保持结构化，统一放在引用自己的结构冒号左侧。
    parts.extend(str(item).strip() for item in (system_notices or []) if str(item).strip())
    prefix = " ".join(parts).strip()
    return f"{prefix}:" if prefix else ""


def _format_required_reply_sender(
    *,
    sender_name: Any = "",
    sender_id: Any = "",
    self_id: Any = "",
    self_name: Any = "",
    group_role: Any = "",
) -> str:
    """格式化引用发送者，强制展示名称和 ID。"""

    raw_user_id = normalize_id(sender_id)
    # user_id 是被引用消息原发送者用户 ID；缺失时下面会写未知 ID 占位。
    is_self = same_id(raw_user_id, self_id)
    # is_self 命中时在名称后追加“(你)”，让 AI 能识别被引用消息由自己发送。
    name = safe_metadata_atom(clean_text(sender_name))
    if is_self and not name:
        name = safe_metadata_atom(clean_text(self_name))
    user_id = safe_metadata_atom(raw_user_id)
    if name and user_id and name == user_id:
        name = ""

    display_name = name or UNKNOWN_USER
    # display_name 缺失时写 UNKNOWN_USER，确保强制基础信息里不会出现空发送者。
    if is_self:
        display_name = f"{display_name}(你)"
        # “(你)”用于告诉 AI 被引用消息发送者就是当前账号自身。
    sender_text = f"{display_name}(ID:{user_id or UNKNOWN_ID})"
    # 强制格式要求 ID 一定展示；没有可靠 ID 时明确写未知 ID，而不是省略。

    role = safe_metadata_atom(normalize_role_label(group_role))
    # role 为空表示配置关闭、平台不可得或查询失败；非空时才追加身份标签。
    if role:
        sender_text = f"{sender_text}[{role}]"
    return sender_text


def _format_reply_environment_label(
    *,
    group_name: Any = "",
    group_id: Any = "",
    include_group_name: bool = False,
    include_group_id: bool = False,
) -> str:
    """格式化引用消息对应的聊天环境标签。"""

    if not include_group_name and not include_group_id:
        # 两个环境开关都关闭时不生成环境标签，引用前缀只保留基础发送者和时间。
        return ""

    resolved_group_name = safe_metadata_atom(clean_text(group_name))
    # resolved_group_name 是被引用消息对应的环境名称，不是用户昵称。
    resolved_group_id = safe_metadata_atom(normalize_id(group_id))
    # resolved_group_id 是环境 ID，不是用户 ID。
    if include_group_name and include_group_id:
        # 两个开关都开时使用完整环境标签，明确标注环境ID。
        return (
            f"[环境: {resolved_group_name or UNKNOWN_GROUP_NAME}"
            f"(环境ID:{resolved_group_id or UNKNOWN_GROUP_ID})]"
        )
    if include_group_name:
        # 只开群名时不强制输出群 ID，避免用户明确关闭 ID 后仍泄出环境 ID。
        return f"[环境: {resolved_group_name or UNKNOWN_GROUP_NAME}]"
    # 只开群 ID 时不输出群名；仍明确写“环境ID”防止和用户 ID 混淆。
    return f"[环境: 环境ID:{resolved_group_id or UNKNOWN_GROUP_ID}]"


async def _resolve_reply_group_info(
    *,
    reply_data: dict[str, Any],
    fetched_node: dict[str, Any] | None,
    event: Any,
    need_group_name: bool,
    need_group_id: bool,
    need_group_role: bool,
    need_member_lookup: bool = False,
    call_action: Any = None,
    self_id: Any = "",
    parse_context: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """解析被引用消息对应的环境名称和环境 ID，按字段保留可靠的历史信息。

    优先读 reply_data，再读 fetched_node；普通顶层引用缺少环境 ID 时才借用 event 的
    当前群 ID。只有 need_group_name 开启且名字缺失时才请求群资料；单纯显示群 ID
    或为内部 At 查询成员名称准备 ID，不应因此额外获取群名。
    call_action、self_id、parse_context 原样交给群资料获取层，保证账号路由、失败缓存
    和共享预算一致；显式历史群 ID 与当前群不同的检查由 resolve_group_info 负责。
    """

    if (
        not need_group_name
        and not need_group_id
        and not need_group_role
        and not need_member_lookup
    ):
        # 引用扩展和 @ 成员名称查询都不需要群环境时，直接返回空，避免额外读取 event/get_group。
        return "", ""

    group_name = _extract_group_name(reply_data, fetched_node)
    # group_name 优先来自 Reply 组件或 get_msg 原消息节点，显式原消息信息比当前 event 更可靠。
    group_id = _extract_group_id(reply_data, fetched_node)
    # group_id 同样优先来自原消息字段；拿不到时才考虑当前消息事件。
    if event is None:
        # 没有 event 时无法兜底当前群信息，返回已解析到的字段。
        return group_name, group_id

    if not group_id:
        # 普通引用通常发生在当前环境；当 Reply/API 不带 group_id 时，用当前 event 环境 ID 兜底。
        group_id = _call_event_text(event, "get_group_id")

    if need_group_name and not group_name:
        # 只有配置需要且当前缺少群名时才补齐；与正文、成员查询共享 API 缓存和预算。
        # 把已知历史 group_id 显式传入，群资料层就能拒绝误用当前群名称的备用来源。
        group_info = await resolve_group_info(
            event=event,
            group_id=group_id,
            include_group_info=True,
            call_action=call_action,
            self_id=self_id,
            parse_context=parse_context,
        )
        group_name = group_info.group_name
        group_id = group_id or group_info.group_id

    return group_name, group_id


def _extract_group_name(*sources: Any) -> str:
    """从 Reply 数据或 get_msg 节点里提取环境名称。"""

    for source in sources:
        # sources 按优先级传入 Reply data、fetched_node；越靠前越接近原组件显式字段。
        if not isinstance(source, dict):
            # 非 dict 来源没有可按字段读取的群信息，跳过即可。
            continue
        group = source.get("group")
        if isinstance(group, dict):
            # 某些平台把群信息包在 group 子对象里。
            name = clean_text(
                first_non_empty(group, ("group_name", "name", "group_title", "title"))
            )
            if name:
                return name
        name = clean_text(first_non_empty(source, ("group_name", "group_title")))
        # 平铺字段是另一种常见平台返回形态。
        if name:
            return name
    return ""


def _extract_group_id(*sources: Any) -> str:
    """从 Reply 数据或 get_msg 节点里提取环境 ID。"""

    for source in sources:
        # 和群名一样，按 Reply data -> fetched_node 的优先级尝试。
        if not isinstance(source, dict):
            continue
        group = source.get("group")
        if isinstance(group, dict):
            # group 子对象可能用 group_id/id/guild_id/channel_id 表示环境 ID。
            group_id = normalize_id(
                first_non_empty(group, ("group_id", "id", "guild_id", "channel_id"))
            )
            if group_id:
                return group_id
        elif group is not None:
            # 少数平台可能直接把 group 字段填成群 ID，而不是对象。
            group_id = normalize_id(group)
            if group_id:
                return group_id
        group_id = normalize_id(
            # 平铺字段兜底，兼容群、频道、子频道等不同环境命名。
            first_non_empty(source, ("group_id", "guild_id", "channel_id"))
        )
        if group_id:
            return group_id
    return ""


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用当前事件上的同步取值方法。"""

    try:
        method = getattr(event, method_name, None)
    except Exception:
        # 动态事件代理可能在读取属性阶段就抛错；按字段缺失返回空字符串。
        return ""
    if not callable(method):
        return ""
    try:
        return clean_text(method())
    except Exception:
        return ""


async def _extract_reply_content(
    data: dict[str, Any],
    *,
    self_id: Any,
    self_name: Any,
    call_action: Any,
    parse_context: dict[str, Any] | None,
    max_depth: int,
    depth: int,
    include_at_group_role: bool,
    at_group_id: Any,
    parent_runtime: Any = None,
    forward_notice_sink: list[str] | None = None,
) -> str:
    """从 Reply 数据中提取并解析被引用内容。

    参数:
        data: Reply 组件归一化后的数据字典。
        self_id/self_name/call_action/parse_context/max_depth/depth: 传给引用内部解析链路。
        include_at_group_role/at_group_id: 引用内部 @ 目标身份解析上下文。

    返回:
        优先解析 chain/message/content/origin 字段；没有链路时返回 message_str/text/raw_message。
    """

    for key in ("chain", "message", "content", "origin"):
        # 这些字段按优先级表示“Reply 组件里直接带着的被引用内容”。
        # 命中任何一个并解析出内容后，就不需要再看后面的字段。
        raw_content = data.get(key)
        if raw_content is None:
            # None 表示该字段不存在或没有内容，继续看下一个候选字段。
            continue
        if isinstance(raw_content, str) and _is_placeholder_only_reply_content(raw_content):
            # 仅含平台 Forward/引用占位不算正文；继续寻找其他内联字段或走 get_msg。
            continue
        # chain/message/content/origin 可能是列表、dict 或 JSON 字符串，统一交给内部链路解析。
        parsed = await _parse_reply_segments(
            raw_content,
            self_id=self_id,
            self_name=self_name,
            call_action=call_action,
            parse_context=parse_context,
            max_depth=max_depth,
            depth=depth + 1,
            include_at_group_role=include_at_group_role,
            at_group_id=at_group_id,
            parent_runtime=parent_runtime,
            forward_notice_sink=forward_notice_sink,
        )
        if parsed:
            return parsed
        if isinstance(raw_content, str) and raw_content.strip():
            # 如果它是普通字符串但无法按消息链解析，至少保留原文本。
            return raw_content.strip()

    # 某些 Reply 组件只携带 message_str/text/raw_message，不能分解组件，但可以作为引用正文。
    message_str = first_non_empty(data, ("message_str", "text", "raw_message"))
    # message_str/text/raw_message 是纯文本兜底字段，不能保留组件结构，但好过完全丢失引用正文。
    if message_str and not _is_placeholder_only_reply_content(message_str):
        return str(message_str).strip()
    return ""


async def _parse_reply_segments(
    raw_content: Any,
    *,
    self_id: Any,
    self_name: Any,
    call_action: Any,
    parse_context: dict[str, Any] | None,
    max_depth: int,
    depth: int,
    include_at_group_role: bool,
    at_group_id: Any,
    parent_runtime: Any = None,
    forward_notice_sink: list[str] | None = None,
) -> str:
    """使用引用内部专用作用域解析一段被引用消息内容。

    参数:
        raw_content: 被引用消息里的原始内容或消息链。
        self_id/self_name/call_action/parse_context/max_depth/depth: 解析运行时参数。
        include_at_group_role/at_group_id: 引用内部 @ 目标身份解析上下文。

    返回:
        被引用内容正文；其中组件按引用内部原位置展开。
    """

    if parent_runtime is not None and bool(getattr(parent_runtime, "inside_forward", False)):
        # Forward 内引用继续使用节点自己的历史环境，并让 At/Poke/嵌套 Forward 走同一套
        # 结构化链路。该链路产生的 notices 会被上层拼到引用自身结构冒号左侧。
        from .forward_chain_parser import parse_forward_node_chain_result
        from .forward_models import ForwardNodeMetadata
        from .parser_runtime import SCOPE_REPLY

        runtime = parent_runtime.for_forward_frame(scope=SCOPE_REPLY, depth=depth)
        metadata = ForwardNodeMetadata(
            sender_name=getattr(runtime, "forward_sender_name", ""),
            sender_id=getattr(runtime, "forward_sender_id", ""),
            sender_role=getattr(runtime, "forward_sender_role", ""),
            environment_name=getattr(runtime, "forward_environment_name", ""),
            environment_id=getattr(runtime, "forward_environment_id", ""),
        )
        parsed = await parse_forward_node_chain_result(raw_content, runtime, metadata=metadata)
        if (
            isinstance(forward_notice_sink, list)
            and forward_bool(getattr(runtime, "forward_message_config", None), "include_node_system_notices")
        ):
            forward_notice_sink.extend(notice.text for notice in parsed.notices if notice.text)
        return parsed.body

    runtime = build_parser_runtime(
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth,
        reply_at_group_id=at_group_id,
        include_reply_at_group_role=include_at_group_role,
        forward_message_config=(
            getattr(parent_runtime, "forward_message_config", None)
            if parent_runtime is not None
            else None
        ),
    )
    # runtime 不传 event/bot，是因为引用内部不应读取当前主消息事件的发送者环境。
    # 它只需要 self_id/self_name、API 入口、共享缓存和嵌套深度。
    # 引用内部使用 reply chain parser，作用域会被切换为 SCOPE_REPLY。
    return await parse_reply_inner_chain_text(raw_content, runtime)
