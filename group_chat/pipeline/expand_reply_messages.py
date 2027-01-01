"""群聊普通引用展开的兼容适配器。

实时 ``message_parsing_pipeline`` 已直接委托公共 ``current_message_orchestrator``，不会
再逐个调用本文件。这里保留给旧直接调用方和专项测试：它只展开 Reply，其他槽位仍由
调用方继续交给公共 At/Poke/Forward/剩余组件阶段，不能被理解成第二条实时解析链。
"""

from __future__ import annotations

from typing import Any

from ...common.models.config import MessageParsingConfig
from ...common.parsers.chain_renderer import render_chain_text
from ...common.parsers.current_reply_chain_expander import expand_current_reply_chain
from ...common.parsers.event_message_reader import extract_event_message_content
from ...common.parsers.platform_api import resolve_call_action
from ...common.parsers.text_segment import make_text_segment
from ...common.parsers.working_chain import build_working_chain
from ...common.utils.logging import log_detail


async def expand_reply_messages(
    event: Any,
    *,
    config: MessageParsingConfig,
    self_id: str = "",
    metadata_prefix: str = "",
    logger: Any = None,
) -> str:
    """展开当前群聊消息中的普通 Reply 引用。

    参数:
        event: AstrBot 群聊消息事件。
        config: 消息解析配置，提供引用扩展信息开关。
        self_id: AI 当前账号 ID，用于标记被引用消息是否由 AI 自己发送。
        metadata_prefix: 旧分阶段调用方已经构建好的当前消息元数据前缀。
        logger: 可选日志记录器。

    返回:
        已插入当前消息元数据前缀，并原位展开普通 Reply 后的文本。
        独立调用这个字符串包装函数时，尚未处理的组件不会被 renderer 输出；
        消息解析子管线应使用 expand_reply_message_chain 继续接后续步骤。
    """

    parse_context: dict[str, Any] = {}
    chain = await expand_reply_message_chain(
        event,
        config=config,
        self_id=self_id,
        parse_context=parse_context,
        logger=logger,
    )
    prefix = str(metadata_prefix or "").strip()
    if prefix:
        chain.insert(0, make_text_segment(f"{prefix} "))
    if not chain:
        return ""
    return render_chain_text(chain)


async def expand_reply_message_chain(
    event: Any,
    *,
    config: MessageParsingConfig,
    source_content: Any = None,
    self_id: str = "",
    parse_context: dict[str, Any] | None = None,
    logger: Any = None,
) -> list[Any]:
    """只原位展开当前工作链中的普通 Reply，并保留其他未处理组件。

    这是给消息解析子管线使用的结构化入口。普通文本和 Reply 会替换成文本槽位；
    当前主消息 At、媒体、转发等组件保持原样，供 Reply 之后的独立步骤继续处理。
    最终渲染由上层统一执行，避免某一步过早把工作链压成字符串。

    ``source_content`` 允许上层把同一份原始顶层消息同时交给 Reply 和后续 Poke
    防伪步骤；不传时保持原有行为，从 event 重新安全读取。
    """

    raw_content = (
        source_content
        if source_content is not None
        else extract_event_message_content(event)
    )
    # raw_content 优先是 AstrBot 原始 message chain。只有拿不到链时才退回纯文本，
    # 因为 Reply 组件必须依靠链结构才能被精准定位和替换。
    chain = build_working_chain(raw_content)
    # chain 是可修改的顶层浅拷贝。后续只替换 chain[index]，不改 AstrBot 原始列表。
    if not chain:
        return chain

    call_action = resolve_call_action(event=event)
    # call_action 是 Reply 只有 ID 时拉取原消息、以及引用内部 @ 查询群身份时使用的平台 API 入口。
    context = parse_context if isinstance(parse_context, dict) else {}
    # context 在本条消息的所有 Reply 展开之间共享，也可继续传给后续主消息 @ 步骤。
    self_name = _call_event_text(event, "get_self_name")
    # self_name 用于在被引用消息或引用内部 @ 命中 self_id 但缺少名称时补上机器人名称。
    result = await expand_current_reply_chain(
        chain,
        event=event,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=context,
        force_required_metadata=True,
        include_role=config.include_reply_group_role,
        include_environment_name=config.include_reply_group_name,
        include_environment_id=config.include_reply_group_id,
        forward_message_config=config.forward_message,
    )

    if result.parsed_count:
        log_detail(logger, "[ChatPlus] 当前消息 Reply 原位解析完成: count=%s", result.parsed_count)
    return result.chain


def _call_event_text(event: Any, method_name: str) -> str:
    """安全调用事件同步方法并返回字符串。"""

    try:
        method = getattr(event, method_name, None)
    except Exception:
        return ""
    # 事件对象不一定实现所有 AstrBot 方法；没有方法时返回空字符串让上层自然降级。
    if not callable(method):
        return ""
    try:
        return str(method() or "").strip()
    except Exception:
        # 事件方法异常不能让消息解析整体失败，返回空字符串表示该字段不可得。
        return ""
