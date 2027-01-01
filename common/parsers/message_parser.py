"""消息链解析器。

这是解析层面向外部调用的主入口，负责把"任意消息内容"变成可放进提示词的文本。
它保留正文解析与旧字符串入口两类稳定 API：
    1. build_parser_runtime + current_chain_parser 负责只解析正文组件。
    2. parse_current_message_text 保持原调用方式，但完整消息阶段顺序统一委托给
       current_message_orchestrator，避免公共入口与聊天入口重复编排或争抢不同 API 额度。

如果后续管线需要解析一条当前收到的完整消息，优先调用 parse_current_message_text；
如果只需要正文组件展开，则调用 parse_message_text / parse_message_segments。
"""

from __future__ import annotations

from typing import Any

from ..models.config import ForwardMessageParsingConfig
from ..models.current_message import CurrentMessageParsingOptions
from .chain_renderer import render_chain_text
from .current_chain_parser import (
    parse_current_chain_in_place,
    parse_current_chain_text,
)
from .current_message_orchestrator import parse_current_message
from .parser_runtime import build_parser_runtime


async def parse_message_segments(
    segments: Any,
    *,
    event: Any = None,
    bot: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    current_at_environment_id: Any = "",
    include_current_at_role: bool = False,
    force_current_reply_metadata: bool = False,
    include_current_reply_role: bool = False,
    include_current_reply_environment_name: bool = False,
    include_current_reply_environment_id: bool = False,
    forward_message_config: ForwardMessageParsingConfig | None = None,
) -> str:
    """把一组消息段解析成正文文本，并保留原始槽位顺序。

    参数:
        segments: AstrBot 消息链、平台字典消息段列表，或可被归一化的消息内容。
        event/bot: 当前平台事件或 bot；只传入运行时，供身份槽位等特殊组件读取。
        self_id/self_name: AI 当前账号信息，用来判断 @、引用、Poke 或身份槽位是否指向自己。
        call_action: 平台公开 API 调用入口，供发送者、Reply、At、Poke 和转发按需查询。
        parse_context: 整条解析链共享上下文，用于成员/消息缓存、API 次数限制和递归保护。
        max_depth/depth: Reply 与其他通用嵌套的深度控制；Forward 使用独立的
            forward_depth/max_nesting_depth，不与本计数混用。
        current_at_environment_id/include_current_at_role: 当前主消息 @ 的可选名称与身份解析上下文。
        force_current_reply_metadata/current_reply_*: 当前主消息顶层 Reply 的基础信息与扩展配置。
        forward_message_config: 合并转发内部专用配置；不传时使用公共默认值。

    返回:
        只包含消息正文解析结果的字符串，不会自动添加发送者、时间戳或冒号前缀。
    """

    runtime = build_parser_runtime(
        event=event,
        bot=bot,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth,
        current_at_environment_id=current_at_environment_id,
        include_current_at_role=include_current_at_role,
        force_current_reply_metadata=force_current_reply_metadata,
        include_current_reply_role=include_current_reply_role,
        include_current_reply_environment_name=include_current_reply_environment_name,
        include_current_reply_environment_id=include_current_reply_environment_id,
        forward_message_config=forward_message_config,
    )
    # runtime 把 event/self_id/call_action/depth 等上下文打包传给每个槽位解析器。
    # 如果这里不集中构造 runtime，后面每个 @、引用、转发解析函数都要重复接一堆参数。
    # 主消息正文只走 current chain 解析，不在这里加发送者和时间前缀。
    # 前缀由 parse_current_message_text 负责，这样正文解析函数可以复用于引用/测试场景。
    return await parse_current_chain_text(segments, runtime)


async def parse_message_text(
    raw_content: Any,
    *,
    event: Any = None,
    bot: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    current_at_environment_id: Any = "",
    include_current_at_role: bool = False,
    force_current_reply_metadata: bool = False,
    include_current_reply_role: bool = False,
    include_current_reply_environment_name: bool = False,
    include_current_reply_environment_id: bool = False,
    forward_message_config: ForwardMessageParsingConfig | None = None,
) -> str:
    """把任意消息内容解析为正文文本。

    参数:
        raw_content: 字符串、单个消息段、消息段列表或带 message/content/chain 的字典。
        其余参数会原样传给 parse_message_segments，用于身份、At、Poke、引用和转发解析。

    返回:
        解析后的正文文本；组件会按原始位置被替换成可读文本。
    """

    # parse_message_text 是语义别名：调用方传"任意内容"，内部仍归到 segments 解析。
    # 保留这个函数能让上层代码表达意图，而不用关心 raw_content 是否已经是 list。
    return await parse_message_segments(
        raw_content,
        event=event,
        bot=bot,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth,
        current_at_environment_id=current_at_environment_id,
        include_current_at_role=include_current_at_role,
        force_current_reply_metadata=force_current_reply_metadata,
        include_current_reply_role=include_current_reply_role,
        include_current_reply_environment_name=include_current_reply_environment_name,
        include_current_reply_environment_id=include_current_reply_environment_id,
        forward_message_config=forward_message_config,
    )


async def parse_current_message_text(
    raw_content: Any,
    *,
    event: Any = None,
    bot: Any = None,
    sender_name: Any = "",
    sender_id: Any = "",
    timestamp: Any = "",
    group_role: Any = "",
    group_name: Any = "",
    group_id: Any = "",
    include_sender: bool = True,
    include_timestamp: bool = True,
    include_environment: bool = False,
    include_group_role: bool = False,
    enable_member_join_parsing: bool = False,
    include_member_join_operator: bool = True,
    include_member_join_self_id: bool = True,
    include_member_join_group_role: bool = False,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    include_at_role: bool = False,
    include_poke_group_role: bool = False,
    force_reply_metadata: bool = True,
    include_reply_role: bool = False,
    include_reply_environment_name: bool = False,
    include_reply_environment_id: bool = False,
    forward_message_config: ForwardMessageParsingConfig | None = None,
) -> str:
    """兼容旧签名解析当前完整消息，并委托唯一公共编排器。

    旧调用方仍直接获得字符串；新增的 include_group_role 是向后兼容的关键字开关，
    只控制当前发送者群身份的可选 API 查询。需要正文、前缀、notice 和最终工作链等
    结构化结果的新入口，应直接调用 current_message_orchestrator.parse_current_message。
    """

    options = CurrentMessageParsingOptions(
        include_sender=include_sender,
        include_timestamp=include_timestamp,
        include_environment=include_environment,
        include_group_role=include_group_role,
        enable_member_join_parsing=enable_member_join_parsing,
        include_member_join_operator=include_member_join_operator,
        include_member_join_self_id=include_member_join_self_id,
        include_member_join_group_role=include_member_join_group_role,
        include_at_role=include_at_role,
        include_poke_group_role=include_poke_group_role,
        force_reply_metadata=force_reply_metadata,
        include_reply_role=include_reply_role,
        include_reply_environment_name=include_reply_environment_name,
        include_reply_environment_id=include_reply_environment_id,
        max_depth=max_depth,
        depth=depth,
        forward_message_config=(
            forward_message_config
            if forward_message_config is not None
            else ForwardMessageParsingConfig()
        ),
    )
    result = await parse_current_message(
        raw_content,
        event=event,
        bot=bot,
        sender_name=sender_name,
        sender_id=sender_id,
        timestamp=timestamp,
        group_role=group_role,
        group_name=group_name,
        group_id=group_id,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        options=options,
    )
    return result.text


async def parse_message_chain_in_place(
    chain: list[Any],
    *,
    event: Any = None,
    bot: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    current_at_environment_id: Any = "",
    include_current_at_role: bool = False,
    force_current_reply_metadata: bool = False,
    include_current_reply_role: bool = False,
    include_current_reply_environment_name: bool = False,
    include_current_reply_environment_id: bool = False,
    forward_message_config: ForwardMessageParsingConfig | None = None,
) -> list[Any]:
    """原位解析一条已经构建好的工作消息链。

    参数:
        chain: 可修改的工作链列表；调用方应传副本，不要直接传平台原始消息链。
        event/bot/self_id/self_name/call_action/parse_context/max_depth/depth: 解析运行时信息。

    副作用:
        会把 chain 中每个可识别组件替换为文本消息段，替换位置保持不变。

    返回:
        同一个 chain 对象，方便调用方继续渲染或检查。
    """

    # 这里和 parse_message_segments 一样构造 runtime，但调用方已经提供了可变工作链。
    # 这个函数适合测试或需要在渲染前检查中间链路的场景。
    runtime = build_parser_runtime(
        event=event,
        bot=bot,
        self_id=self_id,
        self_name=self_name,
        call_action=call_action,
        parse_context=parse_context,
        max_depth=max_depth,
        depth=depth,
        current_at_environment_id=current_at_environment_id,
        include_current_at_role=include_current_at_role,
        force_current_reply_metadata=force_current_reply_metadata,
        include_current_reply_role=include_current_reply_role,
        include_current_reply_environment_name=include_current_reply_environment_name,
        include_current_reply_environment_id=include_current_reply_environment_id,
        forward_message_config=forward_message_config,
    )
    # 这里不会复制 chain，因为函数名已经明确是 in_place。
    # 调用方必须自己保证传入的是工作链副本，而不是平台原始消息链。
    return await parse_current_chain_in_place(chain, runtime)


def render_message_chain(chain: list[Any]) -> str:
    """把已解析工作链渲染为最终文本。

    参数:
        chain: 通常是 parse_message_chain_in_place 处理后的工作链。

    返回:
        按链路顺序拼出的字符串；块级组件会保留必要换行边界。
    """

    # render_message_chain 是对 chain_renderer 的公开包装，让调用方不需要直接依赖底层模块。
    return render_chain_text(chain)
