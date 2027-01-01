# Chat Plus 实现与兼容性详解

本页供维护者查阅解析、历史存储、配置迁移和历次验证证据。安装与日常使用请读 [README](README.md) 和[运行手册](docs/BASIC_REPLY.md)。当前版本 `2.0.0-beta-1` 支持指定群的串行文字回复，两个宿主版本的验证结果见[发布记录](docs/RELEASE_2_0_TEST.md#first-test)。

## 从哪里开始读

| 想了解的内容 | 入口 |
|---|---|
| 现在接到了哪里、怎样设置历史容量 | [运行边界](#当前运行边界) · [完整聊天记录](#完整聊天记录) |
| 默认回看多少块、怎样区分缺失与裁剪 | [配置与升级](#配置与升级) · [历史块说明](docs/HISTORY_BLOCKS.md) · [分块与校验图](docs/history-blocks.svg) |
| 将来机器人怎样选择回复对象、学习群聊习惯 | [完整计划（人读版）](PLAN.md) · [架构图（SVG）](docs/architecture.svg) |
| 图片和文件将怎样保存、理解、清理及再发 | [媒体与工作区方案](docs/MEDIA_RESOURCES.md) · [资源流向图（SVG）](docs/media-resources.svg) |
| AI 接手、任务输入、已有代码与验证证据 | [AI 开发入口](AGENTS.md) → [当前交接摘要](HANDOFF_MEMORY.md#handoff) |
| 接下来每个模块怎样做、如何验收 | [分步执行计划](docs/IMPLEMENTATION_PLAN.md) · [工程规范、日志与部署](docs/ENGINEERING.md) |
| 版本差异、公开接口、失败后的实际结果 | [API 兼容与多层备用](API_COMPATIBILITY.md) |
| 区分 2.0 主线、1.0 维护版和桌面后端 | [工作区目录地图](HANDOFF_MEMORY.md#目录地图) · [只读参考](HANDOFF_MEMORY.md#参考材料) · [桌面源码核对](API_COMPATIBILITY.md#desktop-4305) |

**当前范围**　每会话一次处理一条，不合并等待中的消息。普通历史与已确认 AI 回复分别存储、独立回看。自动回查工具、并行融合、跨会话读取、主动任务、媒体原件、长期学习和管理界面仍在规划。历史查询指令和页面暂未开放。

部署目标覆盖 Linux、Windows、macOS 的官方 Python 源码版。已对照 `Reference materials/AstrBot-desktop-4.30.5/` 的构建、启动与数据目录逻辑，当前 2.0 沿用同一插件 ZIP。Windows 安装版和便携版尚待实机验收。实际数据目录从框架获取。

[Chat Plus 1.0](https://github.com/Him666233/astrbot_plugin_group_chat_plus) 从 `V1.2.4` 起仅做缺陷修复、安全维护和平台适配，要求 AstrBot ≥ 4.30.5。当前开发主线为 2.0。可对照 1.0 的多账号隔离、群聊名单和发送确认，以及 [MaiBot](https://github.com/Mai-with-u/MaiBot) 的窗口调度与工具行为。两者均不作为运行依赖。

## AstrBot 4.30.5 和 4.30.4 兼容性

两个版本的 Python 要求均为 3.12 及以上。配置由 `load_plugin_config` 统一读取。当前参考为 `Reference materials/AstrBot-4.30.5`，对照版本为官方 v4.30.4 标签。Core 版本优先从公开 API 查询，已验证的内部适配范围见[接口记录](API_COMPATIBILITY.md#群聊被动回复兼容设计)。

4.30.5 的 OneBot 转换器在成员查询失败时仍保留有效点名，插件复用原对象，不依据 raw 重新生成上游已移除的点名。4.30.4 可能丢失点名，只有对齐唯一才补回。两版都可能丢失文件槽位。普通 `text` 按连续段合并，`plain` 和 `markdown` 逐段保留空白。`mface` 和 `inline_keyboard` 仍划分文本边界。恢复不访问网络，不改写原始事件。详见 [At/File 丢槽恢复](API_COMPATIBILITY.md#atfile-丢槽恢复)。

升级时只需按实际情况核对以下差异。

- 常规启动扫描支持当前包名。若用 `Context.reload_star()` 首次按名加载，安装目录应与
  `metadata.yaml` 的 `name` 一致，即 `astrbot_plugin_chat_plus_rebuild`。本次未改名。
- 仅当仍使用旧扁平 Forward 键时，重载前先备份配置并把值迁入
  `group_chat.message_parsing.forward_message`。框架可能先清理旧键并补入默认值。
  [配置迁移与事件边界](API_COMPATIBILITY.md#配置迁移与事件边界)列出了字段对应关系。
- 未接管时，内置处理器可能先接管单独 @ 或仅有唤醒词的消息。接管群内，只有真实到达本插件且通过核实的事件可以进入本轮。
  启用入群解析时，顶层 `wake_prefix` 请避免包含空字符串，默认 `["/"]` 可用。

## 当前运行边界

1. 三个群消息回调仅订阅 `GROUP_MESSAGE`。最高优先级先标记指令。符合接管范围、身份和事件状态的消息，先调用 `should_call_llm(True)` 抑制默认模型，再在原回调内收集和等待。其他群保留原收集与平台流程。
2. 收集器核对来源、开关、群名单、黑名单、空事件和可信入群事实。解析出内容就尝试逐条写入。指令和低分消息也可入库。已采集事件经过第二个回调时复用结果。
3. 已接管事件仅在新写入可确认且具有有效投递 ID 和顶层文字时进入回复队列。轮到后复核、评分并读取历史。未选中时使用公开 `stop_event()` 结束后续传播，不取消已经执行的插件。放行的中心沿用原事件，不重投。上游过滤器、会话等待器和更早处理器不受此机制控制。
4. 低优先级入口在其他处理器运行后再次核实。通过时向平台返回唯一的 `LLM_RESULT`。宿主装饰并发送。发送后钩子只认本插件登记的同一结果，记录公开文字。其他插件的显式请求无法由默认模型开关禁止。
5. [私聊显式存储](private_chat/cache_capture.py)和[私聊历史读取](private_chat/reply_history.py)只接收已核实的私聊数据。没有私聊入站回调、模型、拼装或自动发送。

群聊调用 `common.parsers.current_message_orchestrator.parse_current_message(...)`，按下列顺序解析。

```text
Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余组件
      -> 当前发送者/时间/环境元数据 -> 外层 notices -> 最终渲染
```

公共结构化结果 `CurrentMessageParsingResult` 保留最终文本、正文、系统前缀、notices 与工作链；
回复管线再返回不可变的 `MessagePipelineResult`。其中 `ready_for_reply` 只有在守卫准入、解析完成、
没有停止原因且最终文本非空时才为真。结果会从 `run_reply_pipeline` 经 `launch_reply_pipeline`
原样返回到 `GroupChatReceiver.handle_message`；黑名单和解析总异常分别使用
`sender_blacklisted`、`message_parsing_failed`。

平台回调只返回标准结果或空值。`MessagePipelineResult` 供插件内部使用，`ready_for_reply` 只描述解析准备状态。它无法证明消息已被选中、模型已被调用或平台已交付。

<a id="群聊回复路径骨架"></a>

## 群聊回复路径

`reply_pipeline` 在 `ready_for_reply` 为真时，
用 `group_chat/reply_input.py` 的 `build_group_chat_reply_input(...)` 把 `MessagePipelineResult`
和一次性会话上下文（平台、群、发送者、机器人、消息标识和完整 UMO）打包成不可变的扁平值对象
`GroupChatReplyInput`。其中 `ai_visible_text` 原样取自 `result.parsed_text`，保留系统前缀、
系统说明和正文。打包成功后将输入交给 `group_chat/reply_service.py` 的 `run_group_chat_reply(...)`。
历史收集单独执行，无需等待回复输入打包。

### 本条消息的写入结果

回复入口从同一次收集直接取得正文和 `history_status`。仅当仓储有明确确认时，`history_receipt` 才带有块 ID、块内编号、会话序号等定位信息。无需从数据库读回当前正文，也不从平台 extra 获取地址。投递重复时沿用原地址，正文仍取自本次解析。来源、账号或投递变化时不沿用旧结果。

本次解析成功后，插件在写入前记录接收时间、到达顺序、解析配置代次和内容校验值。交接时复核来源和解析结果，不另存正文副本。回执丢失时仍可保留本次结果，不会据此猜测数据库位置。两边内容一致也不能证明最初解析无误。

| 写入状态 | 含义 |
|---|---|
| `not_collected` | 当前输入没有匹配的收集结果，例如缺少有效会话来源 |
| `written` | 已确认新写入 |
| `duplicate` | 已确认同一次投递，复用原记录 |
| `failed` | 已确认未提交，例如重投找不到原块而回滚，或策略撤销后有限重试仍未成功 |
| `unknown` | 已尝试但回执丢失、错配或无法确认，可能已提交，不自动重写 |

只有 `written` 可以进入本版接管回复。其他情况仍可返回已有解析结果。回执缺失、错配、投递重复或来源不可靠不会触发模型。每条先核实接收依据和原地址，必要时按原位恢复内存正文，复验后才评分。放行后另读本轮以前的 N 个完整原块和已确认的 AI 大块。
回复路径内部的异常会被 `reply_pipeline` 隔离并写入
`_chat_plus_reply_stage_failed`，不会反向丢弃已经完成的解析结果。

兼容观测字段仍包括 `_chat_plus_parsed_message`、`_chat_plus_reply_accepted`、
`_chat_plus_message_parsing_completed`、`_chat_plus_reply_ready`，并新增
`_chat_plus_reply_dispatched`（已派发回复路径）、`_chat_plus_reply_input_rejected`（打包被
防御性拒绝）和 `_chat_plus_reply_stage_failed`（回复路径内部异常）。这些返回值和字段都只表示
事件已经到达相关步骤。入群通知不自动发欢迎语。模型普通文字不会直接发到群里，只有受理的 `send_text` 可以进入交付。每次交付仍须核实账号、会话、发送者、原生投递、人格和平台状态。

接管群的命令例外、已有响应、上游激活条件和第三方独立请求会影响实际行为，详见[处理路径](docs/BASIC_REPLY.md#一条消息怎样走完)。

部分槽位降级为类型/未知占位后，
只要整条解析正常完成且最终文本非空，`ready_for_reply` 仍可能为真；这不代表原文已完整恢复，
更不代表已经理解媒体、调用模型或发送回复。解析总异常则明确返回 `message_parsing_failed`。

## 日志设置

在插件配置的「运行时」中使用「详细日志」总开关（`runtime.debug_log`，默认关闭）。正常使用时只保留启动、停止、配置变动、故障及恢复摘要。排查时打开即可在 INFO 级别查看匿名事件编号、解析阶段、备用路径、历史写入结果和回复入口。两档都不使用 DEBUG，排查完建议关闭详细日志。

来源核验、平台调用异常和历史写入确认失败有首报、持续汇总及恢复提示。最终错误逐次报告。日志不会以正文或平台消息标识作为关联号。详细轨迹由插件输出，面板能否显示 INFO 还取决于宿主日志设置。范围与测试见[日志规范](docs/ENGINEERING.md#5-日志与故障可追查性)。

## 完整聊天记录

**即使机器人一句话也没回，聊天记录也要留下。** 在上述采集范围内，群友之间的闲聊、重复发言、没有被选作回复对象的消息都逐条尝试保存。
本地评分、AI 的关注范围和最终是否回复都不参与历史筛选。每个会话有独立文件，按块和块内序号定位。写满一块不会触发回复。

例如，群友约好下午三点见面，机器人当时没有参与。这几句对话仍应留在历史里，之后有人问起时间才有据可查。
保留多久取决于用户设置的清理策略。现有用户黑名单也影响采集，是否拆分为独立的采集和回复设置尚待讨论。

**模型会看到哪些消息？** 普通历史按当前消息截止，按原块原号读取。另可独立附上本账号在同一会话中已确认的 AI 大块。模型不继承 AstrBot 默认对话。交付后兼容层可向平台追加本次问答，不会清空旧对话。详见[历史与平台记录](docs/BASIC_REPLY.md#两类历史和平台记录)。

记录包括解析后的文本、发送者 ID、平台消息标识和接收时间。合并转发渲染为多行时仍按一条计数。
附件只保存解析器提取的元信息。收集范围不含平台未投递或框架提前拦截的事件，不会主动拉取离线
聊天记录，也没有采集机器人发出的回复。指令参数和群聊正文可能含敏感内容，请妥善保管数据目录。

### 配置与升级

在 AstrBot 插件配置面板的「群聊」和「私聊」模块分别设置。全局开关 `runtime.enabled`
默认开启。关闭总开关或群聊开关后停止群聊收集，已有记录保留。
私聊可预设存储参数和默认回看块数。即使旧配置含 `private_chat.enabled=true`，也不会启用私信收集。

| 配置键（相对模块） | `group_chat` 默认值 | `private_chat` 默认值 | 含义 |
| --- | ---: | ---: | --- |
| `enabled` | `true` | 无此项 | 启用群聊处理 |
| `messages_per_group` | 10 | 10 | 每个小块容纳 1～200 条消息 |
| `default_history_blocks` | 2 | 2 | 本轮之前额外展示的原始小块数，0～20，私聊只支持显式读取 |
| `ai_history.default_rounds` | 2 | 2 | 额外展示的已确认问答大块数，0～20 |
| `ai_history.max_rounds / trim_count` | 100 / 1 | 100 / 1 | 按大块清理，每次新增至多一批，清理量 0 只追加 |
| `history.max_messages` | 500 | 500 | 每个会话开始自动清理的条数阈值，填正整数。已有积压可以超过阈值 |
| `history.trim_count` | 1 | 1 | 达到阈值后，每新增一条删除多少条最早的消息。允许 0 至阈值，填 0 只追加 |

若问题是第 8 块第 3 条，`default_history_blocks=2` 会在当前块前附上第 6、7 块。设成 0 仍可保留第 8 块前两条。`ai_history.default_rounds` 独立控制往轮问答副本。每个副本从 B1、M1 独立编号，选中问题引用本地编号，包含采用的普通小块和公开回复，不嵌套往轮。两个回看选项均不触发删除，暂不提供让 AI 主动补查的工具。

**调低阈值或重新开启清理后，每条新消息只触发一批清理。** 假设已有 2000 条，阈值刚改为 500。下表各行均从 2000 条开始。

| 每次清理 | 新增一条后 | 继续写入时 |
| ---: | ---: | --- |
| 0 | 2001 条 | 只追加，需留意剩余磁盘空间 |
| 1 | 2000 条 | 每次删除最早一条，再加入新的一条，总数不降 |
| 3 | 1998 条 | 只要写入前仍达到阈值，每次净减少 2 条 |

想逐步减少积压时可先选 2 或 3，达到目标后改回 1。请按实际需要设置批量。**清理量等于阈值**且刚好存满时，下一条新消息会替换全部旧记录。清理跨块时保留剩余消息的原编号。

**插件收到无效的保留策略时，暂停该侧自动清理并告警。** 例如 `0 / 501`、`-1 / 500`、`500 / -1` 都只追加。修正配置并重新加载后按新设置执行。缺字段的旧配置按对应默认值补齐。群聊与私聊独立处理。长时间只追加或选择过大阈值会增加磁盘占用。

**手动编辑配置时请用 `true` 和 `false`。** 插件也识别整数 0 和 1。总开关或群聊开关无效时停用相应入口。群白名单 `enabled_groups` 填 `[]` 表示允许全部群，填 `["123"]` 表示仅允许该群。裸数字、空白项或混入对象会导致名单无效。白名单、黑名单开关或正在使用的黑名单无效时，暂停群聊处理，修复并重新加载后恢复。未启用的黑名单出错只告警。

指令标记 `group_chat.command_filter.marker_ttl_seconds` 默认 10 秒，范围 1～300 秒。表单的 81 个整数项都有各自上下限，请避免填写小数、布尔值或 `null`。绕过面板直接调用平台保存接口可能发生提前转换，详见[兼容说明](API_COMPATIBILITY.md#配置迁移与事件边界)。

例如将每个群聊会话的清理阈值设为 5 万条、预设回看 2 块，同时将私聊接口的清理阈值设为 500 条、关闭默认回看，
可以在现有配置中修改以下字段。旧配置的 `messages_per_group` 保持原路径。

```json
{
  "group_chat": {
    "messages_per_group": 20,
    "default_history_blocks": 2,
    "history": {"max_messages": 50000, "trim_count": 200}
  },
  "private_chat": {
    "messages_per_group": 5,
    "default_history_blocks": 0,
    "history": {"max_messages": 500, "trim_count": 10}
  }
}
```

`_conf_schema.json` 声明表单。公共读取器 [config_reader.py](common/utils/config_reader.py)
分别校验两个模块的配置。异常值通过 AstrBot 的 `warning` 日志提示具体字段和替代值，关闭详细日志也可见。
插件只纠正本次加载结果，不回写原配置。两个模块共用 [MessageHistoryConfig](common/models/config.py) 管理保留策略。
外部 Web UI 的[候选配置校验](common/utils/history_config_validation.py)仅预留接口，尚未接入。

**旧配置不用手动补键。** 每侧缺少 `default_history_blocks` 时使用 2，显式填写 0 会保留。这两个版本的 AstrBot 都可能在加载插件前把 `null` 补为默认值，想关闭请填 0。若插件首次读取时仍收到越界值、小数、布尔值等无效输入，只关闭这一侧的默认回看并告警。只有调用方显式传入上次配置时才可沿用同侧有效旧值，不能依赖面板重载保留旧值。详见[配置迁移与事件边界](API_COMPATIBILITY.md#配置迁移与事件边界)。

**旧文件保留原样。** 以前的 `message_cache.json` 只有群号或私聊用户 ID，缺少可靠的完整
会话来源。升级后不会继续写入，不会自动分配到某个新会话，也不受新清理规则影响。
要查阅旧版记录，请保留该文件。新仓储只查询按会话建立的 SQLite 文件。

### 会话标识和文件位置

按照 [AstrBot 会话与对话](https://docs.astrbot.app/dev/star/guides/ai/conversations.html)，
历史的 `conversation_id` 使用事件的完整 `event.unified_msg_origin`（UMO），
例如 `default:GroupMessage:123456` 或 `default:FriendMessage:123456`。
同一 UMO 下切换模型对话 `cid` 不会切换历史文件。UMO 缺失、无法读取或类型与入口不符时，
跳过本次存储，不用裸群号、用户 ID 或默认会话代替。

群聊还会独立核对平台实例、会话和群号。OneBot 消息会比对原始事件与包装字段，支持普通群号和
隔离会话的 `发送者ID_群号`。首次确认的群号与会话文件绑定。后续若群号缺失、冲突，或库内归属与
传入会话不符，插件会跳过写入和清理，保留已有记录。

群号相同、平台实例 ID 不同的消息各自存放。若两个机器人共享同一 UMO，仍会使用同一份历史。
在支持[隔离对话](https://docs.astrbot.app/dev/star/guides/listen-message-event.html)的渠道，
开启隔离可能让同群不同成员获得不同的 UMO。切换隔离开关或平台实例 ID 后，旧文件保留，
新消息按事件当前 UMO 写入。

目录遵循 [AstrBot 插件存储规范](https://docs.astrbot.app/dev/star/guides/storage.html)。
插件优先通过 `StarTools.get_data_dir("astrbot_plugin_chat_plus_rebuild")` 获取数据目录。
缺少该接口时可用公开的 `astrbot.api.util.get_astrbot_plugin_data_path()` 加插件名。
已安装框架但目录无权访问时，本次记录失败，不会改到其他目录另写一份。路径使用
`pathlib.Path` 拼接，适用于 Windows 和 Linux。

```text
data/plugin_data/astrbot_plugin_chat_plus_rebuild/
└── full_history/
    ├── group/
    │   └── <群聊 UMO 的 SHA-256>.sqlite3
    └── private/
        └── <私聊 UMO 的 SHA-256>.sqlite3
```

`private` 目录仅在显式写入时创建。与 `full_history` 同级的 `ai_history/group/<UMO 摘要>.sqlite3` 保存 AI 大块和防重登记。两份库独立保留，清理普通记录不代表问答快照或平台记录也会清理。
每个文件名取完整 UMO 的 UTF-8 字节计算 SHA-256，使用 64 位小写十六进制，避免把平台的冒号、
斜线、大小写差异和保留文件名直接带入路径。库内保留会话归属和原始 UMO，访问时核对。
摘要仅用于命名，数据库中的文本没有加密。

### 每条写入与精确清理

每条消息单独提交，未满的小块也写入数据库，重启后可以继续填充。更改小块大小时，下一条新投递
开启新块，已保存的块和块内序号保持原样。清理阈值按消息条数计算，文件的字节大小取决于消息长度、
索引和 SQLite 可复用的空闲空间。删除记录后文件不一定立即变小。

同一事件循环内，同一会话按进入收集器排队的顺序解析、写入。不同会话可并发处理。
顺序以插件收到消息并排队为准，平台时间戳、网络传输顺序和其他进程的调用顺序不参与排序。
磁盘操作在工作线程执行，回调被取消时会等已提交给线程的操作结束后再释放会话锁。

正常写满后，只有该会话收到下一条新消息才清理一次。停收、重启、读历史、改配置都不会触发后台删除。
写入前条数达到或超过 `max_messages` 且 `trim_count > 0` 时，删除最早的 `trim_count` 条，否则删除 0 条。
详细日志开启后，清理提交成功才记录阈值、配置批量和实际删除条数。

同一会话内，已登记且仍保留的消息按机器人账号、发送者和平台原生消息 ID 识别重复投递。
重复消息返回原地址，不触发清理或追加。没有可靠 ID 时，即使正文相同也逐条保留。
旧库中没有登记的历史不会按正文补做去重。

**重投和回执保护默认生效。** 群聊和私聊显式存储共用这两项检查，无需额外配置。
重投命中索引却找不到对应消息或原块时，立即停止本次写入，保留原记录并告警。即使清理阈值和批量都为 1，也不会把该次重投当作新增来清理。
每次写入单独核对提交结果。收到同群同账号的旧回执时，保留当前解析，放弃可疑地址，不再写一次。普通日志报告故障，开启 `runtime.debug_log` 后可查看逐条检查进度。
下一条新消息触发清理时，插件也会先验证这批待删记录的原块。若发现缺块头或序号越界，本次新增和清理都停止。检查只覆盖本次投递及相关记录，不能自动修复已经损坏的库。具体限制见[历史块专项](docs/HISTORY_BLOCKS.md#storage-evidence)。

检查读取计数、索引边界和目标行的身份字段，不把历史正文加载到内存。清理、追加、去重登记和计数更新在同一事务内完成，
失败时一起回滚。若计数异常、磁盘故障或等待写锁超时，本次保存失败并记录警告，不影响群聊回复判断。

例如清理阈值为 10 条、每次清理 3 条、每块 4 条。写入第 11 条前，先删除第 1～3 条。
第一块只剩原编号为 `"4"` 的消息。写入后会话保留第 4～11 条，共 8 条。
旧块只在没有任何剩余消息时才移除，不会为了凑整块而多删。

### 只读历史块与校验

01.2 可以独立将同一次群聊采集结果转换成只读消息。群聊和私聊共用分块和校验规则。已确认地址的历史消息保留原块 ID、原始块内编号和库内序号。无回执时，来源可信的正文可按本地到达顺序保留，不猜地址、不占用相邻块的空位。重复投递沿用原地址，不能拿本次显示的文字覆盖原记录。

独立目录不另存正文。检查时按来源、原块起点和容量、已收与应保留的位置逐项对照。容量 10、收到第 6 条时，第 7～10 条还没到。若第 4 条本应保留却不见了，就有缺口。若已确认前四条被清理，第 5、6 条保留原编号。整块消失与块还在但内容全空也要区分。

公共校验函数只使用传入的数据。新增和重投的回执现可附带 `evidence`，记录该次事务的原始容量、块内保留首位与已收末位、全库实际保留区间及当时进度。回执提交后才交付，正常收集不额外回读正文。

例如 A 块原容量 10，已收到 6 条，清理阈值为 6、每次清理 4 条。把容量调为 4 并重投 A4，返回的原序号仍为 4，此时库尾是 6。新消息 B1 到来才清掉 A1～A4。按原地址复核 A5 可知 A 块保留第 5～6 条，库内保留第 5～7 条。库内进度只能反映正常追加与清理，不能可靠识别换库、回档或原地改写。详见[历史块说明](docs/HISTORY_BLOCKS.md#storage-evidence)。

### 按需回看

公共仓储 [CacheMessageRepository](common/storage/cache_message_repository.py) 默认使用上述
`full_history` 目录。测试可通过 `root` 注入独立目录。每次查询必须明确指定 `scope`
（`group` 或 `private`）和对应的完整 UMO。块 ID 定位小块，`message_id` 是该块内从
`"1"` 开始的字符串序号，`sequence` 是会话内递增的写入序号。清理旧记录后不对剩余记录重新编号。

调试时可从当前事件的 `_chat_plus_history_block_id` 和 `_chat_plus_history_message_id` 观察块地址。
重复投递还可能标记 `_chat_plus_history_duplicate=True`。这些字段只用于观察，缺失不能证明写入失败。
内部查询必须先核实来源，使用 `"group"`、完整 UMO 和准确的块及消息编号。平台原生消息标识另存于 `platform_message_id`。
以下是现有仓储接口，模型尚不能调用这些接口。

| 接口 | 返回内容 |
| --- | --- |
| `path_for(scope, conversation_id)` | 指定会话的文件路径，无需扫描目录 |
| `count(scope, conversation_id)` | 当前会话保留的消息条数 |
| `list_block_headers(scope, conversation_id, *, limit=20, before=None)` | 只读块目录，返回块 ID、起始序号、创建时间、容量和仍有效的首尾消息编号，分页规则与下行相同 |
| `list_blocks(scope, conversation_id, *, limit=20, before=None)` | 默认取最新 20 块，单次最多 100 块，页内从旧到新排列 |
| `find_block(scope, conversation_id, block_id)` | 指定块中仍保留的消息 |
| `find_message(scope, conversation_id, block_id, message_id)` | 指定块内仍保留的单条消息 |
| `find_evidence(scope, conversation_id, block_id, message_id)` | 只读复核原位置、容量、保留范围及可核实的单条投递账号。不读正文。无可靠记录返回 `None`，不据此推断一定被清理。结构或归属冲突时拒绝交付 |

向前翻页时传入当前页第一块的 `start_sequence` 作为 `before`，下一页只包含更早的块。
以下示例从插件入口模块查询当前群聊。先浏览最近 5 块的目录，再按编号取一条正文，并向前翻页。

```python
import asyncio

from .common.storage.cache_message_repository import CacheMessageRepository

async def read_group_history(event):
    repo = CacheMessageRepository()
    umo = event.unified_msg_origin
    page = await asyncio.to_thread(repo.list_block_headers, "group", umo, limit=5)
    if not page:
        return (), None, ()
    newest = page[-1]
    message = await asyncio.to_thread(
        repo.find_message, "group", umo, newest.block_id, newest.last_message_id
    )
    older = await asyncio.to_thread(
        repo.list_block_headers, "group", umo, limit=5, before=page[0].start_sequence
    )
    return page, message, older
```

若查询期间旧消息已被清理，单条查询返回 `None`。这些接口供插件内部按需读取。查询不触发回复，也不会自动填充提示词。

## 新成员加入通知解析

### 文件分工

成员加入功能保持“公共事实解析 + 群聊薄适配”的原子结构：

- `common/parsers/member_join_parser.py`
  - 严格识别 OneBot `group_increase` 事实。
  - 按需补齐成员、操作人、环境和事件时间。
  - 对每个字段独立回退，并构建不带最终分隔冒号的系统 notice。
- `common/parsers/platform_api.py`
  - 封装 `get_group_member_info`、`get_stranger_info` 和 `get_group_info`。
  - 统一处理超时、缓存、API 总额度、JSON 响应和返回 ID 校验。
- `group_chat/entry.py`
  - 仅在总开关开启时，于空消息守卫前做一次无 API 的同步真实性识别。
- `group_chat/pipeline_entry.py`
  - 再次校验可信事实的私有标记和来源 event，并把可信成员 ID 交给黑名单守卫。
- `group_chat/pipeline/parse_member_join_notice.py`
  - 旧分阶段调用方和专项测试保留的兼容适配器；不再是实时主链的直接调用点。
- `group_chat/pipeline/message_parsing_pipeline.py`
  - 实时群聊薄适配：一次读取 source/raw、映射配置后调用公共完整消息编排器。
- `common/parsers/current_message_orchestrator.py`
  - 负责可信事实复核、资料富化、Forward/剩余组件、普通消息元数据、外层 notices 和最终渲染。

公共层不导入 `group_chat`。未来其他消息入口可以直接复用公共事件解析器，不需要复制
OneBot 字段判断、资料回退或 notice 格式化逻辑。

### 平台事实与一次性空消息绕过

`enable_member_join_parsing` 默认关闭。开启后，可信事实必须同时满足：

- 平台名精确为 `aiocqhttp`。
- raw `post_type=notice`。
- raw `notice_type=group_increase`。
- raw `sub_type=approve|invite`。
- raw 与 AstrBot event 同时存在的成员、环境、机器人 ID 不冲突。
- 新成员不是机器人自身。

`TrustedMemberJoinEvent` 的类型本身不构成信任。事实还必须携带公共解析模块写入的私有
verification token，并绑定提取它的同一个 event；自行构造或跨事件复用的事实无法生成
系统 notice，连最终异常兜底也会重新核对来源 event。

可信加入事件只绕过当前这一次空消息守卫，下一条普通空消息仍会重新检查并按原逻辑丢弃。
历史收集和回复都遵守黑名单，回复还受指令过滤和 `_has_send_oper` 限制。
高优先级历史收集在解析时可能查询资料。关闭入群解析后不会扫描入群通知事实。

### 配置映射

`group_chat.message_parsing` 原有 12 个外层行为开关保持不变：

```text
include_sender
include_timestamp
include_environment
include_group_role
enable_member_join_parsing
include_member_join_operator
include_member_join_self_id
include_at_group_role
include_poke_group_role
include_reply_group_role
include_reply_group_name
include_reply_group_id
```

此外新增独立子分区 `group_chat.message_parsing.forward_message`，其中 21 个字段只控制
Forward 节点内部，不会覆盖外层普通消息、当前 Reply/At/Poke 或成员加入配置：

```text
enabled=true
fetch_missing_content=true
max_nesting_depth=3
max_nodes=100
max_components_per_node=200
max_rendered_chars=40000
include_structure_markers=true
include_node_sender=true
include_node_timestamp=true
include_node_environment_name=false
include_node_environment_id=false
include_node_group_role=false
include_node_system_notices=true
include_at_group_role=false
include_poke_group_role=false
include_reply_sender=true
include_reply_timestamp=true
include_reply_group_role=false
include_reply_environment_name=false
include_reply_environment_id=false
parse_structured_member_join_notices=true
```

读取层与解析层都会做防御性硬夹紧：嵌套深度 `0..10`、单块节点 `1..200`、单节点组件
`1..500`、单块渲染字符 `1000..100000`。新结构存在时拥有绝对优先级；只有它完全缺失时，
读取器才按 `message_parsing` 旧扁平键 -> `group_chat` 旧扁平键 -> 插件顶层旧扁平键的顺序，
兼容 `enable_forward_message_parsing` 与 `forward_max_nesting_depth`。显式 `false`/`0` 不会被
低优先级旧值覆盖，形态错误的新子对象则使用完整默认值并阻断旧值反向接管。

Forward 内 At、Poke、Reply、媒体和身份组件当前是遇到即解析，没有为每一类组件再设置独立
总开关；现有选项控制补取、结构、时间、环境、身份和 notices 等显示细节。
`fetch_missing_content` 只控制缺失 Forward/Reply 正文补取，不是名称/身份 API 富化总开关；
每条消息 30 次 API 总预算仍是代码硬限制，尚未做成配置项。

成员加入功能复用其中的现有前缀开关：

- `enable_member_join_parsing`：功能总开关，默认关闭。
- `include_sender`：显示新成员名称和 ID。
- `include_timestamp`：显示事件时间。
- `include_environment`：显示环境名称和环境 ID；在加入事件中不依赖 `include_sender`。
- `include_group_role`：尝试显示新成员和操作人的当前环境身份。
- `include_member_join_operator`：显示邀请操作人或审批操作人。
- `include_member_join_self_id`：显示接收通知的机器人账号 ID。

### 资料富化、缓存和失败回退

参与者名称按“最新环境成员资料 -> 事件已有名称 -> AI 自身名称（仅命中自身时） ->
陌生人资料 -> 未知用户”回退。名片若只是用户 ID，会继续尝试后面的真实 nickname；身份
只信任环境成员资料，查询失败时直接省略。用户 ID、环境名称、环境 ID、事件时间和机器人
ID 各自使用独立占位，一个字段失败不会抹掉已经确认的加入事实。

资料响应若明确返回错误的 `user_id`、`group_id` 或 `self_id`，该资料会失败关闭并只让
对应字段回退；JSON 字符串响应可以解析，空 `data` 字段不会覆盖顶层已有的有效资料。

成员、不同操作人、环境三条独立支路只有在共享 API 额度足以覆盖全部潜在调用时并发；
额度不足时保持“成员 -> 操作人 -> 环境”的串行优先级。每个参与者内部仍保持成员资料
优先、陌生人资料最后回退的顺序。所有调用共享 `api_call_count=30` 硬上限，并使用：

- `group_member_cache`：有 `self_id` 时键为 `(self_id, group_id, user_id, "no_cache")`。
- `stranger_info_cache`：有 `self_id` 时键为 `(self_id, user_id, "no_cache")`。
- `group_info_cache`：有 `self_id` 时键为 `(self_id, group_id, "no_cache")`。

缺少 `self_id` 时会退回不含机器人账号维度的兼容键，因此只有提供 `self_id` 才能严格
隔离多机器人账号缓存。

### 冒号边界与 ID 语义

成员加入 notice、At 说明和 Poke 说明都只追加到独立系统前缀末尾的结构冒号之前；代码
不会搜索、匹配或改写用户正文里的冒号。加入事件通常没有正文，因此最终结果可以只有
可信结构化前缀及末尾冒号。普通消息继续按原来的元数据与正文流程处理。

`[机器人ID]` 只表示接收该 OneBot 通知的机器人账号 `self_id`，不是新成员 ID、操作人
ID 或环境 ID；当前没有独立机器人名称字段，也没有机器人名称富化查询。`[环境ID]` 也
不是用户 ID。未来提示词阶段必须把这两种 ID 的语义明确告诉模型；当前所谓系统 notice
仍只是 `_chat_plus_parsed_message` 中冒号左侧的可信结构化元数据，不等于已经构建真正的
LLM system-role 提示词。

## 其他当前解析能力

Poke 功能始终被动执行：只有当前顶层结构化 Poke 槽位，或当前顶层 Plain/Text 中明确的
Poke 保留标记会触发解析；平台 raw notice 只作为真实性证据，不能脱离顶层内容单独生成
事件说明。`include_poke_group_role` 只控制双方当前群身份，`(你)` 不受该开关影响。

### Forward 与剩余正文组件

群聊消息解析子管线只做薄适配，公共完整编排器固定按以下顺序运行：

```text
Reply -> At -> Poke -> 成员加入
      -> 当前主消息顶层 Forward 原位展开
      -> 图片、文件、语音、视频等剩余通用组件原位展开
      -> 当前消息元数据 -> 外层系统前缀 -> 最终渲染
```

实时群聊入口是 `group_chat/pipeline/message_parsing_pipeline.py`；旧
`expand_forward_messages.py` 与 `expand_remaining_messages.py` 只保留给旧分阶段调用方和专项测试。
真正的顶层逐槽扫描位于 `common/parsers/current_forward_chain_expander.py`，节点解析则拆分在
`forward_source_reader.py`、`forward_fetcher.py`、`forward_node_normalizer.py`、
`forward_node_identity.py`、`forward_chain_parser.py`、`forward_at_parser.py`、
`forward_poke_parser.py`、`forward_notice_parser.py`、`forward_formatter.py` 和
`forward_node_parser.py`。`forward_parser.py` 只保留公共门面、递归保护与节点级编排；
`forward_parser_legacy.py` 是当前未导入的迁移备份，不属于运行链。

公共结构化入口 `parse_current_message(...)`、兼容字符串入口 `parse_current_message_text(...)` 与
群聊实时薄适配使用同一套公共 Forward 展开器、同一份 `parse_context` 和相同的完整阶段顺序。
包装消息链、source 快照和 OneBot raw 链不会互相拼接；顶层 Forward 优先按转发资源 ID 配对，
无 ID 时仅在数量一致、已知 ID 无冲突且无跨槽错位证据时按序号兼容。已配对候选再按信息量
选择，内联节点优先于只有 ID 的版本。原始组件、raw 数据和 `message_str`
均保持不变，解析只修改工作链副本中的当前槽位。

转发节点内部的 Plain、多个 At、Poke、Reply、图片、文件、语音、视频、结构化历史
`group_increase` 和嵌套 Forward 都逐槽原位处理。At 目标为 AI 时名称后追加 `(你)`；Poke
始终按历史、未验证组件处理，正文原位保留 `[ComponentType.Poke]`，说明放在该节点自己的
结构冒号左侧；普通文字绝不会被提升为历史成员加入事件。Reply 内部产生的 notice 也只进入
Reply 自己的结构前缀，不会泄漏到外层当前消息前缀。

节点元数据、系统说明和正文一直以结构化字段分离，最终由 formatter 生成唯一冒号，不搜索
正文、URL、引用内容或用户文字中的冒号。节点元数据、notice 与结构标记全部关闭时直接返回
正文，不制造孤立的 `[转发节点]:`。单节点、单槽位、动态代理字段、API 或日志异常都只在局部
降级；循环、深度、节点数、组件数和字符数超限均输出明确占位或截断说明，后续兄弟节点继续解析。

Forward 候选完整度评分最多采样 8 个节点、每节点 8 个组件，不会在正式节点/组件限制前复制
未知大小的容器；无 `type` 节点识别也不会调用动态 dict 子类可能覆写的 `__contains__`。
普通、Reply、Forward 工作链共享 `component_fallback.py`：异常 dict 子类先尝试从内建存储恢复
`type/data`，恢复失败或具体 handler 异常时只替换当前槽位并继续后续槽位。

只有 ID 而没有内联内容时，可按配置调用 `get_forward_msg`，失败后再尝试 `get_msg`；请求携带
可用 `self_id` 进行多账号路由。`forward_cache` 和 `message_cache` 的键均包含
`(self_id, message_id)`，活动路径集合则分别保护 Forward ID、内联对象和 Reply message ID。
活动路径与普通缓存分离，因此自引用和 A↔B 循环会停止当前递归槽位，而同 ID 的兄弟节点仍可
复用缓存并分别渲染。所有发送者、Reply、At、Poke、成员加入、Forward 与身份槽位查询共同受
每条消息 30 次插件 action 调用硬上限约束；AstrBot 适配器和上游预处理自行发出的请求不在此计数内。

图片、文件、语音和视频现已在群聊公共完整消息链真实接入，但公共媒体解析器仍只提取 URL、文件名、
path、ID 等元信息，不做图片理解、OCR、语音识别、视频理解或文件内容下载。

### 附件与 AI 工作区的规划边界

现有群聊历史只保存媒体元信息的文本表示。框架可能已预处理图片和音频，但 Chat Plus 尚未建立可持久取回原件的索引。
当前的 `safe_ref_text` 会把 `base64://` 形式展示为长度，其他长引用可能保留前段，历史文本仍需妥善保护。
已有的历史条数和清理量只适用于消息记录。当前配置面板没有下列附件选项。

计划对每处附件分配编号，在原来的图文位置呈现图片、说明或占位。收到后按权限尽快保存到各会话接收区，
按类别和时间清理。AI 可按号取原件，在本会话的受限目录或已配置沙盒内整理成果、维护说明，再用发送工具交付。
群聊和私聊将分别设置接收、图述、配额、清理顺序及提醒。私聊事件仍保持未接入。
开发顺序及验收见 [M01–M08](docs/MEDIA_RESOURCES.md)，平台差异见 [API 兼容说明](API_COMPATIBILITY.md#媒体与工作区兼容设计)。

## 验证与交接

当前 `2.0.0-beta-1` 的验证结果见[交接记录](HANDOFF_MEMORY.md#当前验证状态)和[发布计划](docs/RELEASE_2_0_TEST.md#first-test)。下方保留历次版本的验证边界。

**2026-12-28 2.0.0a1 复验通过。** Windows 和 Python 3.14.2 下，601 项本地测试、245 个 Python 文件的无写入编译、167 个配置默认值对照和 81 个整数范围检查全部通过。AstrBot 4.30.4 在隔离目录成功安装本地 ZIP，保存并重载配置，卸载后保留设置。使用解包后的模块、替身模型和模拟发送端复验了串行回复。详见[复验记录](docs/RELEASE_2_0_TEST.md#first-test)与[包校验值](docs/RELEASE_2_0_TEST.md#交付包与回退)。

在插件根目录运行 `python -B -m unittest discover -s tests -t ..`，保持包内相对导入并关闭字节码
写入。最新验证记录见 [当前验证状态](HANDOFF_MEMORY.md#当前验证状态)。
历史配置测试检查两个模块各自的表单、不可变模型、统一读取和边界值。修改消息策略时还需验证
跨会话隔离、逐条写入、重启后续写、跨块清理、清理后的定位和向前翻页。

2026-12-27 已增加串行队列、工具协议、两类历史、权限、压缩和配置回归。可在能导入本地 AstrBot 4.30.4 的独立解释器内，从工作区根目录运行 `python -B -m astrbot_plugin_group_chat_plus.tests.astrbot_compat_smoke`，加载实际唤醒、调度、内置群记录和发送管线。试验使用临时目录和模拟提供商，不访问真实群。结果与限制见[当前交接](HANDOFF_MEMORY.md#handoff)。

2026-12-24 在 Windows、Python 3.14.2 上复验，532 项本地测试通过，210 个 Python 文件编译通过，54 个配置叶子默认值一致。新增覆盖重投缺块头、后续清理、回执错配及提交后报错。临时库及事件替身未覆盖完整 AstrBot、真实协议端、桌面版或模型。

2026-12-23 在 Windows、Python 3.14.2 上复验，513 项本地测试通过，209 个 Python 文件编译通过，54 个配置叶子默认值一致。覆盖异步解析换账号、回执丢失、原块改容量、重投、裁剪和并发快照。临时库及事件替身未覆盖完整 AstrBot、真实协议端、桌面版或模型。

2026-12-20 在 Windows、Python 3.14.2 上复验，468 项本地测试、197 个 Python 文件无写入编译和 54 个配置叶子默认值对照通过。新增测试覆盖两侧回看配置、原块对齐、缺失和裁剪，用临时 SQLite 检查群私历史。校验函数单独执行，未连接真实平台或模型。

2026-12-19 在 Windows、Python 3.14.2 上复验，444 项本地测试通过，185 个 Python 文件编译通过，52 个配置叶子默认值一致。新增单条消息回执与两档日志测试，使用临时 SQLite、模拟事件和内存日志，未连接真实平台。

2026-12-18 在 Windows、Python 3.14.2 上复验，423 项本地测试通过，180 个 Python 文件无写入编译通过。
配置表的 52 个叶子默认值与空配置、显式默认配置两种加载结果一致。此次只更新文档与架构图。

2026-12-16 全量本地测试 423 项通过，180 个 Python 文件无写入编译通过。用 AstrBot 4.30.4
的配置默认值生成逻辑核对了 52 个配置字段。回归覆盖零清理跨过 500 条、并发写入、任务取消、
配置刷新、插件重载、重复投递、来源冲突、计数异常和事务回滚。两个安装名隔离加载时均只注册群聊回调。

2026-12-15 在此次存储改造之前，4.30.4 兼容复核曾通过 339 项本地测试和 158 个 Python 文件的
无写入编译。另用框架转换函数、真实组件和模拟协议端对照了 6,430 组短消息，覆盖查询成功与失败的
顺序和关键字段。这批对照独立于测试计数。此前的 2040 个可解析函数调用静态审计也属于历史记录。

本地测试和部分 4.30.4 源码的隔离执行未覆盖完整框架或真实 OneBot 连接。真实
`group_increase`、Forward/Poke 事件，NapCat/Lagrange 版本差异，多机器人账号路由、不同
适配器的 raw/组件包装形态和特殊动态代理仍需在真实平台观察；提示词、LLM、回复发送也仍未
接入。完整架构、调用链、缓存键、验证边界和推荐阅读顺序见 `HANDOFF_MEMORY.md`。

公开 API 的官方文档依据、内部兼容点、备用顺序和最终降级输出，见
[公开 API 与多层兜底约定](API_COMPATIBILITY.md)。当前主链和指令/空消息入口共用公开
getter 优先的读取器；组件、平台查询、链级备用和最终文本化分别保留独立降级边界。

维护时特别注意这些规则：

- 公开 getter 的空链是明确结果，不读取旧包装链覆盖它；OneBot At/File 唯一对齐恢复是独立的
  可选步骤。raw、包装来源和工作链不混写，恢复失败继续原链。
- 平台入口优先官方指南展示的 `event.bot.api.call_action`，旧 `bot.call_action` 保留作为入口
  不可用时的备用。一次请求失败不隐式换入口重发；标准参数及兼容变体都消耗同一 30 次额度。
- OneBot 群名走精确 `get_group_info`；失败/额度满不借 `get_group()` 绕过限制。其他平台或
  无 action 的旧事件保留 5 秒超时的 `get_group()`，但无法精确观察其 SDK 内部请求数。
- 专用阶段、逐槽处理、类型占位和常规渲染都可以独立降级；最后由独立文本读取保留可读文字，
  坏槽位明确占位。备用不重新请求已失败的 handler，不把缺失身份、时间或通知当成已验证事实。
- `forward_parser_legacy.py` 只是未导入的迁移参考；实际备用位于当前公共解析器、阶段边界和
  最后文本化中。旧分步入口仍复用公共实现，不能把它们当作另一条实时主链。

### AstrBot 4.27.3 -> 4.27.5 兼容性复核（2026-09-08）

以下按日期保留当时的源码版本和验证数字。当前基线与适用条件见本文开头。

本轮以原基线 4.27.3 对照本地 `Reference materials/AstrBot-4.27.5`。从官方 v4.27.3 获取的
组件定义、消息事件类、aiocqhttp 适配器和预处理阶段源码，与本地 4.27.5 忽略换行后相同；
没有发现这四处消息接口的升级回归。4.27.4 的音频格式修复会检查文件实际格式，不再仅凭相同
扩展名跳过转换。`should_call_llm(True)` 的禁止默认 LLM 语义与参考源码一致。

本次已修复标准插件目录下的包导入失败、原生消息 ID 的跨会话指令标记污染、空包装链未尝试
公开 getter、组件导入未使用公开 API，以及 OneBot 丢槽和时间来源问题。内部导入改为相对导入，
可以按 `data.plugins.<安装名>.main` 加载；组件逐类读取公开 API，保留字典和通用对象回退。

OneBot 只在包装链与 raw 可唯一对齐时原位补回缺失 At/File，不修改来源、不额外调用 API；
STT 改类型、文字改写、同名文件歧义或超过 512 槽位均保留包装链。仅删除 At/File 的上游插件
行为与适配器丢槽无法区分，使用此类插件时需联调确认。当前消息读取 raw.time；顶层包装引用
通过共享 get_msg 缓存核实原始时间，仍受 30 次调用上限约束，失败时保留正文并显示未知时间。

从插件根目录运行测试：

```powershell
python -B -m unittest discover -s tests -t .. -v
```

截至 2026-09-09 的历史记录为 219/219 项测试通过，包括两个任意安装名的独立进程加载、公开组件缺失、平台文档参数、
入口连续降级及主逻辑/备用同时失败的输出回归，以及回复派发骨架的扁平打包、拒绝边界和
异常隔离回归。132 个 Python 文件无写入编译通过。这是源码
对照和本地替身验证，未启动真实 AstrBot/OneBot，也未接入 LLM 或回复发送。

本段保留当时的兼容记录。开发交接以[最新交接记忆](HANDOFF_MEMORY.md#handoff)和实际代码为准。
开发者的交接笔记与将来机器人在不同会话间可访问的记忆分开管理。

### AstrBot 4.28.2 兼容性复核（2026-10-13，历史记录）

本轮读取 `Reference materials/AstrBot-4.28.2` 的版本定义、公开导出、事件/组件、加载器、
唤醒/预处理/执行阶段、aiocqhttp 适配器与随附官方指南。当前使用的公开 getter、配置、组件、
`event.bot.api.call_action` 和回复骨架入口仍可对接；未发现必须迁移的公开接口变更。
旧 At/File 恢复、raw.time 与顶层 Reply 校时仍有必要，不能因升级删除。

同时复现并修复了三个既有逻辑缺口，不将它们归因为 4.28.2 新引入的回归：

- 群身份只采信明确群成员资料和 `get_group_member_info`。AstrBot `event.role` 表示框架权限，
  不能把默认 `member` 或全局 `admin` 当成 QQ 群身份；资料不足时保持未知。
- 当前发送者/机器人身份槽位传递共享 `parse_context`；登录资料走统一 `fetch_login_info`，
  带可用 `self_id`，缓存成功与失败，并拒绝失败响应或其他账号的资料，避免绕过 30 次预算。
- Forward 在信息量选优前核对资源 ID；适配器丢掉前面的无效 Forward 后，不再把前一条 raw
  的正文塞进后一条转发。无法可靠配对时保留当前组件，继续既有补取/占位逻辑。

新增 24 项回归（群角色 6、身份预算与账号隔离 13、Forward 配对 5），全套由 219 项增至 243 项。
另抽取 4.28.2 部分真实源码方法，在最小依赖替身下执行 getter、extras、默认 LLM 开关与日志
代理路由检查。完整 AstrBot 导入因缺少 `deprecated` 等依赖未完成，未安装依赖或启动服务，
因此这些结论属于源码核对与本地回归，不是实机端到端验证。

4.28.1 后原图附件不再被预处理清理，但音频临时路径仍可能在后续清理。当前只输出媒体元信息；
未来若把媒体交给异步回复/持久化队列，必须另行安排文件生命周期。公开日志代理已经能按调用
模块识别插件，现有 `astrbot.api.logger` 路径无需替换。

### AstrBot 4.29.3 兼容性复核（2026-10-30，历史记录）

当时以 `Reference materials/AstrBot-4.29.3`（`astrbot/__init__.py` 与 `pyproject.toml` 均为
4.29.3）重查版本定义、公开导出、事件与组件、插件加载器、唤醒/预处理/执行阶段和 aiocqhttp
适配器。结论是现有公开 getter、`AstrBotConfig`、组件导入、`event.bot.api.call_action`、
`should_call_llm`、`_has_send_oper`、处理器注册（含 `priority`）和回复骨架入口全部仍可对接，
没有必须迁移的公开接口变更；适配器里 At/File 富化失败丢弃该段、`abm.timestamp` 取转换时刻的
证据仍在，因此旧的 At/File 恢复、`raw.time` 与顶层 Reply 校时不能删。

新发现三条 4.29.x 行为（旧文档未记录）：插件 metadata 强校验 `name/desc/version/author`；
`astrbot_version` 按 PEP 440 硬门禁，不满足抛 `PluginVersionUnsupportedError`；metadata `name`
必须是合法 Python 标识符。本项目三项均满足（`>=4.16.0`、四项齐全、合法标识符）。另外图片经
预处理后 `component.file/path/url` 全为本地路径，音频会转 wav 并可能被 STT 改写，媒体字段
不能再当作原始 URL。

当时的 263 项测试全部通过。完整
AstrBot 导入因缺少 `deprecated`、`sqlmodel`、`greenlet`、`apscheduler`、`loguru`、
`opentelemetry` 等第三方依赖未完成，本轮结论属于源码核对加固有本地回归，不是实机端到端验证。
