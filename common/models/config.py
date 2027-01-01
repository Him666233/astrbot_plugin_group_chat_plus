"""插件配置数据模型。

这些 dataclass 是插件内部唯一推荐传递的配置形态。外部 AstrBotConfig/dict 会先通过
common.utils.config_reader.load_plugin_config 标准化，再传给 receiver 和 pipeline。

模型使用 frozen=True + slots=True 的意图：
1. 配置对象进入运行时后默认只读，避免某个阶段悄悄改配置影响其他阶段。
2. slots 降低对象开销，也让字段拼写错误更容易暴露。
"""

from dataclasses import dataclass, field

from .reply_config import (
    AIHistoryConfig, AnalysisConfig, CompatibilityConfig, CompressionConfig,
    ConversationConfig, GroupScoringConfig, ModelConfig, PrivateTakeoverConfig,
    ReplyConfig, ScoringConfig, TakeoverConfig, ToolConfig, QueueConfig,
)


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """全局运行时开关。

    群聊入口先检查 runtime.enabled，再检查 group_chat.enabled。
    """

    # 总开关：False 时入口层直接不监听/不处理 Chat Plus 逻辑。
    enabled: bool = True

    # 详细日志总开关。沿用旧键，详细过程使用 INFO，不改变业务判断。
    debug_log: bool = False


# 标记只用于同一事件跨处理器传递，避免误配后长期留存并反复扫描。
MAX_COMMAND_MARKER_SECONDS = 300


@dataclass(frozen=True, slots=True)
class CommandFilterConfig:
    """Chat Plus 处理消息前使用的指令过滤配置。

    这不是 AstrBot 的命令系统，而是 Chat Plus 自己的"不要把命令当聊天"保护层。
    它在高优先级阶段标记指令，在低优先级群聊入口跳过对应消息。
    """

    # 是否启用 Chat Plus 指令过滤保护。
    enabled: bool = True

    # 消息第一段 Plain 以这些前缀开头时，认为是命令消息。
    prefixes: tuple[str, ...] = ("/", "!", "#")

    # 完整纯文本命令匹配，例如整条消息就是 help/reset。
    full_match_enabled: bool = False
    full_commands: tuple[str, ...] = ("new", "help", "reset")

    # 前缀词匹配，例如 "new topic" 命中 new，但 "newbie" 不命中。
    prefix_match_enabled: bool = False
    prefix_match_commands: tuple[str, ...] = ()

    # 高优先级标记到低优先级读取之间的保留时间，单位为秒。
    marker_ttl_seconds: int = 10


@dataclass(frozen=True, slots=True)
class ForwardMessageParsingConfig:
    """合并转发消息内部专用的解析配置。

    这一组字段只控制 Forward 节点内部的发送者、时间、环境、身份、系统提示以及
    Reply/At/Poke 等嵌套组件，不会反向改变外层普通消息的元数据开关。配置对象保持
    不可变，便于公共解析层在群聊和未来私聊入口之间安全复用同一份解析契约。

    数量、深度和最终字符数的默认值是正常配置值；读取层还会执行硬范围夹紧，避免
    用户配置过大时让异常或恶意转发记录无限消耗递归、组件遍历和提示词空间。
    """

    # 转发内部解析总开关。关闭时由解析链输出明确的禁用占位，不应静默丢失原槽位。
    enabled: bool = True

    # Forward/Reply 只携带 ID 而没有内联正文时，是否允许调用公开平台 API 补取内容。
    fetch_missing_content: bool = True

    # 允许展开的转发嵌套层数；配置读取层会夹紧到 0..10。
    max_nesting_depth: int = 3

    # 单个转发块最多处理的节点数；读取层硬夹紧到 1..200。
    max_nodes: int = 100

    # 单个节点最多处理的组件槽位数；读取层硬夹紧到 1..500。
    max_components_per_node: int = 200

    # 单个转发块最终允许渲染的字符数；读取层硬夹紧到 1000..100000。
    max_rendered_chars: int = 40000

    # 是否显示转发开始、节点边界、转发结束等结构标记，帮助模型识别嵌套层级。
    include_structure_markers: bool = True

    # 是否在每个节点前缀中显示该节点原发送者的名称和用户 ID。
    include_node_sender: bool = True

    # 是否在每个节点前缀中显示节点自身记录的历史发送时间。
    include_node_timestamp: bool = True

    # 是否显示节点所属环境名称；它与外层普通消息 include_environment 完全独立。
    include_node_environment_name: bool = False

    # 是否显示节点所属环境 ID；该 ID 是聊天环境 ID，不是节点发送者用户 ID。
    include_node_environment_id: bool = False

    # 是否查询并显示节点发送者在节点所属群环境内的身份。
    include_node_group_role: bool = False

    # 是否把转发节点内产生的防伪、降级和历史事件说明放到节点正文冒号左侧。
    include_node_system_notices: bool = True

    # 是否为转发节点内部每个 At 目标补充其在对应群环境内的身份。
    include_at_group_role: bool = False

    # 是否为转发节点内部每个历史 Poke 组件补充相关用户的群身份。
    include_poke_group_role: bool = False

    # 是否在转发节点内部的 Reply 前缀中保留被引用消息发送者信息。
    include_reply_sender: bool = True

    # 是否在转发节点内部的 Reply 前缀中保留被引用消息自身时间。
    include_reply_timestamp: bool = True

    # 是否显示转发内部 Reply 原发送者在对应群环境内的身份。
    include_reply_group_role: bool = False

    # 是否显示转发内部 Reply 对应的环境名称。
    include_reply_environment_name: bool = False

    # 是否显示转发内部 Reply 对应的环境 ID。
    include_reply_environment_id: bool = False

    # 是否解析平台以结构化消息段保存的历史成员加入记录；普通文本不会被升级为事件。
    parse_structured_member_join_notices: bool = True


@dataclass(frozen=True, slots=True)
class MessageParsingConfig:
    """管线消息解析阶段的配置。

    控制当前消息在被送入后续上下文构建和 LLM 之前，如何拼接发送者名称、发送者 ID、
    时间戳、群环境信息和群角色标签。引用消息会被动解析，并始终携带被引用消息
    发送者名称、发送者 ID 和被引用消息时间；下方 reply_* 开关只控制引用扩展信息。

    include_sender 和 include_timestamp 是两个平行主开关。对普通消息而言，
    include_environment 和 include_group_role 是发送者扩展开关，只在 include_sender
    开启时才有意义；对成员加入 notice 而言，环境可以独立显示，身份也可用于操作人。
    新成员加入解析只在 enable_member_join_parsing 开启时识别受支持平台的可信通知；
    include_sender/include_timestamp/include_environment/include_group_role 分别复用为成员资料、
    事件时间、环境资料和参与者身份开关，避免为相同字段维护第二套配置。
    当前主消息 At 和 Poke 始终被动解析；include_at_group_role 只控制 At 的可选群身份
    第三段，include_poke_group_role 只控制 Poke 发起者与目标者的可选群身份。
    """

    # 主开关：拼接发送者名称和 ID（格式：Name(ID:xxx)）
    include_sender: bool = True

    # 主开关：拼接消息发送时间戳（格式：YYYY-MM-DD 周X HH:MM:SS）
    include_timestamp: bool = True

    # 扩展开关：拼接当前聊天环境标注（格式：[环境: 名称(环境ID:xxx)]）。
    # 普通消息仅在 include_sender 开启时生效；成员加入 notice 可独立显示环境。
    include_environment: bool = False

    # 扩展开关：拼接环境角色标签（格式：[群主]/[管理员]/[普通群成员]）。
    # 普通消息仅在 include_sender 开启时生效；成员加入 notice 还会用于成员/操作人身份。
    include_group_role: bool = False

    # 平台事件总开关：把受信 OneBot group_increase 空通知解析成成员加入系统提示。
    # 默认关闭，因为当前只验证了 aiocqhttp / OneBot v11；关闭时入口保持原空消息丢弃行为。
    enable_member_join_parsing: bool = False

    # 成员加入扩展开关：显示邀请人或审批操作人的名称、ID 和可选身份。
    # 操作人 ID 缺失或资料 API 失败时仍使用独立未知占位，不影响新成员主体信息。
    include_member_join_operator: bool = True

    # 成员加入扩展开关：显示接收该通知的机器人账号 ID，便于多账号环境区分事件归属。
    # 机器人 ID 缺失时显示未知 ID；本字段不是新成员或操作人的用户 ID。
    include_member_join_self_id: bool = True

    # 当前主消息 @ 扩展开关：在每个 [At:用户ID|名称] 槽位后附加目标群身份。
    # @ 组件本身始终被动解析；本开关只控制最后的群主/管理员/普通群成员字段。
    include_at_group_role: bool = False

    # 当前主消息 Poke 扩展开关：在真实戳一戳事件或防伪说明中，为发起者和目标者
    # 附加其在当前群环境内的身份。Poke 组件本身始终被动解析；AI 自身的 ``(你)``
    # 标记也始终独立显示，不受本开关影响。
    include_poke_group_role: bool = False

    # 引用扩展开关：在被引用消息发送者后显示其群身份标签。
    # 引用发送者名称、ID 和引用消息时间戳始终会被动保留，不受此开关影响。
    include_reply_group_role: bool = False

    # 引用扩展开关：在引用消息前缀中显示被引用消息对应的群聊名称。
    include_reply_group_name: bool = False

    # 引用扩展开关：在引用消息前缀中显示被引用消息对应的群聊环境 ID。
    include_reply_group_id: bool = False

    # 合并转发内部专用配置。它和上面的外层普通消息/引用开关相互隔离，避免外层
    # 元数据选择意外改变转发历史记录内部的展示方式。
    forward_message: ForwardMessageParsingConfig = field(
        default_factory=ForwardMessageParsingConfig
    )


# 面板使用 JavaScript Number。超过安全整数范围时无法保证清理条数精确往返。
MAX_HISTORY_MESSAGES = (1 << 53) - 1


@dataclass(frozen=True, slots=True)
class MessageHistoryConfig:
    """单个 AstrBot 会话文件的保留策略，单位均为消息条数。

    每条接收记录单独入库。小块只用于定位消息，清理时允许跨块或仅删除块的一部分。
    这些配置不决定将哪些历史内容交给模型。
    """

    # 每个会话独立的清理阈值。已有积压时允许暂时超过阈值。
    max_messages: int = 500

    # 满额后，每新增一条最多清这一批。0 表示仅追加，也用于策略错误时暂停删除。
    trim_count: int = 1


# 两种模块共用只读配置类型，各自的默认策略在模型与统一读取器之间复用。
GROUP_HISTORY_DEFAULTS = MessageHistoryConfig()
PRIVATE_HISTORY_DEFAULTS = MessageHistoryConfig()
# 两侧缺少回看设置时采用相同初值。实际配置独立，与存储块容量、保留条数无关。
DEFAULT_HISTORY_BLOCKS = 2


@dataclass(frozen=True, slots=True)
class GroupChatConfig:
    """群聊运行时配置。

    只描述群聊模块需要的配置。回复生成、上下文窗口等后续能力接入时，也应继续放在
    group_chat 下，避免和全局 runtime 混在一起。
    """

    # 群聊模块开关；runtime.enabled 为总开关，这里是模块开关。
    enabled: bool = True

    # 空 tuple 表示所有群启用；非空时只处理这些群 ID。
    enabled_groups: tuple[str, ...] = field(default_factory=tuple)

    # 用户黑名单开关和名单，守卫阶段使用。
    enable_user_blacklist: bool = False
    blacklist_user_ids: tuple[str, ...] = field(default_factory=tuple)

    # 群聊历史中每个小块容纳 1..200 条。逐条写入，无需凑满小块。
    messages_per_group: int = 10

    # 指令过滤配置，入口层使用，先于正式回复管线。
    command_filter: CommandFilterConfig = field(default_factory=CommandFilterConfig)

    # 消息解析配置，管线第二步使用。控制消息元数据前缀（发送者、时间、环境、角色）。
    message_parsing: MessageParsingConfig = field(default_factory=MessageParsingConfig)

    # 仅作用于本模块的会话历史文件。
    history: MessageHistoryConfig = GROUP_HISTORY_DEFAULTS

    # 默认附带本轮之前的 0..20 个历史块。本轮涉及的块全部排除，AI 后续补查另算。
    default_history_blocks: int = DEFAULT_HISTORY_BLOCKS
    takeover: TakeoverConfig = field(default_factory=TakeoverConfig)
    reply: ReplyConfig = field(default_factory=ReplyConfig)
    queue: QueueConfig = field(default_factory=QueueConfig)
    scoring: GroupScoringConfig = field(default_factory=GroupScoringConfig)
    ai1: AnalysisConfig = field(default_factory=AnalysisConfig)
    ai2: ModelConfig = field(default_factory=ModelConfig)
    compression: CompressionConfig = field(default_factory=CompressionConfig)
    ai_history: AIHistoryConfig = field(default_factory=AIHistoryConfig)
    tools: ToolConfig = field(default_factory=ToolConfig)
    compatibility: CompatibilityConfig = field(default_factory=CompatibilityConfig)


@dataclass(frozen=True, slots=True)
class PrivateChatConfig:
    """私聊存储策略与独立的回看预设。私聊事件尚未接入。"""

    # 保留原有首个位置参数。每个小块容纳 1..200 条，逐条写入。
    messages_per_group: int = 10

    history: MessageHistoryConfig = PRIVATE_HISTORY_DEFAULTS

    # 0 关闭默认回看。此设置不启动私聊监听或 AI 调用。
    default_history_blocks: int = DEFAULT_HISTORY_BLOCKS
    takeover: PrivateTakeoverConfig = field(default_factory=PrivateTakeoverConfig)
    reply: ReplyConfig = field(default_factory=ReplyConfig)
    queue: QueueConfig = field(default_factory=QueueConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    ai1: AnalysisConfig = field(default_factory=AnalysisConfig)
    ai2: ModelConfig = field(default_factory=ModelConfig)
    compression: CompressionConfig = field(default_factory=CompressionConfig)
    ai_history: AIHistoryConfig = field(default_factory=AIHistoryConfig)
    tools: ToolConfig = field(default_factory=ToolConfig)
    compatibility: ConversationConfig = field(default_factory=ConversationConfig)


@dataclass(frozen=True, slots=True)
class PluginConfig:
    """标准化后的完整 Chat Plus 配置。

    这是 load_plugin_config 的最终返回值，也是 ChatPlusPlugin 保存并传入各 receiver 的对象。
    """

    # 全局运行时配置。
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)

    # 群聊模块配置。
    group_chat: GroupChatConfig = field(default_factory=GroupChatConfig)

    # 私聊配置独立读取，不启动私聊事件处理。
    private_chat: PrivateChatConfig = field(default_factory=PrivateChatConfig)
