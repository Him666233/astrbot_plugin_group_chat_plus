"""消息解析运行时上下文。

解析器链路里有很多函数只拿到一个组件槽位，但它们仍然需要知道：
当前 AI 的账号是谁、是否能调用平台 API、当前是不是在引用/转发内部、嵌套深度是多少。
ParserRuntime 就是把这些横切信息集中携带下去的对象。

调用关系大致如下：
    message_parser.build_parser_runtime -> current/reply/forward_chain_parser
    -> chain_in_place_parser -> component_slot_parser -> 具体组件解析器

运行时对象使用不可变 dataclass，with_scope/child 会返回新对象，避免某个嵌套解析修改
外层深度或作用域，导致后续槽位用错上下文。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from ..models.config import ForwardMessageParsingConfig
from ..utils.logging import log_detail


SCOPE_CURRENT = "current"
"""当前主消息解析作用域。"""

SCOPE_REPLY = "reply"
"""引用消息内部解析作用域。"""

SCOPE_FORWARD = "forward"
"""合并转发节点内部解析作用域。"""


@dataclass(frozen=True, slots=True)
class ParserRuntime:
    """一次消息解析过程中共享的运行时信息。

    字段说明:
        event/bot: 平台对象，用于读取当前环境或兜底 API 入口。
        self_id/self_name: AI 当前账号信息，用于把 @AI、引用 AI 等写成“你”。
        call_action: 平台公开 API 入口，用于 get_msg/get_forward_msg 等按需拉取。
        parse_context: 引用/转发共享缓存、API 调用计数和递归保护。
        max_depth/depth: 嵌套展开限制，防止转发套转发无限递归。
        scope: 当前解析语义，决定这是主消息、引用内部还是转发节点内部。
        current_at_environment_id/include_current_at_role: 当前主消息 @ 的名称与身份解析上下文。
        force_current_reply_metadata/current_reply_*: 当前主消息顶层 Reply 的基础信息与扩展配置。
        reply_at_group_id/include_reply_at_group_role: 引用消息内部 @ 目标名称与身份扩展上下文。
        forward_message_config/inside_forward/forward_depth: 转发专用配置、粘性作用域标记和
            独立嵌套深度。进入 Reply 时也必须继续保留，避免 Forward -> Reply -> Forward
            意外退回外层普通消息配置。
        forward_sender_*/forward_environment_*: 当前转发节点原发送者与历史环境元数据。
            每个节点通过 for_forward_frame 生成独立帧，不能复用上一节点的资料。
    """

    event: Any = None
    # event 是当前 AstrBot 事件。只有当前消息或身份槽位需要读事件时才用。
    bot: Any = None
    # bot 是平台机器人对象。event 不足以解析 call_action/get_login_info 时作为兜底。
    self_id: Any = ""
    # self_id 是 AI 当前平台账号 ID，用来判断 @ 的目标或消息发送者是不是 AI 自己。
    self_name: Any = ""
    # self_name 是 AI 当前平台账号名称；当 self_id 命中但名称缺失时可用它兜底显示。
    call_action: Any = None
    # call_action 是平台公开 API 入口，引用/转发按 ID 拉原消息时会用。
    parse_context: dict[str, Any] | None = None
    # parse_context 是跨引用/转发嵌套共享的上下文，里面会放 API 调用计数和缓存。
    max_depth: int = 3
    # max_depth 是允许展开的最大嵌套深度，防止转发里套转发无限递归。
    depth: int = 0
    # depth 是当前所在嵌套层级。主消息通常是 0，引用/转发内部会递增。
    scope: str = SCOPE_CURRENT
    # scope 决定当前解析语义：主消息、引用内部、还是转发节点内部。
    current_at_environment_id: Any = ""
    # 当前主消息所在环境 ID；为空时 @ 名称补齐不会调用成员查询接口。
    include_current_at_role: bool = False
    # 只控制当前主消息 @ 是否附加环境内身份，不影响 @ 组件本身的被动解析。
    force_current_reply_metadata: bool = False
    # 当前主消息顶层 Reply 是否强制保留引用发送者名称、ID 和引用时间。
    include_current_reply_role: bool = False
    # 是否显示被引用发送者及引用内部 @ 目标的环境内身份。
    include_current_reply_environment_name: bool = False
    # 是否显示被引用消息对应的环境名称。
    include_current_reply_environment_id: bool = False
    # 是否显示被引用消息对应的环境 ID。
    reply_at_group_id: Any = ""
    # reply_at_group_id 是引用原消息对应的环境 ID，用于补齐引用内部 @ 名称和按需查询身份。
    include_reply_at_group_role: bool = False
    # include_reply_at_group_role 复用引用发送者群身份开关，开启时引用内部 @ 目标也查询群身份。

    forward_message_config: ForwardMessageParsingConfig = field(
        default_factory=ForwardMessageParsingConfig
    )
    # 转发内部完整配置对象。default_factory 确保直接构造 ParserRuntime 时也获得独立默认值。
    inside_forward: bool = False
    # 粘性标记：一旦进入转发节点，后续 Reply 等作用域切换仍保持 True，直到整条解析返回。
    forward_depth: int = 0
    # 只计算 Forward 套 Forward 的层数；与 Reply 等组件共用的通用 depth 相互独立。
    forward_sender_name: Any = ""
    # 当前转发节点原发送者名称。为空时由节点解析器按字段/API/占位的顺序局部回退。
    forward_sender_id: Any = ""
    # 当前转发节点原发送者用户 ID，不得从外层当前消息发送者错误继承。
    forward_sender_role: Any = ""
    # 当前节点发送者在历史群环境内的身份；未知时保持空值而不是伪造普通成员身份。
    forward_environment_name: Any = ""
    # 当前节点记录或补齐出的历史聊天环境名称。
    forward_environment_id: Any = ""
    # 当前节点历史聊天环境 ID，也是节点内 At/Poke/Reply 身份查询的环境边界。

    def with_scope(self, scope: str, *, depth: int | None = None) -> "ParserRuntime":
        """返回一个切换了解析作用域的新运行时。

        参数:
            scope: current/reply/forward 之一，决定组件解析时使用哪套语义。
            depth: 可选新深度；不传则沿用当前 depth。

        返回:
            新的 ParserRuntime，不修改原对象。
        """

        # replace 会复制所有字段，只替换 scope/depth。这样调用方可以安全把新 runtime
        # 传给子链路，而外层 runtime 仍保持原来的作用域。
        next_depth = self.depth if depth is None else depth
        # next_depth 表示新 runtime 使用的深度。不传 depth 时保持原深度，
        # 只改变 scope；传入 depth 时用于显式切换到某个嵌套层级。
        return replace(self, scope=scope, depth=next_depth)

    def child(self, scope: str | None = None) -> "ParserRuntime":
        """返回进入下一层嵌套解析的新运行时。

        参数:
            scope: 可选新作用域；不传则沿用当前作用域。

        返回:
            depth 加 1 的 ParserRuntime，用于引用、转发等嵌套内容。
        """

        # child 表示“进入下一层内容”。典型场景是当前消息里有 Reply，
        # Reply 内部再解析它自己的消息链，此时 depth 必须递增。
        next_scope = scope or self.scope
        # next_scope 表示子层要使用的作用域。不传时沿用当前作用域，
        # 例如转发节点内部再解析普通组件仍然属于 forward 语义。
        next_depth = self.depth + 1
        # next_depth 比当前 depth 大 1，明确表示已经进入引用/转发的下一层内容。
        return replace(self, scope=next_scope, depth=next_depth)

    def for_forward_frame(
        self,
        *,
        scope: str = SCOPE_FORWARD,
        depth: int | None = None,
        forward_depth: int | None = None,
        sender_name: Any = None,
        sender_id: Any = None,
        sender_role: Any = None,
        environment_name: Any = None,
        environment_id: Any = None,
    ) -> "ParserRuntime":
        """返回转发节点或其内部引用使用的独立运行时帧。

        ``None`` 表示沿用当前帧字段，调用方传入空字符串则表示明确清空。这样的区分
        允许节点帧精确覆盖自己的元数据，也允许节点内部 Reply 只切换 scope/depth 而
        保留节点环境。方法始终把 inside_forward 设为 True；replace 会自然保留同一份
        forward_message_config，从而保证 Forward -> Reply -> Forward 仍使用转发专用配置。

        ``forward_depth`` 不会自动递增，因为进入普通节点、进入 Reply、进入嵌套 Forward
        是三种不同语义。真正展开一个新的 Forward 时，调用方应显式传入当前值加一；
        只为引用创建帧时省略该参数即可保持原层数。
        """

        next_depth = self.depth if depth is None else depth
        # 通用 depth 由调用链决定：只切换转发语义时可保持，真正进入子内容时显式加一。
        next_forward_depth = (
            self.forward_depth if forward_depth is None else forward_depth
        )
        # 节点元数据逐字段选择。None 代表“继承”，空字符串代表“本节点已确认未知并清空”，
        # 防止后一节点错误复用前一节点的发送者或环境资料。
        next_sender_name = (
            self.forward_sender_name if sender_name is None else sender_name
        )
        next_sender_id = self.forward_sender_id if sender_id is None else sender_id
        next_sender_role = (
            self.forward_sender_role if sender_role is None else sender_role
        )
        next_environment_name = (
            self.forward_environment_name
            if environment_name is None
            else environment_name
        )
        next_environment_id = (
            self.forward_environment_id
            if environment_id is None
            else environment_id
        )
        return replace(
            self,
            scope=scope,
            depth=next_depth,
            inside_forward=True,
            forward_depth=next_forward_depth,
            forward_sender_name=next_sender_name,
            forward_sender_id=next_sender_id,
            forward_sender_role=next_sender_role,
            forward_environment_name=next_environment_name,
            forward_environment_id=next_environment_id,
        )


def build_parser_runtime(
    *,
    event: Any = None,
    bot: Any = None,
    self_id: Any = "",
    self_name: Any = "",
    call_action: Any = None,
    parse_context: dict[str, Any] | None = None,
    max_depth: int = 3,
    depth: int = 0,
    scope: str = SCOPE_CURRENT,
    current_at_environment_id: Any = "",
    include_current_at_role: bool = False,
    force_current_reply_metadata: bool = False,
    include_current_reply_role: bool = False,
    include_current_reply_environment_name: bool = False,
    include_current_reply_environment_id: bool = False,
    reply_at_group_id: Any = "",
    include_reply_at_group_role: bool = False,
    forward_message_config: ForwardMessageParsingConfig | None = None,
    inside_forward: bool = False,
    forward_depth: int = 0,
    forward_sender_name: Any = "",
    forward_sender_id: Any = "",
    forward_sender_role: Any = "",
    forward_environment_name: Any = "",
    forward_environment_id: Any = "",
) -> ParserRuntime:
    """从零散参数构建解析运行时。

    参数:
        event/bot: 当前平台事件和 bot，用于身份解析或公开 API 兜底。
        self_id/self_name: AI 当前账号信息。
        call_action: 平台公开 API 调用入口。
        parse_context: 引用/转发共享缓存和 API 次数限制上下文。
        max_depth/depth: 嵌套解析深度限制和当前深度。
        scope: 当前解析作用域，默认 current。
        current_at_environment_id/include_current_at_role: 当前主消息 @ 的解析上下文。
        force_current_reply_metadata/current_reply_*: 当前主消息顶层 Reply 的解析配置。
        reply_at_group_id/include_reply_at_group_role: 引用内部 @ 目标名称与身份扩展上下文。
        forward_message_config/inside_forward/forward_depth: 转发专用配置与粘性嵌套上下文。
        forward_sender_*/forward_environment_*: 当前转发节点发送者和历史环境资料。

    返回:
        ParserRuntime 数据对象，供各槽位解析器共享。
    """

    # 这个构造函数把 message_parser/segment_parser 里的一堆可选参数变成一个对象。
    # 下游函数只传 runtime，签名会简单很多，也更容易在未来加字段。
    resolved_call_action = call_action
    if not callable(resolved_call_action):
        # 公共入口允许调用方只传 event/bot；平台 API 入口在这里统一解析，避免不同消息入口
        # 重复编写同一层适配逻辑。解析失败时保持 None，由具体组件自然回退。
        from .platform_api import resolve_call_action

        try:
            resolved_call_action = resolve_call_action(event=event, bot=bot)
        except Exception as exc:
            # 平台 API 入口解析失败按无 API 降级；详细日志开启时可看到完整原因。
            log_detail(None, "[ChatPlus] 平台 API 入口解析失败，按无 API 降级: %s", exc)
            resolved_call_action = None

    resolved_context = parse_context if isinstance(parse_context, dict) else {}
    resolved_forward_config = (
        forward_message_config
        if isinstance(forward_message_config, ForwardMessageParsingConfig)
        else ForwardMessageParsingConfig()
    )
    # 公共调用方若没有显式传转发配置，使用不可变默认对象；错误类型也不会进入解析链。

    return ParserRuntime(
        event=event,
        bot=bot,
        self_id=self_id,
        self_name=self_name,
        call_action=resolved_call_action,
        parse_context=resolved_context,
        max_depth=max_depth,
        depth=depth,
        scope=scope,
        current_at_environment_id=current_at_environment_id,
        include_current_at_role=include_current_at_role,
        force_current_reply_metadata=force_current_reply_metadata,
        include_current_reply_role=include_current_reply_role,
        include_current_reply_environment_name=include_current_reply_environment_name,
        include_current_reply_environment_id=include_current_reply_environment_id,
        reply_at_group_id=reply_at_group_id,
        include_reply_at_group_role=include_reply_at_group_role,
        forward_message_config=resolved_forward_config,
        inside_forward=inside_forward,
        forward_depth=forward_depth,
        forward_sender_name=forward_sender_name,
        forward_sender_id=forward_sender_id,
        forward_sender_role=forward_sender_role,
        forward_environment_name=forward_environment_name,
        forward_environment_id=forward_environment_id,
    )
