# Chat Plus 重构版 · AI 接手记忆

<a id="handoff"></a>

## 当前接手摘要（2027-01-01）

**图标与参考资料。** 本轮使用[扁平图标](logo.png)，运行代码、配置和数据格式与前一份内部构建一致。[目录地图](#目录地图)区分 2.0 主线与同名的 1.0 维护版。新增 AstrBot Desktop 4.30.5 源码，1.0 参考已更新至 `V1.2.4`。两者的用途、验证范围及源码入口见[参考材料](#参考材料)。

**当前是 2.0.0-beta-1 群聊文字测试版。** 用户确认优先实现从接管到最终文字交付的最小完整链路，又明确要求参考旧版强制排队。现在应先看[运行手册](docs/BASIC_REPLY.md)、[首测计划](docs/RELEASE_2_0_TEST.md#first-test)与[验证状态](#当前验证状态)。完整工作包与媒体路线仍按步骤单独讨论。没有切到真实群，未向外发布。

**工作目录与版本管理**　`D:\new-test\` 仅用于开发和验证，Git 由用户在其他位置手动管理。接手时直接核对[目录地图](#目录地图)、[当前入口](#当前入口调用链)和实际文件，保留已有修改。这里不执行 Git 操作。旧记录中的分支和提交号只供追溯当时的工作。

**版本与安装包**　用户确定本轮统一为 `2.0.0-beta-1`，按原文保留小写 `beta`。版本以 [metadata.yaml](metadata.yaml) 为准。首测前的图标、兼容修复和说明合并在[同一条更新日志](CHANGELOG.md)中。安装看 [README](README.md)，解析与迁移看[技术手册](TECHNICAL_REFERENCE.md)。`dist/` 顶层为[当前包](docs/RELEASE_2_0_TEST.md#交付包与回退)，`dist/archive/` 只保留旧构建作复验。安装包已包含[排队说明勘误](docs/BASIC_REPLY.md#串行排队)。

1. **准入与事件**　原有合法群消息逐条留档。采集名单为空表示不额外限群，接管名单为空则完全不接管。只有 `group_chat.takeover.enabled` 和 `groups` 明确启用才竞争。`reply.enabled=false` 仍会拦截。要退出请关接管并重载。默认不启用回复、接管或外部工具。
2. **严格串行**　按当前机器人与完整 UMO 排队，使用公平锁并限制等待名额。轮到后刷新历史，超时或队满只保留入站记录，绝不越过上一轮。后入队的消息不会被当前轮预读。没有并行融合或中途插入。1.0 维护版的超时处理已变，见[两版排队差异](#chat-plus-maintenance)。
3. **决策**　只接入已确认新写入、可定位、有顶层文字的单候选。先核实原地址、必要时恢复内存并复验，再评分。AI1 用原生工具反复更新绝对分数与建议，AI2 通过 `send_text` 决定是否提交一次发言。不会把模型裸文本当作公开回复。两个角色均可手选模型/人格，默认用当前 UMO 实时选择，摘要无人格。保留完整工具组，压缩只动早期工作过程。
4. **平台接线**　通过 `should_call_llm(True)` 禁用默认调用，只在自己处理器结束前停止非中心事件的后续传播。中心仍在同一原始事件，低优先级返回 `LLM_RESULT`。4.30.5 和 4.30.4 均有隔离的最终响应派发和插件工具作用域适配，见[接口记录](API_COMPATIBILITY.md#群聊被动回复兼容设计)。平台前置过滤器、等待器和第三方主动请求无法被默认开关全面控制。
5. **两类历史**　原 `full_history` 不迁库。`ai_history` 独立管理动作状态与每轮唯一大块。普通历史沿用原位置，AI 副本内从 B1、M1 编号。仅保存本轮采用的普通块、指向选中问题的索引及确认的公开答复。模型过程、思考字段与签名只在本轮内存里使用。模型提示不带入平台旧对话。平台发送调用返回、AI 大块确认后，默认向归属核实且未切换的当前对话追加选中提问和最终公开答复，详见[平台记录](docs/BASIC_REPLY.md#两类历史和平台记录)。发送后钩子不证明设备收到。
6. **测试与交接**　616 项本地测试通过。已在工作区 `dist/` 生成[候选 ZIP 和校验文件](docs/RELEASE_2_0_TEST.md#交付包与回退)。两版宿主均已完成全新安装、分别从三份归档包手动替换及重载图标检查。真实调度及权限包装搭配替身模型、模拟发送端已通过。真实联调前需单独确认测试群和账号、采集范围、插件组合、平台与协议端版本、费用上限和回退方式。不得按旧计划直接部署或发给第三方。

**暂缓**　私聊事件和自动组装、其他插件请求注入、主动查旧历史工具、媒体原件、分段循环、新消息中断重判、多候选融合和长期学习。私聊有独立配置与显式历史接口。全插件详细日志只用 INFO，禁止记录正文和密钥。

## 2026-12-24 接手摘要（历史快照）

<details>
<summary>展开 2026-12-24 的早期方案与验证记录</summary>

本节保留接入回复链路前的记录，部分平台说明后来补充过。文中的版本、待办和测试数只反映对应阶段。接手请看[当前摘要](#handoff)、[入口调用链](#当前入口调用链)和[验证状态](#当前验证状态)。

**当时的目标**　原计划在 2026 年 12 月 31 日前向测试者交付首个可运行版本。计划起点为 12 月 23 日，代码基线核实于 12 月 24 日。参见[原定排期](docs/RELEASE_2_0_TEST.md#schedule)与[发版检查](docs/RELEASE_2_0_TEST.md#release-check)。01–23、M01–M08 仍保留在完整路线中。

**当时的建议**　先讨论指定群内点名加文字、一个模型、单条公开回答或沉默，再用可计数替身验证接管、让行和单次交付。后来已完成[05 的隔离试验](docs/RELEASE_2_0_TEST.md#first-test)，实际接入双阶段模型。真实群、费用及分发仍需单独确认。

**2026-12-24 的代码状态**　01.2 之后已接入接收依据、仓储证据与原地址只读复核，修复了重投误清理和首次绑定前回执错配。参见[实际调用链](#当前入口调用链)、[本次验证](#当前验证状态)和[故障处理](docs/HISTORY_BLOCKS.md#storage-evidence)。当时 `metadata.yaml` 为 `0.0.0`，回复入口只记日志，尚无跨事件缓存、自动纠正、评分、模型、发送或私聊事件。

| 从哪里接手 | 已有结果 | 可核对的依据 |
| --- | --- | --- |
| 此前基础 | 群聊解析、逐条入库、01.1 单条交接和 01.2 只读模型已具备。群私分开配置，私聊不监听 | [当时的实现与待办](#2026-12-24-的实现与待办) |
| 12 月 23 日代码 | 解析后、写入前建立接收依据，新增与重投在同一事务核对原块和实际保留范围，可按原地址只读复核 | [证据字段与限制](docs/HISTORY_BLOCKS.md#storage-evidence)，当时通过 513 项测试 |
| 12 月 24 日代码 | 拒绝缺原记录的重投，清理前检查整批原块，核对目标行和单次提交的原回执，防止回执错配和提交后误重试 | [本地验证](#当前验证状态)，532 项测试通过，未做真实平台联调 |
| 当时的文档 | 排定 2.0 首测日程，保留完整路线。已让未继承对话的接手者分别核对开发导航和人读版，补清采集范围、平台试验边界与计数方法 | [人读版](PLAN.md)和[首测检查表](docs/RELEASE_2_0_TEST.md#release-check)，尚未签收发版 |

**当时的单模型试验设想（已由双阶段方案替代）。** 先确认“指定群内真实点名加完整文字、只依赖本条、最多答一条或沉默”是否符合首测预期。再说明并单独确认开发工作包 05 的文字隔离试验，先量宿主基线，再测接管、沉默、重投、其他插件显式请求冲突和超时。由替身和可控发送端计数，正常回答预期为本插件模型 1 次、默认模型 0 次、总交付 1 条，沉默或超时总交付 0 条。见[完整计数表](docs/RELEASE_2_0_TEST.md#first-test)。本步不含多候选调度、附件寿命或真实付费请求。验收后记录结果和阻塞，再按[日程](docs/RELEASE_2_0_TEST.md#schedule)讨论下一项，不能按日期自动跳步。

**必须保留的两项保护。** 命中投递索引却缺消息或块头时，在清理前终止。新投递触发清理也要先检查本批原块，防止下一条消息删掉受损记录。确认投递冲突已回滚时，群聊记录 `failed`。公共收集每次提交独立创建 [HistoryWriteAttempt](common/storage/history_write_attempt.py)，核对发送者、原生 ID、账号和来源。成功提交后只接受该次登记的原回执。错交、丢失或提交后抛异常时保留解析和 `unknown`，不补地址、不重写。私聊显式接口失败返回 `None`。没有全库扫描或损坏记录修复。

**用户已明确纠正顺序。** 首次本地逐条判断之前，必须核实本次判断依赖的全部消息和状态。必要时按原地址只读补查、纠正内存并复验。不能先算权重、置信度、有效条数或更新用户统计，再补缺失消息。恢复不新增发言次数，已确认裁剪不复活。正常命中不重复读取正文。放行后再给 AI 补充前 N 个旧块，两个范围不可互相代替。

**已修复历史清理与异常配置。** [清理阈值和批量](TECHNICAL_REFERENCE.md#配置与升级)群私独立。每次去重通过且确实新增一条时，若写入前已达阈值，只删配置的那一批。已有 2000 条调成 500/1 后，新增仍有 2000 条，改为 500/3 后再新增才降到 1998 条。策略错误只追加，准入范围不明暂停群聊。旧版一次追删与非法清理量恢复 1 的规则均已废止。2026-12-21 的修复未迁库。现在以实际提交和保留边界为准，禁止按配置阈值倒推裁剪位置。

**用户确认的分工。** Chat Plus 自行管理历史、处理状态和模型上下文。AstrBot 负责安装与加载、配置、事件传递、模型通道、工具与其他插件兼容、平台发送适配。模型提示不继承宿主默认对话历史。发送后的平台记录见[当前运行手册](docs/BASIC_REPLY.md#两类历史和平台记录)。共享分块和校验放在 `common`，两侧独立读取参数。将来私聊也按自己的设置积攒和回看原块，私聊标签、事件和判断链路另议，禁止直接挂载。

**每一步先向用户说明，再讨论细化，明确确认后才实施。** [分步计划](docs/IMPLEMENTATION_PLAN.md#每一步先讨论再确认)是总纲。主线、媒体专项及拆出的独立子步骤都要讲清本步目标、范围、取舍、失败处理和验收例子。每步至少讨论一次。上一步完成后提出下一步，不能凭交接里的建议或用户要求整理文档就开始开发。

接手先读 [AI 开发入口与任务输入](AGENTS.md)、[当前入口调用链](#当前入口调用链)、
[当前验证状态](#当前验证状态) 和 [技术手册的运行边界](TECHNICAL_REFERENCE.md#当前运行边界)。实测与计划分开登记。
后文按日期保留旧快照，当时的路径、测试数字和“当前”只对应记录日期。若有冲突，先核实安装版本和磁盘代码。

本次工作区根为 `D:\new-test`，插件和只读 `Reference materials` 同级。以下本机路径只供定位。
换机器时从实际工作目录、插件目录和宿主数据接口重新定位，禁止写入运行逻辑。参考目录内另有同名旧版，不在其中修改。

| 接手事项 | 早期记录及后续补充 |
| --- | --- |
| 2026-12-24 项目快照 | 源码目录 `D:\new-test\astrbot_plugin_group_chat_plus`。元数据名为 `astrbot_plugin_chat_plus_rebuild`，版本 `0.0.0`。普通扫描、首次按名加载、配置名和数据目录的区别见 [加载说明](API_COMPATIBILITY.md#配置迁移与事件边界) |
| 参考基线（后补） | 原版基于 AstrBot 4.27.3，历史复核 4.27.5、4.28.2、4.29.3。当前只读参考 `Reference materials\AstrBot-4.30.5` 的 `astrbot/__init__.py` 与 `pyproject.toml` 均为 4.30.5 |
| 协议适配 | 已重点处理 OneBot/QQ。其他平台保留通用能力和备用，未逐一实测。框架版本声明 `>=4.16.0` 也不能作为全版本通过证据 |
| 部署目标 | 先按官方 Python 源码版开发，4.30.5 和 4.30.4 要求 Python ≥ 3.12。Linux、Windows、macOS 分开验收。官方 Windows 桌面版另测安装与便携发行包、托管后端、依赖、数据路径、升级及重载。第三方封装和手机端不在当前范围 |
| 实际出口 | `CurrentMessageParsingResult` -> `ParsedMessageResult` -> `MessagePipelineResult`；ready 消息再打包为扁平 `GroupChatReplyInput` 派发到回复路径骨架，结果仍返回到 `GroupChatReceiver.handle_message` |
| 完整入站历史 | 每个 UMO 一个 SQLite 文件。群聊自动写入 `full_history/group`，私聊显式接口写入 `full_history/private`。两侧默认清理阈值 500 条、每次清 1 条，清理量 0 仅追加，积压可超过阈值 |
| 消息边界 | 群聊指令和已回应消息也可收集，受启用范围、黑名单和有效 UMO 约束。未订阅私聊事件。历史不自动进入上下文。提示词、LLM、回复生成、发送和等待机未接入 |
| 媒体边界 | 已按原槽位提取图片、音频、视频和文件的元信息。暂无原件持久化、附件索引、按号读取、视觉或图述、工作区及资源配额。新设计见 [M01–M08](docs/MEDIA_RESOURCES.md) 与 [资源图](docs/media-resources.svg) |
| 本地验证 | 2026-12-24 在 Windows Python 3.14.2 复验，532/532 项测试通过，210 个 Python 文件无写入编译通过，54 个配置叶子默认值一致。见[当前验证状态](#当前验证状态) |
| 平台验证（后补） | 本地两版宿主源码均完成安装、升级、配置重载与串行调度。模型响应和发送端为替身，未接入真实 OneBot、NapCat、Lagrange |
| 历史版本记录 | 早期记录中的 `master`、`78dc49e` 只用于识别当时的快照。当前工作目录和用户管理的仓库彼此独立 |
| 接口原则 | 优先公开 API 与平台公开协议，保留逐字段、逐槽、逐阶段和最终文本备用；必要内部标记集中隔离 |

早期开发助手索引曾指向不同的 151 项测试快照。不要根据其中的 `astrabot_plugin...` 拼写新建目录。
当时的 `GroupChatReplyInput` 是 2026-09-09 新建的扁平化回复输入骨架。
`ready_for_reply` 表示解析结果可继续打包。派发另看 `_chat_plus_reply_dispatched`，
两个标记都不表示已调用 LLM 或已发送。

### 接手时先排除五个误判

1. **插件与平台的回复权分开。** 三个事件回调都只订阅 `GROUP_MESSAGE`，且只能处理实际到达的事件。
   低优先级入口对普通空消息尝试禁止默认模型。非空唤醒仍可能由 AstrBot 默认流程或其他插件回复。
   `should_call_llm(True)` 在 4.30.5 和 4.30.4 表示禁止默认调用，不能取消显式请求，也不能用 `stop_event()` 代替。
2. **完整入站历史独立于注意力。** 在采集范围内，实际到达且解析出内容就立即逐条尝试保存。指令、其他插件已回应、纯闲聊、后续低分或模型沉默均不能删减历史。
   低优先级入口可补收、复用同事件同来源解析结果，再对指令和已发送事件让行。历史写入失败不阻断已有回复流程。
   当前启用范围、有效来源、空事件和用户黑名单仍影响采集。采集和回复黑名单是否拆分待议。未自动记录机器人发言。成员加入识别不触发欢迎语。
3. **编号有不同用途。** `GroupChatReplyInput.message_id` 来自 `get_event_message_id`，仅供关联，备用串可能包含正文。
   入库地址为作用域、完整 UMO、`block_id` 和块内 `message_id`，`sequence` 只在库内递增。
   同库内按机器人、发送者和有效 `platform_message_id` 在现存索引中查重。不同 ID 的同文、无有效 ID 的重复正文均保留。
   notice 可能用随机 ID。仓储命中重复记录也不能证明回复已处理。新日志不得直接输出可能带正文的关联串。
4. **只读回执已进入回复输入。** `GroupChatMessageCache.save` 直接返回 `HistoryReceipt`，
   通过本次提交核验并绑定后，`observe_receipt` 写入的 extra 仅作观测。`EventState.collection` 绑定来源、解析和保存结果。当前
   `CachedMessage` 未单列机器人、人格和收发方向。去重索引内的机器人字段无法保证每条旧记录都能还原这些信息。
   `received_at` 记录接收侧时间，不可冒充发送时间。不要从文本前缀逆向恢复可信事件。
5. **存储小块和决策窗口分开。** `messages_per_group` 默认 10，只控制历史小块容量。入站逐条提交，不等凑满。
   以完整 `event.unified_msg_origin` 区分会话，`cid` 切换不分库，群号相同也不能推断可共享。
   旧 `message_cache.json` 缺少可靠 UMO，原样保留。历史先查小块目录，再取指定块或单条，当前不自动拼进上下文。

<a id="当前实现与下一步"></a>

### 2026-12-24 的实现与待办

**01.1 已完成。** `group_chat/history_handoff.py` 定义 `HistoryIdentity` 和 `CollectedMessage`。复用本事件解析正文，按 UMO、群号、发送者、机器人、可用原生 ID 与入群事实复核，来源变更不复用旧正文和地址。写入和回复交接分别检查。回执不代表授权、完成回复或决定交接。五种状态见[写入结果](TECHNICAL_REFERENCE.md#本条消息的写入结果)。只有 `written`、`duplicate` 提供地址。普通写异常、缺回执、提交后取消均不能触发重写，仅明确撤销的旧策略允许重试一次。私聊接口及数据库结构未变。

**01.2 已完成。** 群私共用[模型与纯校验](API_COMPATIBILITY.md#历史块与只读校验)。[群聊纯转换](group_chat/memory_message.py) 现在可使用本次接收依据中的接收时间和到达序，旧调用者须明确提供时序。未从接收器挂载跨消息缓存。仅原始写入能登记位置凭据，重投只关联旧位置。

**12 月 23 日接收依据已接入。** 从 [entry.py](group_chat/entry.py) 的 `_collect_once` 跟进 [reception.py](group_chat/reception.py)、[同事件交接](group_chat/history_handoff.py) 与[回复打包](group_chat/reply_input.py)。解析前固定本接收器内的到达序和解析配置代次，解析返回后再核实身份。写入前保存独立校验值，写入后绑定本次回执。可选接收依据随 `CollectedMessage.reception` 传到 `GroupChatReplyInput.reception`。无法建立依据时告警，不影响原历史采集。内容或已绑定回执被调换时停止可疑派发。事件释放后无常驻目录，也没有自动查库。

**仓储复核。** [仓储入口](common/storage/cache_message_repository.py) 在提交后交付 `HistoryReceipt.evidence`，可另开短只读事务使用 `find_evidence(scope, conversation_id, block_id, message_id)`。请看[事务内核对](common/storage/history_evidence.py)和[模型](common/models/history_evidence.py)。重投 A4 时库尾可能为 6，不能倒退。按实际保留区间判断，不能用阈值推算。无可靠投递索引时账号为空。单条投递不能证明整块账号。进度元组只反映同库正常追加与裁剪，不能识别所有换库、回档或原位改写。原始解析已经错误时，两份副本可能一致。缺证据不得当成正确、已删除或已处理。

**完整计划保留，首测后继续细化。** 群私各设 `message_integrity_policy`，推荐默认 `auto`。另有严格一致、优先可信内存、优先可信数据库、隔离异常四项建议，目前均未写入配置。用户要求两侧独立、共用校验、坏值告警回安全默认、群聊最终完整接线、私聊仅保留内部能力。恢复本项时先确认[五种选项的边界](docs/IMPLEMENTATION_PLAN.md#本次先讨论哪一步)和有限等待、故障终点。首测必须保留已有保护，无法核验的依赖不能进入判断。不得通过配置绕过授权或自动改库。

**后续逐项讨论。** 01.3 按账号与完整 UMO 建立有界缓存，01.4 按用户基准积攒、独立校验和交接快照，01.5 仅异常时按地址恢复，01.6 释放并同步裁剪，01.7 并发、重载及两档日志联合回放。将来临时改变阈值不改存储编号。仅释放已结算项，不联动删除历史。现有 `MessageGrouper` 未接入。数据库升级、平台验证和媒体专项独立确认。

**上下文规则已确定，尚未接线。** 两侧的 `default_history_blocks` 默认为 2，允许 0–20。初筛用核验通过的本轮内存，放行后才按本轮最早涉及的原块向前取 N 块，优先复用可信内存，缺失或失效才查库。跨第 7、8 块且 N=2 时带 5、6，部分旧块仍计一块，当前块前文可作背景。N=0 不自动带此前的块。AI 确认发言的关联只在可见范围内展示，范围外另受授权和预算限制，不能用早一块替换缺块。入站存储、积攒阈值和默认回看互不替代。具体积攒与补查预算待讨论。

| [执行计划](docs/IMPLEMENTATION_PLAN.md) | 接手时要保持的决定 |
| --- | --- |
| 01–04 数据基础 | 单条回执已接入。讨论内存收集及消息归属，再统一有授权的数据读写接口，提取结构化事实，独立记录决策、动作和真实发送证据。工具、诊断与未来 Web UI 复用相同接口 |
| 05 平台验证 | 另行确认后独立验证活事件寿命、默认模型控制、插件注入与发送回执。4.30.5 和 4.30.4 公开 SDK 暂未确认有只运行全部请求钩子且不触发原生推理的入口。不要把临时请求交回默认 Agent，也不要全局替换框架处理器 |
| 06–10 窗口与初筛 | 同会话串行决策，入站继续收集。分清消息、用户、对话链、窗口。按有效链路与新增信息控制是否花费模型预算。强指向可提前收束，历史按授权和需要翻阅 |
| 11–16 双 AI 与交付 | AI1 给出逐条分析、建议中心和风险，低意愿时也提供备选。AI2 有最终决定权，可等待或沉默。发言先选一个合法活事件作平台中心，再取授权插件增量。触发、建议中心、平台中心和每段实际回复目标分开。自管工具循环仅发送通过校验的公开字段，每段检查新增消息、权限和回执 |
| 17–18 反馈与学习 | 分开记录模型沉默、等待、调用失败、发信未确认和用户回应。先按群、用户和链路做有衰减的统计，再评估在线逻辑回归。树模型留作离线对照。保留配置初值、关闭和回退能力 |
| 19–23 后续扩展 | 内置记忆可独立关闭。私聊另行设计事件与组装。先按会话隔离，将来人格、读取范围、披露和操作权分开授权。主动与被动共用行动记录和发送调度。管理页先做授权只读诊断 |

**2026-12-18 规划，媒体工作穿插在主线中。** 01–03 在转成字符串前保留顺序、嵌套槽位和独立资源号。05 同时核验平台临时文件何时失效。符合接收策略的附件尽快独立保存，不等待 AI 放行。M01–M03 验证分会话与账号、分类目录、映射、容量和清理恢复。M04 为两位模型分别组装原位图片、图述、文字或占位。M05–M07 接入工作区、说明、限频提醒、按号读取和工具发送。M08 验证跨域、撤权、配额、重载和实际交付。不能把这些要求写成现成功能。

接收区和 AI 成果分开计量，群聊和私聊分别配置。工作区由 AI 写项目说明并选择清理项，程序校验授权、版本和硬限制。自管文件工具不能借第三方工具扩权。选用沙盒后不得在后端失联时切换本机写入。当前先做群聊，私聊配置与接口不得带出私信收集。

完整场景见 [人读版计划](PLAN.md) 和 [架构图](docs/architecture.svg)。[平台兼容设计](API_COMPATIBILITY.md#群聊被动回复兼容设计)
列出了仍需实证的能力与风险。旧占位文件、函数注释中的早期顺序和历史开发记录都不能替代上述目标。

### 推荐阅读顺序与文件职责

1. 先读[接手摘要](#handoff)、[首测计划](docs/RELEASE_2_0_TEST.md)、本文“当前验证状态”和 `README.md` 的当前运行边界。注意 [reply_service.py](group_chat/reply_service.py) 中的旧 TODO 只描述预留职责。实际实施顺序以用户确认的[判断前核验与放行后回看](docs/HISTORY_BLOCKS.md#storage-evidence)为准，不能先给模型补历史再做初判。
2. 按 [工程规范](docs/ENGINEERING.md) 先读匹配版本的官方开发流程、介绍、示例和本次功能指南，
   再核对 [API 兼容记录](API_COMPATIBILITY.md)、公开导出和实际调用方。现有测试禁止生产代码直接导入
   `astrbot.core.*`。公开能力不足时先验证缺口、替代和稳定性，隔离兼容逻辑，明确移除条件。
3. 读 `main.py`、`group_chat/entry.py`、`group_chat/pipeline_entry.py` 和
   `group_chat/pipeline/reply_pipeline.py`，确认守卫、结构化返回与平台回调边界。
4. 读 `group_chat/pipeline/message_parsing_pipeline.py`、`common/parsers/current_message_orchestrator.py`
   及 `common/models/current_message.py`、`common/models/message.py`，再按故障类型进入
   具体展开器、逐槽解析器和备用模块。
5. 涉及历史时先看 `group_chat/entry.py`、`group_chat/history_origin.py` 和 `group_chat/cache_capture.py`，
   再看 `common/utils/history_session.py`、`history_writes.py`、`common/storage/cache_message_repository.py` 与事务模块。
6. 修改行为前，先找到对应测试并核验实时代码；只改注释时应核对去掉文档字符串后的语法树不变。
   最后同步 README、API 说明、本交接及受影响的规范、计划和图。仅在用户明确要求时更新开发助手的外部记忆。

| 文件或模块 | 维护时必须理解的职责 |
| --- | --- |
| `__init__.py`、`main.py` 及包内相对导入 | 允许标准 `data.plugins.<安装名>.main` 加载，不要求顶层 common，也不修改生产 sys.path |
| `common/utils/ids.py` | 指令预扫描与低优先级接收共用稳定标识；原生 ID 附平台、账号、群、会话作用域 |
| `common/utils/command_filter.py` | 经共享读取器和组件归一化检测命令；坏组件不遮住后续可读文本 |
| `common/parsers/event_message_reader.py` | 公开消息 getter、包装链、文本方法与字段的有序读取；另提供只读 raw 候选入口 |
| `common/parsers/component_normalizer.py` | 逐类读取公开组件导出，缺类/坏导出仍保留其他组件及通用对象/字典 |
| `common/parsers/onebot_adapter_slots.py` | 复用组件归一化，按 aiocqhttp 的转换规则生成用于比对的原始槽位，不查询、不补写 |
| `common/parsers/onebot_message_reconciler.py` | 在唯一有序对齐成立时恢复缺失 At/File，限 512 槽位，零 API，来源不变 |
| `common/parsers/platform_api.py` | 入口选择、一次带超时的调用、参数候选、消息/资料缓存和 30 次共享计数 |
| `common/parsers/forward_fetcher.py` | Forward 取数与第二 action 备用；结果归 forward_cache，不与 message_cache 自动合并 |
| `common/parsers/identity_parser.py` | 身份与环境字段富化；群名精确查询、历史群隔离、其他平台/旧事件 getter 备用 |
| `common/parsers/timestamp_parser.py`、`reply_parser.py`、`current_reply_chain_expander.py` | 当前发送时间来源与顶层包装 Reply 时间核实，内联正文和时间分别回退 |
| `common/parsers/chain_in_place_parser.py`、`component_fallback.py` | 单槽恢复、类型占位及备用自身异常隔离，保留后续槽位 |
| `common/parsers/chain_renderer.py`、`current_message_orchestrator.py` | 残留组件文本化、阶段边界、最后独立文本读取和固定未知占位 |
| `group_chat/pipeline/expand_*` 等旧入口 | 给旧分步调用方和专项测试复用公共能力，不是另一条实时生产顺序 |
| `common/parsers/forward_parser_legacy.py` | 未被当前生产代码导入的迁移参考，不能计为运行中的最后备用 |

### 实际接收与解析顺序

高优先级 `handle_command_filter` 预标记群聊指令。随后 `collect_history` 检查启用范围、
空事件、UMO 与发送者黑名单，可信成员加入事实只放行本次空事件检查。群聊指令和已经由
其他处理器回应的消息也可以留档。低优先级 `handle_message` 对这两类消息跳过回复。
同一事件经身份复核后复用解析和回执。三个回调都只订阅 `GROUP_MESSAGE`。
群聊薄适配读取 source 和供 Forward 使用的 raw 快照，映射配置后调用公共编排器。

```text
确认解析选项、账号、环境、共享上下文和 API 入口
  -> 复核成员加入事实与当前 event 绑定
  -> 可选 OneBot At/File 槽位恢复
  -> 构建独立工作链
  -> Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余通用组件
  -> 当前发送者、时间、环境、群身份前缀
  -> 外层系统说明 -> 最终渲染
  -> CurrentMessageParsingResult
   -> 历史收集只记录有内容的本条结果，写失败不阻断后续回复
   -> 群聊回复入口独立执行守卫，复用该事件的 ParsedMessageResult 或按需解析
   -> MessagePipelineResult（仅 ready_for_reply 为真时打包）
        build_group_chat_reply_input -> GroupChatReplyInput
        ai_visible_text = result.parsed_text，UMO、history_status 和 history_receipt 单独保存
        run_group_chat_reply 群聊回复路径骨架（只记日志）
   -> launch_reply_pipeline -> GroupChatReceiver.handle_message
```

元数据查询排在正文后，保证低预算先服务原正文槽位；输出仍将元数据和系统说明放在唯一结构
冒号前，不搜索或改写用户正文的冒号。回复派发只会打包已经 ready 的结果，未 ready 的消息
仍按结构化结果原样返回；回复路径内部异常由 `reply_pipeline` 隔离，不丢弃解析产物。
`main.py::on_group_message` 只等待接收器，不把内部
dataclass 返回给 AstrBot 的事件传播管线。日志和 extra 是观测面，失败不丢函数真实返回值。

### API 与多层备用必须一起维护

公开组件来自 `astrbot.api.message_components`，按类独立读取；单个导出缺失或不是类型时，
仅该类使用通用对象/字典归一化。生产层不导入 `astrbot.core.*`，也不调用参考适配器私有转换函数。

消息读取依次是 `get_messages()` -> `message_obj.message` -> `get_message_str()` ->
`event.message_str/message_obj.message_str`。get_messages 成功返回 `[]` 时到此为止；它缺失、
不可调用、异常或返回 None 时才尝试包装链。文本方法成功返回任意假值，包括 None，都会转成
空字符串并结束；只有方法不可用或异常才继续读文本字段。
空消息守卫会先用可靠文本摘要判断非空；摘要为空且读取到空普通 list 时，可独立尝试 OneBot 丢槽
恢复。因此不要把“尊重 getter 空链”误写成“禁止所有 raw 恢复”。

`call_action` 显式注入优先；否则从选定 bot 的 `api.call_action` 取得官方指南展示的入口，
不可读/缺失/不可调用时才兼容直接 `bot.call_action`。网络失败不触发 resolver 偷偷换入口重发。
标准 `get_msg(message_id=<整数>)` 支持负数，`get_forward_msg(id=<字符串>)` 保留资源 ID；
兼容键名/类型仍按顺序尝试，每次尝试都计入本条消息同一个 30 次预算。

`message_cache` 与 `forward_cache` 各自使用 `(self_id, message_id或forward_id)`；Forward
第二 action 的结果只进入 forward_cache。成员缓存有账号时为 `(self_id, group_id, user_id)`，
陌生人缓存为 `(self_id, user_id)`，群缓存为 `(self_id, group_id)`；没有账号则去掉该维度，
陌生人/群缓存仍是单元素元组。刷新查询在基础键末尾追加 `"no_cache"`。失败 None 也缓存，
防止备用不断重试。递归活动路径集合只防当前路径循环，与这些取数缓存分开。

OneBot 缺群名时使用精确 `get_group_info`，不额外拉成员列表；失败或额度满后保留已知字段，
不经 `get_group()` 绕过限制。其他平台或缺 action 的旧事件保留 `get_group()`，有 5 秒超时；
其 SDK 内部请求数不在 action 计数器的精确观测范围。单次 API 的 5 秒超时也不是整条消息的
总超时。已知显式历史群与当前群不同时，不能拿当前群名填历史群。

内部兼容仅有必要用途：`_has_send_oper` 判断其他处理器已发送，读取异常按已发送停止；
`should_call_llm(True)` 为公开导出事件类方法，4.30.5 和 4.30.4 源码仍确认 True 为禁止默认 LLM，
方法不可用才尝试内部 `call_llm=True`。指南未单列该方法，升级仍需复核；两个控制入口都失败时
只能保证本插件退出空消息处理，不能保证 AstrBot 默认 LLM 一定被禁止。
`stop_event/is_stopped/get_result` 的语义不同，不能未经验证替换这两个用途。

### 每层失败后的真实结果

| 失败位置 | 后续备用与最终保留内容 |
| --- | --- |
| 组件类导出或普通对象字段 | 独立字段/类回退；仍解析可读对象/字典，坏项不牵连其他类 |
| OneBot 丢槽恢复 | 无解、多解、超限或异常就保留原链；继续主解析，不声称恢复成功 |
| 字典子类归一化 | 尝试内建存储恢复 type/data，恢复失败再类型占位 |
| 单槽处理器或占位 helper | 不重跑失败 handler/API；类型占位仍失败就写固定未知段，后续槽位继续 |
| Reply/At/Poke/Forward 专用阶段 | 各自链级备用；备用也失败时保留当时工作链，后续通用阶段继续接手 |
| 通用剩余组件阶段 | 逐槽文本化，可读正文/类型占位保留；不可读才未知段，避免泄漏整个平台对象 |
| 整链和单槽渲染器同时失败 | `_read_last_resort_text` 独立读取明确文本，不再调失败渲染器；非文本或不可读槽位为未知段 |
| 名称/角色/时间查询 | 保留已知名称、ID、内联正文；缺项使用未知值或省略可选角色，不伪造资料 |
| Poke/成员加入证据不足 | 不生成未验证的真实通知；原组件事实或安全占位仍可保留 |
| notice 拼接或日志/extra | 保留基础前缀、正文或正式返回值；不能把观测失败升级成解析失败 |
| 完整解析子管线仍异常 | `accepted=True`、`parsing_completed=False`、`ready_for_reply=False`，停止原因 `message_parsing_failed` |

“保留所有备用”是保留并验证当前每一层独立职责，不是无限重试。最末层可能只保留可读文字和
未知占位，不保证附件 URL、完整媒体信息或历史身份都能恢复。占位非空可能使 ready 为真，
仅说明解析已经形成可继续处理的文本；它不是“每槽无降级”的证明，更不是已完成回复。
合法空白文本不为制造成功而添加未知占位；空解析文本的 ready 为 False。

### 本次特殊兼容规则

At/File 恢复采用全局唯一对齐。原始段先分组，仅合并连续 text，plain、markdown 逐段保留空白，
mface 和 inline_keyboard 即使未输出也隔开两侧的文本。包装链的每个槽位都必须有序匹配，
只允许有效 At/File 成为缺口。动态规划只统计无解、唯一、多解，任意歧义都保留原链。
文件 ID/URL 已冲突时同名不能掩盖；STT 改类型、文字改写、任一来源超过 512 槽位均不恢复。
已保留媒体的本地路径不被 raw 覆盖，恢复本身不调用 API。
上游主动只删 At/File 与适配器丢槽不可区分，是需要真实插件组合联调的明确限制。

隐式 aiocqhttp 当前消息在显式 timestamp/data 后采用 raw.time，再用显式 fallback；不会用
包装接收时刻或现在时间补发送时间。显式 message_obj 与其他平台保留原有优先级。
当前顶层 aiocqhttp 非字典包装 Reply 才启用原时间核实，正文已有也可查询 get_msg；失败保留
内联正文并显示未知时间，查询仍共享缓存/预算。关闭 Reply 时间展示后不因时间缺失单独查询，
但正文或其他必需元数据缺失仍按原规则补取。显式字典和嵌套历史引用不套用顶层覆盖规则。

这里的关闭时间能力指公共 `parse_reply_segment(include_reply_timestamp=False)`，以及
Forward 内部的引用时间配置。当前顶层 `expand_current_reply_chain` 没有独立的引用时间
开关，默认仍显示并核实；外层 `include_timestamp=False` 只关当前消息时间，不能据此推断
顶层 Reply 的时间查询也会关闭。

2026-09-08 的历史比较涉及 4.27.3 与 4.27.5 的组件定义、事件类、aiocqhttp 适配器和预处理阶段。
当时这四个文件忽略换行后一致。音频格式转换另有变化，不能用这次比较推断 4.30.4 行为。

### 中文注释与回归接手要求

历史生产注释已说明唯一对齐状态、参数优先级、失败缓存、共享预算、跨群查询、时间核实、
入口空值和最后文本备用。测试说明补充输入场景、故障注入和预期保留内容，内嵌的独立进程脚本
也使用中文说明。Python/API 标识符、协议键名、原测试字符串及命令保持原样，避免“翻译说明”
变成改动实际调用或测试数据。

对应测试文件和覆盖关系见 `API_COMPATIBILITY.md` 的“回归定位与升级复核”。全量命令必须从
插件根目录执行 `python -B -m unittest discover -s tests -t ..`，其中 `-t ..` 保持包导入语义，
`-B` 避免写入字节码缓存。类导出与安装名隔离测试在独立进程使用替身，不能叫成实机集成测试。
现有打包和派发已消费 `MessagePipelineResult`。接入真实决策前验证现有输入与新增回执、事实和授权边界。

</details>

## 开发助手历史记忆定位

以下路径仅供原开发机查找以往接手约定，和插件未来的聊天记忆、跨会话权限无关。
其他开发机仅凭项目文档和源码即可接手，不要求存在个人记忆文件。开发助手的历史索引为

- `C:\Users\Him\.codex\memories\MEMORY.md`

当前进度以[接手摘要](#handoff)、[历史块专项](docs/HISTORY_BLOCKS.md#storage-evidence)和[首测发布计划](docs/RELEASE_2_0_TEST.md)为准。[完整计划中的异常处理配置](docs/IMPLEMENTATION_PLAN.md#本次先讨论哪一步)仍待另行确认。

2026-12-16 历史策略、并发保护和当时的验证数字见以下记录。

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20261216-194334-chat-plus-history-safety.md`

事件挂载仍遵循同日只接群聊、私聊保留模块的更正记忆。

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20261216-031123-chat-plus-group-only.md`

同日较早的记录说明会话分库与按需读取。其中的私聊自动接入和测试数量已被上面的更正取代。

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20261216-025502-chat-plus-session-history.md`

2026-12-15 的 AstrBot 4.30.4 兼容记录中，旧单文件缓存描述属于历史快照。

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20261215-001621-chat-plus-astrbot-4304-compatibility.md`

以下为历史“公开 API、多层备用与中文交接”的记忆增量。

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20260908-052115-chat-plus-api-fallback-chinese-handoff.md`

此前“完整消息链 + 结构化出口 + Forward 最终审计”的历史登记位于：

- `C:\Users\Him\.codex\memories\extensions\ad_hoc\notes\20260818-013817-chat-plus-full-message-chain-exit.md`

2026-09-09 的回复骨架细节见文末当日记录。现行历史收集已经从回复派发前移到独立的入站回调。

若从旧索引进入，回到插件根的 [AI 开发入口](AGENTS.md) 和本文件的 [接手摘要](#handoff)。
核验当前代码后维护工作目录内的文档。个人索引可能滞后，不应直接编辑，也不能用旧数字覆盖本项目的实测。

## 一句话判断

当前候选版 [2.0.0-beta-1](docs/RELEASE_2_0_TEST.md#交付包与回退) 已在两版 AstrBot 源码上用替身模型和模拟发送端跑通群聊串行文字回复。实际调用受接管名单、回复开关和实例配置限制，真实群聊尚待验证。

下列采集与解析能力继续保留。

- AstrBot 插件入口。
- 群聊接收器、按 UMO 分文件的公共仓储和私聊独立存储接口。
- 配置读取和配置 schema，含独立历史策略、小块容量和群聊消息解析选项。
- 指令过滤保护。
- 群聊黑名单守卫。
- 唯一公共完整消息编排器 `common/parsers/current_message_orchestrator.py`。群聊和旧公共
  字符串入口都委托它，共享 Reply、At、Poke、成员加入、Forward 和媒体的阶段顺序。
- 固定实际执行顺序：Reply -> 当前顶层 At -> 当前顶层 Poke/防伪 -> 可信成员加入 ->
  当前顶层 Forward -> 剩余通用组件 -> 当前发送者/时间/环境元数据 -> 外层 notices -> 最终渲染。
  元数据最后查询只是为了让有限 API 额度优先服务正文槽位；最终文本仍然把元数据和 notices
  放在唯一系统冒号左侧，正文放在右侧。
- 普通 Reply、当前主消息顶层 At、当前主消息顶层 Poke、受信 aiocqhttp / OneBot v11
  新成员加入通知、当前主消息顶层 Forward，以及图片/文件/语音/视频等剩余组件的完整接入。
  Forward 内 At/Poke/Reply/媒体/结构化历史通知和嵌套 Forward 继续按各自槽位递归处理。
- 可被不同消息入口直接复用的公共 `parse_current_message(...)` 结构化入口，以及兼容旧调用方的
  `parse_current_message_text(...)` 字符串入口。私聊尚未选择消息组装方式。
- 明确的解析完成出口：`ParsedMessageResult` 与 `MessagePipelineResult` 会从
  `run_reply_pipeline -> launch_reply_pipeline -> GroupChatReceiver.handle_message` 原样向上返回；
  `ready_for_reply` 只在准入通过、解析完成、无停止原因且最终文本非空时为真。
- `GroupChatReplyInput` 保留扁平输入、来源、接收证据和可用原回执。`run_group_chat_reply` 仅在入口传入本事件的提交回调、有效开关及新写入证据时启动后续判断。
- 群聊与私聊的 `messages_per_group` 各自默认 10，范围 1..200。仓储按该容量分配小块位置，
  每条消息立即提交，重启可继续填充未满块。
- 两个模块各自有 `history.max_messages` 和 `history.trim_count`。每次只检查指定会话。
  先核对归属、计数和重复投递。写入前已达阈值时，只按配置清理最早的一批消息。清理量为 0 时只追加。
  容量检查不读正文。历史查询支持目录、整块、单条和向前翻页。
- [串行回复链路](docs/BASIC_REPLY.md)包含会话队列、单条评分、双角色原生工具与受保护的上下文、独立答复库、标准交付和平台记录。
- 还未接入私聊事件、自动欢迎、图片理解、OCR、文件原件、Web 面板、长期学习或全部旧功能。

## 当前项目的真实形态

这是对旧版单体插件的原子化重构。主流程与数据边界分开维护。

```text
群聊原始事件 → 指令标记与接管准入 → 公共解析 → 同事件收集、单条提交
  非接管 → 原有解析与传播，Chat Plus 不启动模型
  接管且只收集、不可靠、无资格或沉默 → 结束本条后续传播
  接管且有可靠候选 → 按账号与完整 UMO 先来先处理
     → 地址核实和评分 → 普通块与公开大块 → AI1 调权建议 → AI2 查询或决定发言
     → 唯一中心继续原事件 → 平台响应通知 → 标准模型结果 → 装饰和发送
     → 发送后核实 → 确认独立 AI 大块 → 按配置尝试同步平台记录 → 释放本会话
```

同一事件不重复入库。排队和调用模型不占用入站写锁。群聊消息和引用正文继续走唯一的公共完整消息编排器。可信加入通知不重复拼接成员 ID 及事件时间，也不能单独触发欢迎语。

## 目录地图

### 工作区与插件目录

`D:\new-test\` 是本机工作目录。换环境时，先定位与 `Reference materials/` 同级的 2.0 插件目录，再核对其 `metadata.yaml`。Git 仓库由用户另行管理。

```text
工作区根目录/
├── AGENTS.md                         工作区导航
├── astrbot_plugin_group_chat_plus/     2.0 主线，本文和下列插件文件所在位置
├── Reference materials/               本地只读参考，不随插件打包
│   ├── AstrBot-4.30.5/                Core 源码与官方指南
│   ├── AstrBot-desktop-4.30.5/        桌面外壳、构建脚本与启动模板
│   ├── astrbot_plugin_group_chat_plus/ Chat Plus 1.0 维护版 V1.2.4
│   └── MaiBot-1.4.11/                 调度和工具设计对照
├── data/                              本地数据与隔离验证环境
└── dist/                              2.0 候选 ZIP 与校验文件
```

两个同名目录可从 `metadata.yaml` 的 `name` 区分。主线为 `astrbot_plugin_chat_plus_rebuild`，维护版为 `astrbot_plugin_group_chat_plus`。请分别查各自的配置和数据，避免把 1.0 的覆盖升级、运行结果或 Web 面板功能算到 2.0。

### 根目录文件

- `main.py`
  - AstrBot 插件入口。
  - 群聊处理器依次负责接管和预标记、独立采集、低优先级交付。`capture_public_reply` 只认已有动作，不为其他来源创建状态。

- `metadata.yaml`
  - AstrBot 插件元数据。
  - 当前版本 `2.0.0-beta-1`。安装目录和元数据的名称为 `astrbot_plugin_chat_plus_rebuild`，开发目录保留原名。

- [logo.png](logo.png)
  - AstrBot 从插件根目录读取的 256 × 256 透明 PNG，随同一份 ZIP 安装。

- `_conf_schema.json`
  - AstrBot 配置面板 schema。
  - 包含总开关、群聊采集、消息解析和两侧独立的历史、接管、排队、评分、模型、摘要、工具与兼容预设。

- [README.md](README.md) 和 [CHANGELOG.md](CHANGELOG.md)
  - 随安装包提供的用户指南和版本记录。配置、安装与退出见 [安装说明](docs/INSTALL.md) 和 [运行手册](docs/BASIC_REPLY.md)。
- [TECHNICAL_REFERENCE.md](TECHNICAL_REFERENCE.md)
  - 面向维护者，记录 Reply、At、Poke、成员加入、Forward 等解析边界，以及历史存储、配置迁移和历次核验。

- `HANDOFF_MEMORY.md`
  - 当前这份 AI 接手记忆。

- [AGENTS.md](AGENTS.md)、[API_COMPATIBILITY.md](API_COMPATIBILITY.md)
  - 分别用于开发任务输入和接口复核。对照当前版本、降级结果及未验证的兼容假设。
- [PLAN.md](PLAN.md)、[执行计划](docs/IMPLEMENTATION_PLAN.md)、[工程规范](docs/ENGINEERING.md)、[架构图](docs/architecture.svg)
  - 分别面向完整方案阅读、按步开发、工程验收和全景查看。计划中的字段、工具和算法仍需实现。

### `common/`

公共能力包。群聊入口和私聊存储接口共享配置读取、会话校验和持久化。公共层不反向导入两个业务包。

主要子目录：

- `common/models`
  - `config.py` 的配置模型已实际使用。
  - `cache_message.py` 定义会话历史中的消息、小块、目录和回执，定位约束见 [接手摘要](#handoff)。
  - `memory_message.py`、`memory_block.py`、`memory_block_index.py` 定义只读消息、原块身份与实际副本、独立轻量目录。检查入口见 [memory_block_validation.py](common/utils/memory_block_validation.py) 和 [memory_directory.py](common/utils/memory_directory.py)。
  - `current_message.py` 定义入口无关的 `CurrentMessageParsingOptions` 与
    `CurrentMessageParsingResult`；后者保留最终文本、正文、系统前缀、notices、成员加入 notice
    和最终顶层工作链快照。
  - `message.py` 定义公共只读 `ParsedMessageResult` 与 `MessagePipelineResult`，是解析完成后交给
    后续上下文/回复阶段的正式返回契约，不再只是预留模型。
  - `reply_config.py` 定义插件两侧预设，`reply_round.py` 定义候选、评分、冻结视图、建议、发言意向和交付状态。

- `common/parsers`
  - 当前项目最完整的部分。
  - 负责把平台消息组件、字典消息段、引用、转发、媒体、身份、时间戳以及受信平台事件事实转成文本。
  - `member_join_parser.py` 是 OneBot 成员加入事件的公共核心：同步提取受信事实、绑定私有
    verification token 与来源 event、按需补齐成员/操作人/环境资料，并构建不带最终冒号的中性 notice。
    它不修改原消息链；最终系统冒号只能由 `append_current_message_notices(...)` 处理。
  - `current_at_parser.py` 是当前主消息顶层 @ 的专用解析器，输出 `[At:ID|名称|可选身份]`。
  - `at_target_resolver.py` 统一当前主消息、引用内部和通用 @ 的目标字段读取、@全体识别、名称回退、
    多账号隔离成员缓存和可选身份解析，避免三套相似功能分叉。
  - `current_at_chain_expander.py` 是入口无关的当前顶层 At 工作链展开器。
  - `current_poke_parser.py` 负责当前顶层 Poke 的受信 raw 判定、双方身份解析、真实/防伪说明、
    元数据原子清洗和失败回退。
  - `current_poke_chain_expander.py` 是入口无关的当前顶层 Poke 工作链展开器；只扫描顶层槽位，
    一份 raw 事实最多证明一个匹配槽位，并按相邻 Plain/Text 文本流扫描保留标记；任意非文本或
    不可读顶层槽位都会截断当前文本流，不会跨过 Reply/Forward 等组件错误拼接两侧文本。
  - `safe_component_type.py` 只在完整归一化失败时，从低风险类型线索判断不可读槽位是否明确像
    At/Reply/Poke，以便写入稳定回退占位；它不读取业务字段，也不能证明组件内容或平台事件可信。
  - `current_reply_chain_expander.py` 是入口无关的当前顶层 Reply 工作链展开器。
  - `current_forward_chain_expander.py` 先按转发资源 ID 配对当前工作链、source 和 raw 候选。
    无 ID 时只在数量一致、已知 ID 无冲突、无错位证据时按序号兼容。已配对候选按信息量选优。
  - `event_message_reader.py` 同时提供包装消息链与平台 raw 消息链只读入口；普通路径仍回退纯文本，
    公开 getter 优先，缺失/异常/None 才回退包装字段，再到纯文本方法和字段。指令预扫描及
    空事件守卫复用该读取器。此处 raw 入口给 Forward 补足包装层可能丢失的 nodes/content。
  - `onebot_adapter_slots.py` 只处理原始槽位转换，供补槽函数与包装链比对。
  - `onebot_message_reconciler.py` 独立读取 aiocqhttp 普通消息 raw，在唯一对齐时补回适配器丢弃的
    At/File；只处理当前消息、不改来源、不调用 API，不替换预处理后的媒体或文字。
  - `placeholders.py` 集中保存未知用户、未知 ID、未知时间和各组件失败占位，避免各解析器文案漂移。
  - `value_reader.py` 集中处理安全取值、ID 比较、短文本压缩和系统元数据原子清洗。
  - `reply_at_parser.py` 是引用消息内部 @ 的专用解析器，不影响普通主消息 @ 解析。
  - `message_parser.parse_current_message_text(...)` 也已同步使用当前主消息 At 新格式、可选强制 Reply
    基础元数据、At 系统说明、Poke/防伪、可选成员加入、Forward 和剩余媒体能力，可作为未来
    其他入口的兼容字符串入口；它现在委托 `current_message_orchestrator.parse_current_message(...)`。
  - `current_message_orchestrator.py` 是唯一完整消息公共编排器。它统一工作链、阶段顺序、
    `parse_context`、`call_action`、API 预算、元数据查询顺序、notices 和最终渲染，并返回
    `CurrentMessageParsingResult`。
  - `chain_in_place_parser.py` 为普通、Reply 和 Forward 工作链提供逐槽独立异常边界；某个槽位
    失败不会跳过后续槽位。
  - `component_fallback.py` 负责异常 dict 子类恢复和按组件类型写稳定占位；不调用 API、不证明
    Poke/notice 真实性，只保留“原位置存在某类组件”的最低语义。
  - Forward 核心已拆成 `forward_models.py`、`forward_context.py`、`forward_source_reader.py`、
    `forward_fetcher.py`、`forward_node_normalizer.py`、`forward_node_identity.py`、`forward_at_parser.py`、
    `forward_poke_parser.py`、`forward_notice_parser.py`、`forward_formatter.py`、`forward_node_parser.py`、
    `forward_chain_parser.py`；`forward_parser.py` 只保留公共门面、递归保护和节点级编排。

- `common/platform`
  - `event_control.py` 与 `message_sender.py` 管理默认模型、结果交付和发送后确认。`response_bridge.py` 与 `conversation_adapter.py` 隔离平台钩子、群消息与对话。
  - `llm_client.py`、`provider_resolver.py`、`persona_reader.py` 和 `tool_catalog.py` 负责原生模型协议、实时角色和工具授权。解析器中的 `platform_api.py` 仍只处理平台资料、消息和转发。

- `common/agents` 和 `common/tools`
  - 分别管理多轮原生调用、每轮权威状态、完整组压缩，以及调权、建议、发言和受限查询。没有通过聊天文本猜工具指令。

- `common/state`
  - 运行时状态边界。
  - 目前是预留，用于未来会话注册、锁、缓存。

- `common/storage`
  - 持久化边界。
  - `cache_ledger_path.py` 通过官方数据目录与 `pathlib.Path` 生成安全的会话文件名。
  - `cache_message_ledger.py` 管理会话身份、库版本、建表、连接和事务。
  - `history_busy.py` 在写事务开始前有限重试获取独占锁。`history_revision.py` 检查配置是否已撤销。
  - `history_integrity.py` 检查独立计数、主键范围和首尾消息的块序号。
  - `history_source.py` 绑定核实过的来源。`history_delivery.py` 按仍保留的原生投递标识去重。
  - `history_retention.py` 在首条删除前按主键范围检查本批原块，再分段清理、移除空块头。
  - `history_write_attempt.py` 只在一次提交内核对调用身份与实际返回的原回执。替身必须透传 `attempt`，见[兼容说明](API_COMPATIBILITY.md#历史块与只读校验)。
  - `history_writer.py` 分配新位置、插入消息并同步元数据。
  - `cache_message_codec.py` 将查询行转换为消息和小块对象。
  - `cache_message_repository.py` 对上层提供 `append`、`path_for`、`count`、
    `list_block_headers`、`list_blocks`、`find_block` 和 `find_message`。
  - `reply_history.py` 复核普通历史并构造可见地址范围。`ai_ledger.py` 负责独立库事务，`ai_snapshot.py` 负责轮内重编号和内容校验，`ai_history.py` 是唯一交付状态和大块写入方。

- `common/utils`
  - 当前实际使用：
    - `config_reader.py` 统一加载平台配置。`config_integer.py` 提供公用整数解析。`config_fields.py` 处理普通字段，`config_access.py` 单独校验准入开关和名单。
    - `history_config_validation.py` 复用历史字段规则，另提供独立的候选配置校验函数。
    - `command_filter.py`
    - `blacklist_checker.py`
    - `ids.py`
    - `logging.py`（统一的无副作用日志 helper；读取或调用 logger 失败不改变业务结果）
    - `history_session.py` 校验原始 UMO，提供按事件循环、类型和 UMO 划分的会话锁。
    - `history_writes.py` 跟踪工作线程和策略版本，保障取消、刷新和关闭时的写入顺序。
    - `cache_message_ids.py` 生成块 ID 与块内序号。
    - `cache_message_collector.py` 根据上次位置与配置计算本条位置，无会话消息缓冲。
    - `cache_message_capture.py` 复用标准化配置，异步提交单条消息并隔离写盘异常。
  - `message_grouper.py` 仍可单独给调用方做内存分组。历史写入不依赖此工具。

### `group_chat/`

群聊运行时包。当前已经接入的是真正的群聊入口和初步管线。

已实际使用：

- `entry.py`
  - 群聊事件接收器。
  - 做运行时开关、群聊开关、群白名单、空事件、指令跳过、send_oper 跳过。
  - 仅在成员加入总开关开启时，于普通空消息丢弃前调用无 API extractor；可信加入事实只绕过
    当前同一个 event 的这一次空守卫，后续指令、send_oper 和黑名单仍照常执行。

- `cache_capture.py`
  - 使用已加载的群聊配置检查黑名单，调用解析适配器，交给公共收集器保存。
  - 写入后向收集入口返回真实回执，另通过 extra 观测块 ID、消息编号和重复投递。
- `history_origin.py`
  - 交叉核对 UMO、平台、消息类型、会话与独立群号，并检查 OneBot 账号、成员和隔离会话。
- `history_handoff.py` 和 `event_handoff.py`
  - 前者核验来源和账号，保存只读的单条解析与可选回执。后者使用事件弱引用维护本次收集结果、指令标记及匿名日志编号。禁止把持有原事件的入群事实对象存入该状态。

- `pipeline_entry.py`
  - 从群聊入口进入内部管线的过渡层。
  - 再次核对成员加入 fact 的私有 token 和来源 event；可信事实存在时优先用其 member/self ID，
    然后调用 `run_reply_pipeline`。普通消息优先使用公开 getter。收集时 OneBot 账号可由已核实的包装或原始事件补足。

- `pipeline/message_guard.py`
  - 当前管线第一步。
  - 做用户黑名单检查。

- `pipeline/reply_pipeline.py`
  - 依次执行黑名单守卫、复用本事件解析或调用解析子管线、打包和回复派发。
  - 黑名单和总解析异常分别使用稳定停止原因 `sender_blacklisted` / `message_parsing_failed`。
  - 第三步只对 ready 消息打包和派发，成功后执行 `await run_group_chat_reply(...)`。
    回复路径异常被隔离并写 `_chat_plus_reply_stage_failed`，不丢弃已完成的解析结果。
    历史写入在独立的收集入口完成，管线不重复存储。
  - 兼容调试 extra 仍写 `_chat_plus_parsed_message` 与 `_chat_plus_reply_accepted`，并保留
    `_chat_plus_message_parsing_completed`、`_chat_plus_reply_ready`，新增
    `_chat_plus_reply_dispatched`、`_chat_plus_reply_input_rejected`、
    `_chat_plus_reply_stage_failed`；extra 写入失败不影响真实返回值。

- `reply_input.py`
  - 群聊回复阶段的扁平化只读输入模型与打包函数。
  - `GroupChatReplyInput` 是 frozen+slots 值对象：`ai_visible_text` 原样保存
    `result.parsed_text`，另有平台、群、发送者、机器人、消息标识、完整 UMO、写入状态和可选回执。
    该输入不持有 event。平台接线在有效的原回调及队列票据中短时保留原事件，工具需使用真实请求人。
  - `build_group_chat_reply_input(...)` 只打包 ready 结果；未 ready（守卫停止、解析失败、
    空文本）一律返回 None。会话 getter 逐字段降级，单个字段不可读不影响已完成的解析产物。

- `pipeline/message_parsing_pipeline.py`
  - `parse_group_event` 供群聊收集和回复共用，保留 `run_message_parsing_pipeline` 字符串兼容入口。
  - 只读取一次包装 source 与 raw Forward 补充来源、映射标准配置、调用公共
    `parse_current_message(...)`，并把成员加入 notice 写入群聊调试 extra。
  - 不再复制任何逐阶段顺序；真正顺序只存在于公共编排器。

- `pipeline/prepend_message_metadata.py`
  - 旧分阶段调用方与专项测试保留的兼容适配器；实时 `message_parsing_pipeline` 不再直接导入。
  - 当前发送者元数据的真实运行实现位于公共编排器的独立前缀阶段。

- `pipeline/expand_reply_messages.py`
  - 旧分阶段调用方与专项测试保留的群聊兼容适配器；实时主链直接由公共编排器调用
    `expand_current_reply_chain(...)`。

- `pipeline/expand_at_messages.py`
  - 旧分阶段调用方与专项测试保留的群聊兼容适配器；实时主链直接由公共编排器调用
    `expand_current_at_chain(...)`。

- `pipeline/expand_poke_messages.py`
  - 旧分阶段调用方与专项测试保留的群聊兼容适配器；实时主链直接由公共编排器调用
    `expand_current_poke_chain(...)`，异常仍按槽位写固定 Poke 回退与防伪说明。

- `pipeline/parse_member_join_notice.py`
  - 旧分阶段调用方与专项测试保留的成员加入兼容适配器；实时主链由公共编排器直接调用公共
    成员加入解析器。
  - 正常入口和最终异常兜底都会核对 fact 的私有 token 与来源 event；跨事件事实不能生成 notice。
  - 成员加入的 raw 判断、资料查询、回退、清洗和文案全部留在 `common/parsers/member_join_parser.py`。

- `pipeline/expand_forward_messages.py`
  - 旧分阶段调用方与专项测试保留的 Forward 兼容适配器；实时主链由公共编排器直接调用
    `expand_current_forward_chain(...)`。

- `pipeline/expand_remaining_messages.py`
  - 旧分阶段调用方与专项测试保留的剩余组件兼容适配器；实时主链由公共编排器构造 runtime 后
    调用公共逐槽正文解析器。

- `reply_service.py`
  - `run_group_chat_reply` 调用已授权的提交回调，`decide` 为 AI2 组装工具与上下文，返回经验证的发言意向或沉默。
- `event_gate.py`、`trigger_detector.py`、`focus_selector.py` 分管接管与放行、顶层真实方向和中心身份再验。
- `session_loop.py`、`inbox.py`、`window_policy.py` 管理公平锁、活跃和等候消息、回调存活与时间上限。
- `decision_gate.py`、`message_scorer.py`、`user_state.py` 处理本地初筛、权重与短期发言状态。
- `history_view.py` 冻结可见普通小块与 AI 公开大块，`prompt_builder.py` 用中文 JSON 将稳定前缀放在本轮材料之前。
- `analysis_service.py` 为 AI1 提供本地初值、原生调权和建议工具，异常时保留已生效结果。

### `private_chat/`

私聊有独立的开关预设、分块、保留、默认回看和显式存储接口。`reply_history.py` 仅提供显式同账号历史读取，复用共用校验能力。插件初始化时不启动私聊流程。

- `entry.py` 和 `session_loop.py` 仅为预留。未注册私聊回调，没有私聊接收器或后台任务。
- `cache_capture.py` 中的 `PrivateChatMessageCache.capture_message` 显式接收完整 `FriendMessage`
  UMO、已组装文本和可选元数据。它原样保留正文、换行与标签位置，不读取 event，不负责解析。
- 私信与群聊的标签和挂载方式有差异。接入私信时先确定独立的事件来源与拼装规则，
  再按需要选用公共单项能力。不要直接套用群聊管线或预设公共编排器的完整顺序。

## 当前入口调用链

当前仅群聊有事件回调。

```text
ChatPlusPlugin.__init__
  -> load_plugin_config -> PluginConfig -> GroupChatReceiver

command_filter_handler [GROUP_MESSAGE, sys.maxsize]
  -> receive_first -> handle_command_filter -> acquire
  -> 指定接管群通过 should_call_llm(True) 抑制默认模型
  -> collect_history 按下列采集链写入，prepare_candidate 核实安全条件
  -> handle_message -> launch_reply_pipeline -> 构造并核对 GroupChatReplyInput
  -> run_group_chat_reply -> 入口回调 -> SessionLoop.offer 等待本条
  -> verify_candidates -> rank_window -> freeze -> AIHistory.begin
  -> analyze -> decide -> release_center，未选中则 stop_downstream

collect_group_history [GROUP_MESSAGE, sys.maxsize - 2]
  -> GroupChatReceiver.collect_history
     -> 启用范围、可信入群事实、空事件守卫
     -> _prepare_history -> read_history_identity -> 同事件复用或排队
        -> history_lock -> _collect_once -> 复核范围与完整来源
        -> 黑名单检查 -> parse_group_event
        -> parse_current_message -> CurrentMessageParsingResult
        -> 解析返回后再验身份，EventState.collection 绑定身份和 ParsedMessageResult
        -> record_group_reception 生成本次接收依据，先保留写入结论未知的状态
        -> 有实际内容才进入 _save_current -> 复核策略、会话、来源与准入
        -> 新建 HistoryWriteAttempt -> GroupChatMessageCache.save -> CacheMessageCapture.capture_locked
        -> 核对返回值与本次提交 -> with_receipt -> observe_receipt，未确认时不发布地址

公共历史写入
  -> 私聊显式接口通过 CacheMessageCapture.capture 获取会话锁，群聊沿用解析前的锁
  -> HistoryWrites.submit -> run_in_executor -> CacheMessageRepository.append
     -> history_transaction -> BEGIN EXCLUSIVE -> 核验版本、scope、完整 UMO、计数和序号
     -> 复核策略和文件绑定 -> 查重，缺原消息或块头时拒绝，合法重投只取原地址
     -> 仅新增时 make_room -> 检查待删原块 -> 按批清理 -> 写入本条并同步计数与索引
     -> attach_history_evidence 核对目标行、投递键、原块、保留区间和可证实的归属
     -> 复核策略 -> COMMIT -> attempt.confirm 登记本次原回执 -> 公共收集核对对象与地址

on_group_message [GROUP_MESSAGE, -sys.maxsize]
  -> platform_dispatch -> platform_reply -> 非接管保持原有 handle_message 解析入口
  -> 接管且已放行的原事件复核账号、消息、其他处理结果与人格
  -> 登记 submitted -> 按配置通知 on_llm_response -> yield 一次 LLM_RESULT

capture_public_reply [after_message_sent, sys.maxsize]
  -> after_delivery -> observe -> 核对同一对象与公开文字
  -> AIHistory.confirm -> synchronize -> record_sync -> completed
  -> platform_dispatch 退出时设置 outlet_done，复核默认模型仍被抑制
  -> 同会话下一轮必须等结算和平台出口都结束，排队过期只留档
```

`MessagePipelineResult` 中 `accepted` 表示守卫通过，`parsing_completed` 表示解析完成，`stop_reason` 记录停止原因，`ready_for_reply` 只表示可打包。
`_chat_plus_reply_dispatched`、`_chat_plus_reply_input_rejected`、`_chat_plus_reply_stage_failed` 属于内部阶段观测。不要把内部对象作为平台返回值。只有放行的活跃事件可返回标准消息结果。

## 配置系统

配置读取入口：

- `common/utils/config_reader.py` 统一调用 `reply_config_reader.py` 等读取器，业务侧只读冻结配置。

配置模型：

- `common/models/config.py` 与 `common/models/reply_config.py`

配置 schema：

- `_conf_schema.json`

两侧各有独立的 `takeover`、`reply`、`queue`、`scoring`、`ai1`、`ai2`、`compression`、`ai_history`、`tools` 与 `compatibility`。群聊默认不接管、不回复。两名角色各持自己的临时上下文，复用该侧摘要策略。详见[运行手册](docs/BASIC_REPLY.md)。

下列为已有采集、解析与原块配置。

```text
runtime
  enabled
  debug_log

group_chat
  enabled
  enabled_groups
  enable_user_blacklist
  blacklist_user_ids
  messages_per_group
  default_history_blocks
  history
    max_messages
    trim_count
  command_filter
    enabled
    prefixes
    full_match_enabled
    full_commands
    prefix_match_enabled
    prefix_match_commands
    marker_ttl_seconds
  message_parsing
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
    forward_message
      enabled
      fetch_missing_content
      max_nesting_depth
      max_nodes
      max_components_per_node
      max_rendered_chars
      include_structure_markers
      include_node_sender
      include_node_timestamp
      include_node_environment_name
      include_node_environment_id
      include_node_group_role
      include_node_system_notices
      include_at_group_role
      include_poke_group_role
      include_reply_sender
      include_reply_timestamp
      include_reply_group_role
      include_reply_environment_name
      include_reply_environment_id
      parse_structured_member_join_notices

private_chat
  messages_per_group
  default_history_blocks
  history
    max_messages
    trim_count
```

配置读取设计：

- AstrBot 原始配置只在 `common/utils/config_reader.py::load_plugin_config` 标准化为 `PluginConfig`。
- 两个模块 `default_history_blocks` 均缺键取 2，显式 0 关闭自动回看。交到读取器的非法值告警后该侧取 0，仅显式传入 `previous` 时可保留上次有效值。现有插件初始化没有传入旧对象。4.30.5 和 4.30.4 可能在此之前已把 null 补为 2。详见[配置与升级](TECHNICAL_REFERENCE.md#配置与升级)。
- 两个模块的 `history` 使用不可变 `MessageHistoryConfig`，缺键分别补默认值 `500 / 1`。阈值必须为 1 到 2⁵³−1 的安全整数，清理量为 0 到该侧阈值。显式 0 只追加。
  历史分区或任一保留字段无效时，插件告警并暂停该侧自动删除。阈值无效可取同侧有效旧阈值或 500，但不能恢复旧清理量。直到加载有效配置前需留意磁盘空间。
  `messages_per_group` 默认 10，范围 1..200。私聊无启用开关，忽略旧配置中的 `private_chat.enabled`。
- 非准入参数在显式传入 `previous` 时可复用同侧有效旧值。指令标记限制 1～300 秒。4.30.5 和 4.30.4 面板的整数范围校验与后端强制转换是两个阶段，保存 API 有机会把小数和 null 先变成 0。文件加载也可能提前补默认。不可从结果反推原始输入，详见[兼容记录](API_COMPATIBILITY.md#配置迁移与事件边界)。
- 整数 0/1 可分别关闭和开启开关。总开关或群聊开关无效时关闭对应入口。白名单、黑名单开关、启用中的黑名单损坏均暂停群聊，未启用时坏黑名单只告警。空数组仍合法，禁止将裸数字或含坏项的列表当成空名单放行。
- `MessageParsingConfig` 是新增的不可变 dataclass，挂在 `GroupChatConfig.message_parsing` 下。
- `include_sender` 和 `include_timestamp` 是当前消息平行主开关；`include_environment` 和 `include_group_role` 是当前消息扩展开关，只在 `include_sender` 开启时生效。
- `message_parsing` 原有 12 个外层行为开关保持不变，并新增一个不可变
  `ForwardMessageParsingConfig` 子对象；`forward_message` 内 21 个字段在 schema、dataclass、读取器和
  `forward_context._DEFAULTS` 之间保持名称、顺序与默认值同步。
- 成员加入字段映射：`enable_member_join_parsing` 是默认关闭的总开关；`include_sender` 控制新成员
  名称/ID，`include_timestamp` 控制事件时间，`include_environment` 控制环境名称/环境 ID，
  `include_group_role` 控制成员与操作人身份，`include_member_join_operator` 和
  `include_member_join_self_id` 分别控制邀请/审批操作人与接收通知的机器人账号 ID。
- 对普通消息，`include_environment/include_group_role` 仍只在 `include_sender` 开启时生效；
  对成员加入 notice，环境可以独立显示，操作人身份也可以独立复用 `include_group_role`。
- 当前主消息 At 始终被动原位解析；`include_at_group_role` 只控制 `[At:ID|名称]` 是否追加第三段群身份，不依赖 `include_sender`。
- 当前主消息 Poke 始终被动解析，没有功能总开关；`include_poke_group_role` 默认关闭，只控制
  真实事件/防伪说明中发起者与目标者的当前群身份。名称、ID 和命中 AI 时最后的 `(你)` 不受它影响。
  “被动解析”具体指当前顶层存在结构化 Poke 槽位，或当前顶层 Plain/Text 中存在明确的 Poke
  保留标记时执行；raw notice 只用于证明结构化槽位是否真实，不能脱离顶层内容单独触发说明。
- 普通 Reply 引用会被动解析；被引用发送者名称、ID 和被引用消息时间戳始终输出。`include_reply_group_role`、`include_reply_group_name`、`include_reply_group_id` 只控制引用前缀里的扩展信息。
- `forward_message` 只控制 Forward 节点内部，和外层普通消息/当前 Reply/At/Poke 配置完全隔离。
  默认值依次是：`enabled=true`、`fetch_missing_content=true`、`max_nesting_depth=3`、
  `max_nodes=100`、`max_components_per_node=200`、`max_rendered_chars=40000`、
  `include_structure_markers=true`、`include_node_sender=true`、`include_node_timestamp=true`、
  `include_node_environment_name=false`、`include_node_environment_id=false`、
  `include_node_group_role=false`、`include_node_system_notices=true`、`include_at_group_role=false`、
  `include_poke_group_role=false`、`include_reply_sender=true`、`include_reply_timestamp=true`、
  `include_reply_group_role=false`、`include_reply_environment_name=false`、
  `include_reply_environment_id=false`、`parse_structured_member_join_notices=true`。
- 深度、节点、组件、字符四项读取时分别硬夹紧到 `0..10`、`1..200`、`1..500`、
  `1000..100000`；公共核心会再按同一契约防御手工构造或异常代理配置。
- Forward 配置读取优先级严格是：
  `group_chat.message_parsing.forward_message` 新对象 -> `group_chat.message_parsing` 旧扁平键 ->
  `group_chat` 旧扁平键 -> 插件顶层旧扁平键 -> 默认值。旧字段仅兼容
  `enable_forward_message_parsing` 与 `forward_max_nesting_depth`；逐字段按“键是否存在”选择，
  显式 `False`/`0` 不会被下一层覆盖。新对象只要键存在就阻断所有旧级别，类型错误时使用整套默认值。
- 下游代码不应该直接到处读 AstrBotConfig。
- 当前配置面的有意边界：Forward 内 At、Poke、Reply、媒体和身份组件是“遇到就解析”，没有为
  每一种组件再提供独立总开关；现有开关控制的是是否补取正文、是否显示身份/环境/时间/notices
  等细节。`fetch_missing_content` 只控制 ID-only Forward/Reply 的正文补取，不是名称/身份 API
  富化总开关。每条消息 API 总预算仍是代码硬限制 30，尚未做成可配置项。
- 新增配置时要同时改：
  - `_conf_schema.json`
  - `common/models/config.py`
  - `common/utils/config_reader.py`

## 指令过滤的设计

指令过滤不是 AstrBot 的命令系统，它只是 Chat Plus 的保护机制。

目的：

- 不让 `/help`、`#xxx`、`!xxx` 这类命令进入普通聊天回复链路。
- 同时不阻断 AstrBot 自身或其他插件继续处理这些命令。

实现位置：

- `common/utils/command_filter.py`
- `group_chat/entry.py`

机制：

1. 高优先级 handler 先检查消息是否像指令。
2. 命中后在同一事件上记住结论，并用稳定消息 ID 记入 `CommandMessageStore`。
3. 历史收集仍受范围、UMO、空事件和黑名单限制，指令可进入历史。
4. 低优先级群聊回调查看事件判定和短期 ID 标记，命中则跳过回复。即使收集耗时超过 TTL，
   同一事件的预标记仍有效。

注意：

- 它只标记，不阻断事件传播。
- 标记有 TTL，避免旧消息 ID 永久影响后续消息。
- 稳定消息 ID 来自 `common/utils/ids.py`。

## 群聊接收器当前会拦哪些消息

`GroupChatReceiver.handle_message()` 当前会跳过：

- 总开关关闭。
- 群聊开关关闭。
- 私聊事件。
- 当前群不在启用群白名单。
- 普通空消息，或成员加入总开关关闭/真实性校验失败的空通知。只有当前同一个已验证
  `group_increase` 事件可以绕过这一次空消息守卫；该事实是局部变量，不会影响下一条消息。
- 高优先级阶段标记为指令的消息。
- 其他处理器已经发送消息的事件，即 `event._has_send_oper` 为真。
  此内部属性缺失时现有实现默认 False，读取抛异常时按已发送退让。不能用它证明已送达。
- 黑名单用户消息，黑名单检查发生在 `reply_pipeline` 的 `message_guard` 阶段。

这些跳过一般会写入 event extra，例如：

- `_chat_plus_empty_message`
- `_chat_plus_member_join_detected`
- `_chat_plus_member_join_bypassed_empty_guard`
- `_chat_plus_skipped_by_command_filter`
- `_chat_plus_skipped_by_send_oper`
- `_chat_plus_skipped_by_blacklist`
- `_chat_plus_group_received`
- `_chat_plus_parsed_message`
- `_chat_plus_member_join_notice`
- `_chat_plus_reply_accepted`
- `_chat_plus_message_parsing_completed`
- `_chat_plus_reply_ready`

这些 extra 是兼容观测面，不是正式函数接口。消息一旦进入回复管线，正式结果沿
`run_reply_pipeline -> launch_reply_pipeline -> GroupChatReceiver.handle_message` 返回；入口守卫
提前跳过仍返回 `None`，黑名单或解析总异常则返回带稳定 `stop_reason` 的 `MessagePipelineResult`。

## 公共解析器总体设计

解析器在：

- `common/parsers`

它们的核心设计是“工作链原位替换”。

流程：

```text
任意原始内容
  -> normalize_segments(...)
  -> build_working_chain(...)
  -> parse_chain_in_place(...)
    -> parse_component_at(chain, index, runtime)
      -> 根据 seg_type 分派到具体 handler
      -> 只替换 chain[index]
  -> render_chain_text(...)
```

这个设计的关键点：

- 不直接修改 AstrBot 原始 message chain。
- 不把图片、@、引用、文件都抽到开头或结尾。
- 每个组件在原位置被替换成模型可读文本。
- 多个 @、多张图、多个文件的位置关系能保留。
- 引用内部和转发节点内部也走同样的原位替换流程。
- `chain_in_place_parser.parse_chain_in_place(...)` 给每个普通/Reply/Forward 槽位独立异常边界；
  某个 handler、动态属性或 API 路径失败时，只把当前槽位交给 `component_fallback.py`，循环继续
  处理后续槽位。异常 dict 子类会先绕过其覆写的 `get/items` 尝试恢复底层 `type/data`，恢复失败
  才按组件类型写稳定占位，不能静默丢槽。
- 当前顶层 Reply/At/Poke/Forward 还各自提供了公共“部分展开”入口，让运行时管线可以分步处理，
  又不必复制逐槽循环：
  - `current_reply_chain_expander.expand_current_reply_chain(...)`
  - `current_at_chain_expander.expand_current_at_chain(...)`
  - `current_poke_chain_expander.expand_current_poke_chain(...)`
  - `current_forward_chain_expander.expand_current_forward_chain(...)`
- Reply/At/Poke/Forward 的四个 `group_chat/pipeline/expand_*` 文件只为旧分阶段调用方和专项测试
  保留 event/config 适配；实时完整消息链不再导入它们，而是由公共编排器直接调用对应公共函数。
  这条兼容边界不扩展到整个 `group_chat/pipeline`。公共目录不导入 `group_chat`；公共输出使用
  “当前聊天环境/环境ID”等中性表达，不在用户可见 notice 中写死群聊运行时语义，源码注释仍可
  准确说明 OneBot 群成员 API 等真实平台事实。
- 成员加入不是消息链槽位，而是 raw 平台事件事实：`member_join_parser.py` 与上述工作链结构并列，
  返回结构化事实和系统 notice，不改工作链。`TrustedMemberJoinEvent` 的 dataclass 类型本身不可信，
  必须同时命中模块私有 token 并绑定当前来源 event；自行构造或跨事件复用都会失败关闭。

完整当前消息再由更高一层 `current_message_orchestrator.parse_current_message(...)` 统一编排。它不是
第二套组件解析器，而是唯一决定“Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余组件 ->
元数据 -> notices -> 渲染”顺序的公共协调层。群聊只做 event/config 适配；旧字符串 API 也委托
同一入口，因此三种入口共享同一 `parse_context`、`call_action`、API 预算和降级顺序。

## 解析器三种层级

下面三层描述消息组件解析。成员加入事件解析是独立的公共“平台事件事实层”，不应为了凑进
槽位模型而伪装成普通组件；它最终只把 notice 交给结构化前缀 helper。

### 1. 纯解析函数

输入一个对象或字段，返回字符串，不修改工作链。

代表：

- `at_parser.py`
  - `parse_at_segment`
  - `parse_at_message`
  - `parse_at_others_hint`
  - `parse_at_direction_notice`
  - `parse_at_all_notice`

- `current_at_parser.py`
  - `parse_current_at_segment`
  - 只服务于当前主消息顶层 At；输出 `[At:ID|名称]` 或 `[At:ID|名称|身份]`。
  - @AI 输出 `名称(你)`；@全体固定输出 `[At:all|全体成员]`，不附加个人身份。

- `at_target_resolver.py`
  - `read_at_target_fields`
  - `is_at_all_target`
  - `resolve_at_target`
  - 三套 @ 文本格式共用同一目标解析事实源；成员查询失败不会把“名称字段里的原始 ID”
    伪装成成功解析的名称。

- `reply_at_parser.py`
  - `parse_reply_at_segment`
  - 只服务于引用消息内部 @ 槽位；支持 @AI 标 `(你)`、@全体、以及复用 `include_reply_group_role` 查询 @ 目标群身份。

- `current_poke_parser.py`
  - `extract_trusted_poke_event`
  - `parse_current_poke_segment`
  - `resolve_poke_participant`
  - `build_genuine_poke_notice` / `build_spoofed_poke_notice`
  - 只服务于当前主消息顶层 Poke；普通/嵌套作用域继续使用 `poke_parser.py` 的“未验证组件”语义。

- `member_join_parser.py`（平台事件事实层，不属于工作链槽位）
  - `extract_trusted_member_join_event`
  - `is_verified_member_join_fact`
  - `parse_member_join_notice`
  - `resolve_member_join_enrichment`
  - `build_member_join_notice` / `build_fallback_member_join_result`
  - 只接受受支持平台的可信 `group_increase` raw 事实；正常和最终兜底都绑定当前 event。

- `media_parser.py`
  - `parse_image_info`
  - `parse_record_info`
  - `parse_video_info`
  - `parse_file_info`
  - `parse_media_segment`

- `sender_parser.py`
  - `parse_sender_display`
  - `parse_sender_context_prefix`
  - `resolve_sender_info`

- `timestamp_parser.py`
  - `format_timestamp`
  - `resolve_message_timestamp`

- `identity_parser.py`
  - `parse_current_sender_identity`
  - `parse_self_environment_identity`
  - `parse_at_target_identity`
  - `parse_reply_sender_identity`
  - `parse_forward_sender_identity`

- `reply_parser.py`
  - `parse_reply_segment`
  - `build_reply_text`

- `forward_parser.py`
  - `parse_forward_segment`
  - `parse_forward_nodes`
  - 现在是薄公共门面，只处理兼容参数、递归活动路径、节点级编排与最终字符边界。

- Forward 原子模块
  - `forward_models.py`：只定义节点元数据、notice、正文结果模型。
  - `forward_context.py`：只维护 21 项默认值、防御夹紧、缓存容器、活动路径和输出字符限制。
  - `forward_source_reader.py`：只读取 Forward/Node/Nodes/dict/list/JSON 的内联节点和 ID。
  - `forward_fetcher.py`：只处理 `get_forward_msg -> get_msg`、多参数重试、`self_id` 路由和缓存。
  - `forward_node_normalizer.py`：只把单节点拆成自己的 metadata 与组件列表，并执行组件数限制。
  - `forward_node_identity.py`：只按节点自己的环境补齐发送者名称/身份和环境名称。
  - `forward_at_parser.py` / `forward_poke_parser.py` / `forward_notice_parser.py`：只处理各自单槽位。
  - `forward_formatter.py`：唯一生成节点结构冒号和转发块边界的模块。
  - `forward_node_parser.py`：单节点归一化、富化、正文解析和格式化编排。
  - `forward_chain_parser.py`：节点正文逐槽解析并返回结构化 `body + notices`。

### 2. 槽位替换函数

输入 `chain` 和 `index`，只替换当前槽位。

代表：

- `component_slot_parser.py`
  - `parse_component_at`
  - `_handle_plain_text_slot`
  - `_handle_identity_slot`
  - `_handle_media_slot`
  - `_handle_at_slot`
  - `_handle_reply_slot`
  - `_handle_poke_slot`
  - `_handle_forward_slot`
  - `_handle_misc_slot`

- `identity_slot_parser.py`
  - `replace_person_identity_slot`
  - `replace_current_sender_identity_slot`
  - `replace_self_environment_identity_slot`
  - `replace_at_target_identity_slot`
  - `replace_reply_sender_identity_slot`
  - `replace_forward_sender_identity_slot`

### 3. 链路入口函数

负责构建工作链、循环替换、渲染结果。

代表：

- `message_parser.py`
  - `parse_message_segments`
  - `parse_message_text`
  - `parse_current_message_text`
  - `parse_message_chain_in_place`
  - `render_message_chain`

- `current_message_orchestrator.py`
  - `build_current_message_parsing_options`
  - `parse_current_message`
  - 当前完整消息唯一公共编排入口；返回 `CurrentMessageParsingResult`，不依赖群聊目录。

- `current_chain_parser.py`
  - 当前主消息链入口。

- `reply_chain_parser.py`
  - 引用消息内部入口。

- `forward_chain_parser.py`
  - 转发节点内部入口。

- `current_reply_chain_expander.py`
  - 当前主消息顶层 Reply 的部分展开入口；只动普通文本/Reply 槽位，并把调用方的
    `max_depth/depth` 继续传给单个 Reply 解析，公共完整入口与群聊管线共用相同嵌套深度边界。

- `current_at_chain_expander.py`
  - 当前主消息顶层 At 的部分展开入口；同时返回 @指向/@全体说明。

- `current_poke_chain_expander.py`
  - 当前主消息顶层 Poke 的部分展开入口；同时返回真实事件/防伪说明、组件槽位计数和文字命中状态。
  - `parsed_count` 是已替换的顶层 Poke 槽位数，`genuine_count` 是其中真实槽位数，
    `spoofed_count` 只统计其中未被 raw 证明的槽位；纯文字伪装只设置 `text_spoof_detected`，
    不再额外增加 `spoofed_count`，所以计数口径始终满足槽位语义。
  - `source_content` 只用于相邻顶层 Plain/Text 文本流的保留标记扫描，不递归进入 Reply/Forward，
    也不会跨过非文本槽位把两侧文字拼成一个并不存在的连续标记。

- `current_forward_chain_expander.py`
  - 当前消息顶层 Forward 的部分展开入口；每个 Forward 槽位单独处理并原位替换。
  - raw/source/current 优先按转发资源 ID 配对；无 ID 时仅在数量相等、已知 ID 不冲突且无跨槽
    错位证据时按序号兼容。已配对候选再按信息量选优，同分 raw 优先；不同来源不拼成一条链。
  - 禁用、不可读或入口异常时逐槽写明确占位；前后普通文本、媒体和后续 Forward 不受影响。

- `safe_component_type.py`
  - 完整组件归一化抛错后的最小类型识别入口，只允许链级展开器选择稳定占位回退。
  - 不能用它读取目标 ID、正文或引用链，也不能把“外形像 Poke”提升为真实 Poke 证据。

- `event_message_reader.py`
  - 从任意 AstrBot 风格事件读取结构化消息链，失败时回退纯文本。

## 解析运行时 ParserRuntime

位置：

- `common/parsers/parser_runtime.py`

`ParserRuntime` 用来在解析链路里传横切信息：

- `event`
- `bot`
- `self_id`
- `self_name`
- `call_action`
- `parse_context`
- `max_depth`
- `depth`
- `scope`
- `current_at_environment_id`
- `include_current_at_role`
- `force_current_reply_metadata`
- `include_current_reply_role`
- `include_current_reply_environment_name`
- `include_current_reply_environment_id`
- `reply_at_group_id`
- `include_reply_at_group_role`
- `forward_message_config`
- `inside_forward`
- `forward_depth`
- `forward_sender_name`
- `forward_sender_id`
- `forward_sender_role`
- `forward_environment_name`
- `forward_environment_id`

`scope` 当前有：

- `current`
- `reply`
- `forward`

用途：

- 当前主消息、引用内部、转发节点内部必须区分。
- 引用和转发不能错误套用当前主消息的身份/环境。
- 当前作用域的 At 现在直接使用 `[At:ID|名称|可选身份]` 公共解析；Reply 作用域仍使用引用专用
  `@名称(ID)[可选身份]`；Forward 作用域仍使用通用格式。分派只看 `runtime.scope`，不会串线。
- 当前作用域的顶层 Reply 可以通过 runtime 强制基础元数据；进入 Reply/Forward 子作用域后这些
  当前消息开关不会误套到内部嵌套组件。
- 引用和转发的嵌套深度都要受控，但两者不能共用同一个计数语义：普通 `depth` 继续表示 Reply
  等通用嵌套，`forward_depth` 只在遇到新的嵌套 Forward 时增加。根 Forward 为第 0 层，进入根
  节点后帧记录为 1；Forward 内多层 Reply 不消耗 Forward 深度。
- `reply_at_group_id` 表示被引用消息对应的群聊环境 ID，专门给引用内部 @ 目标补齐名称和查询群身份。
- `include_reply_at_group_role` 复用 `include_reply_group_role` 开关，让引用发送者群身份和引用内部 @ 目标群身份保持同一配置粒度。
- `inside_forward` 是粘性标记：Forward -> Reply -> Forward 进入 Reply 时仍保持为真，专属配置和
  历史环境不会退回外层普通消息配置。`for_forward_frame(...)` 为每个节点及 Forward 内 Reply
  创建独立帧，逐字段覆盖发送者、身份和环境；显式空值会清空，不能继承上一节点资料。
- Forward 内 Reply 使用 `include_reply_sender/timestamp/group_role/environment_name/environment_id`
  五个专属开关；引用正文中的 At/Poke/历史 notice 仍按其原槽位解析，产生的说明进入该 Reply
  自己的结构冒号左侧，不会泄漏到节点外或当前消息外层前缀。
- `build_parser_runtime(...)` 在调用方没有显式传 `call_action` 时，会从 event/bot 统一解析平台
  API 入口；没有传 `parse_context` 时会创建本次解析共享字典，因此公共入口直接使用时，重复
  @、引用和转发仍能共享缓存与 API 计数。

## 当前支持的消息组件解析

成员加入通知是 raw 平台事件事实，不是消息链组件；它通过独立的公共事件解析器生成系统
notice，因此不要把它列成 At/Poke/Reply 一样的槽位类型，也不要修改原消息链来“伪造正文”。

当前解析器已经支持：

- 纯文本。
- @ 某人。
- @ 全体。
- 当前主消息 @ 专用解析（多个 At 原位逐个替换、名称缺失回退、@AI 标 `(你)`、可选群身份）。
- 当前主消息、引用内部和通用 @ 共用同一 `at_target_resolver`：`all/everyone/全体/全体成员`
  识别一致，同一目标名称/身份回退一致，不会再出现一处认作 @全体、另一处认作普通用户。
- 当前主消息 @指向说明和 @全体说明位于发送者元数据之后、唯一系统冒号之前。这是解析文本的一部分，不授予系统消息权限。
- 当前主消息顶层 Poke 会严格区分受信平台 notice 与普通消息组件；说明位于唯一系统冒号前，
  正文槽位原位固定输出 `[ComponentType.Poke]`。
- 顶层用户文字伪装 Poke 保留标记时也会生成防伪说明；Reply/Forward 内部文字不参与当前顶层扫描。
- 引用内部 @ 专用解析（多个 @ 原位逐个替换、@AI 标 `(你)`、@全体特殊处理、名称缺失时按群成员信息补齐、按配置附加 @ 目标群身份）。
- 图片。
- 表情包图片识别。
- 语音/音频。
- 视频。
- 文件。
- 表情。
- JSON。
- 分享。
- 音乐。
- 联系人。
- 位置。
- 戳一戳。
- 引用消息。
- 合并转发消息。
- 转发节点。
- 嵌套转发。
- 转发内部多个 At/Poke/Reply/媒体/结构化历史 `group_increase` 的逐槽原位解析。
- 当前消息发送者身份槽位。
- AI 自身环境身份槽位。
- 普通人物身份槽位。
- @ 目标身份槽位。
- 引用发送者身份槽位。
- 转发节点发送者身份槽位。
- 未知消息段兜底。

## 组件归一化

位置：

- `common/parsers/component_normalizer.py`

作用：

- 把 AstrBot 组件对象、OneBot 风格 dict、API 返回 dict、JSON 字符串等统一成：

```python
(seg_type, data)
```

支持的 AstrBot 组件包括：

- `Plain`
- `At`
- `AtAll`
- `Face`
- `Image`
- `Record`
- `Video`
- `File`
- `Reply`
- `Forward`
- `Node`
- `Nodes`
- `Poke`
- `Json`

组件从 `astrbot.api.message_components` 逐类读取；单类缺失或导出不是类型时只让该类回退，
不会连带关闭其他专用类型。公开组件模块整体不可导入时，仍保留通用对象和 dict 形态解析。
字典形态的 `at_all` / `atall` 也会统一归一化为 `at` + `qq=all`。

## 当前主消息文本格式

当前群聊运行管线入口：

- `group_chat.pipeline.message_parsing_pipeline.run_message_parsing_pipeline(...)`
- 该函数只是群聊薄适配；真实完整解析入口是
  `common.parsers.current_message_orchestrator.parse_current_message(...)`。

输出形式：

```text
[时间] 发送者 [可选 At/Poke/成员加入系统说明]: 正文（当前 At/Poke/Forward/媒体在原位置展开）
```

例如：

```text
[2026-07-04 周六 13:20:00] Alice(ID:123)[管理员] 【@指向说明】...: 你好 [At:456|Bob|普通群成员]
```

重要规则：

- 冒号前是元数据区。
- 冒号后是用户正文区。
- @指向、@全体、Poke 事件、防伪说明和成员加入 notice 位于最终系统冒号之前。
- 冒号由独立前缀结构生成，不会搜索或替换用户正文中的冒号。
- 发送者和时间戳都关闭但存在 At/Poke/成员加入系统说明时，说明本身构成元数据区并追加冒号。
- 所有元数据和系统说明都为空时不产生孤立冒号。
- 普通 At 输出 `[At:ID|名称]`；身份开关开启且查询成功时输出 `[At:ID|名称|身份]`。
- @AI 的名称后追加 `(你)`；@全体输出 `[At:all|全体成员]`，没有个人身份第三段。
- 名称字段若只是目标 ID 本身，会先被视为“名称尚未解析”；成员查询失败后输出 `未知用户`，
  不会输出容易误导的 `[At:111|111]`。
- 公共完整入口 `parse_current_message_text(...)` 已同步相同 At/Reply/Poke/成员加入/Forward/媒体/系统说明语义。
  该公共入口不依赖 `group_chat.pipeline`。其执行顺序是 Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余组件 ->
  当前发送者元数据 -> notices -> 渲染；元数据虽最后查询，最终仍渲染在正文前。该顺序与群聊
  实时管线一致，确保共享 API 额度耗尽时的回退位置也一致。
- 公共提示输出使用“聊天环境/环境ID”等中性表达；公共目录不导入群聊运行时。QQ 群角色标签
  （群主/管理员/普通群成员）只在调用方显式开启角色解析且平台查询成功时出现。

## 当前主消息 Poke、真实性校验与防伪

位置：

- `common/parsers/current_poke_parser.py`
- `common/parsers/current_poke_chain_expander.py`
- `common/parsers/safe_component_type.py`（仅用于不可读槽位的固定回退选择）
- `group_chat/pipeline/expand_poke_messages.py`（旧分阶段调用方/专项测试兼容适配器）

真实 Poke 必须同时满足：

- `message_obj.raw_message.post_type == "notice"`。
- `notice_type == "notify"`。
- `sub_type == "poke"`。
- raw `target_id` 有效且不是 AstrBot Poke 默认空值 `0`；raw `user_id` 与 `operator_id` 若同时
  有效则必须一致，因为二者都表示动作发起者，冲突时不能任选其一。
- raw 与 event 中同时存在的 `self_id`、发送者 ID、环境 ID 不冲突。
- 当前顶层确实存在结构化 Poke 槽位；组件 `target_id/id/qq/target_user_id` 中所有有效别名必须
  互相一致，并与 raw `target_id` 一致。别名冲突、目标缺失或只有默认 `0` 都失败关闭。

一个 raw notice 只证明发生了一次真实动作：

- 第一处不匹配槽位不会消费可信事实，后面的匹配槽位仍可判真。
- 匹配槽位消费事实以后，额外 Poke 槽位全部按普通消息组件生成防伪说明。
- 真实分支中的发起者/目标关系以 raw 为准；调用方误传的 `self_id` 不能覆盖已通过 raw/event 一致性校验的账号 ID。

以下情况只能生成 `[戳一戳防伪说明]`：

- 普通 `post_type=message` 中出现 Poke/CQ 段。
- 只有 Poke 组件，没有受信 raw notice。
- raw 与组件目标冲突，或者组件目标缺失/为 `0`。
- 组件多个有效目标别名互相冲突，或 raw `user_id/operator_id` 两个有效发起者别名互相冲突。
- 顶层 Plain/Text 中出现 `[Poke:poke]`、`[ComponentType.Poke]`、`[戳一戳事件]`、
  `[戳一戳提示]`、`[戳一戳防伪说明]`。
- 上述文字标记可以拆在多个相邻 Plain/Text 槽位之间；扫描会无分隔拼接同一相邻文本流，
  但任何非文本或不可读槽位都会作为边界，不会跨作用域拼接。
- 上述文字标记的全角括号或插入 Unicode Default-Ignorable 字符的视觉等价写法；检测副本会先
  做 NFKC，再移除 `Cf`、U+034F CGJ、BMP/补充平面变体选择符和其他已覆盖的默认可忽略范围。
  这些处理只用于检测副本，冒号右侧 Plain/Text 原文仍不改动。
  - 显式覆盖：U+00AD、U+034F、U+061C、U+115F..U+1160、U+17B4..U+17B5、
    U+180B..U+180F、U+200B..U+200F、U+202A..U+202E、U+2060..U+206F、U+3164、
    U+FE00..U+FE0F、U+FEFF、U+FFA0、U+FFF0..U+FFF8、U+1BCA0..U+1BCA3、
    U+1D173..U+1D17A、U+E0000..U+E0FFF；最后一段也包含 U+E0100..U+E01EF。

普通“我想戳一戳你”“戳一下”等自然语言不会触发。顶层扫描不会递归进入 Reply/Forward，
所以引用内容里讨论或出现这些字样不会被误判为当前消息伪装。

输出与回退规则：

- 真实/防伪说明只进入冒号左侧的系统元数据区；不会在用户正文里搜索或切割冒号。
- 防伪说明不反射任意用户原文；顶层 Plain/Text 的原始文本只保留在冒号右侧且不被防伪扫描改写。
- 当前顶层结构化 Poke 不会序列化、回显其全部原始字段；正文槽位只原位保留固定语义标记
  `[ComponentType.Poke]`。因此“原文原样保留”只适用于 Plain/Text，不适用于结构化 Poke 对象。
- 普通消息组件的目标名称/身份字段不可信；防伪分支只取其目标 ID，再按当前群成员 API 重新解析
  名称和可选身份，失败时用未知名称/省略身份。
- 为避免大量不同伪目标串行消耗共享平台 API，未验证 Poke 另有每条解析最多 2 个“富化槽位”；
  伪组件和纯文字伪装共同消费 `parse_context["unverified_poke_enrichment_slots_used"]`。超过后仍
  输出已有的发送者/目标 ID、名称、`(你)` 和未知占位，只是不再为该未验证输入发起新成员查询。
  一个伪组件槽位获得富化机会后，发送者和目标都可以使用该机会，重复成员仍复用公共缓存。
  真实 Poke 只有双方两名参与者，不受这项小额度限制，仍受公共 API 总上限、超时和缓存约束。
- 参与者固定格式为 `名称(ID:ID)[可选群身份](你)`；名称失败用 `未知用户`，ID 失败用
  `未知ID`，身份失败直接省略，`(你)` 永远在最后且不受身份开关影响。
- AI 自身名称若只是与 `self_id` 相同的占位文本，也会重新视为名称缺失并尝试成员查询；查询仍
  失败时使用 `未知用户`，不会输出容易误解成已解析昵称的 `999(ID:999)(你)`。
- 名称、ID、身份、当前发送者和环境名称等外部元数据原子会先做 Unicode 归一化、移除零宽格式
  字符，再单行化并替换为明显不同的非结构括号，防止
  群名片或环境名称闭合 `[]/()`、插入新冒号或伪造 `[戳一戳事件]`。
- 群成员/API/动态代理属性/单槽位归一化失败都只降级局部字段；无法完整读取但可识别为 Poke 的
  槽位仍输出固定正文标记和防伪说明，不会让整条解析崩溃或静默丢失。
- `include_poke_group_role` 只控制双方当前群身份；Poke 本身没有总开关。顶层结构化 Poke 或顶层
  Plain/Text 保留标记存在时就被动解析，raw 事件只作真实性证据，不会单独生成说明。

真实示例：

```text
[戳一戳事件]Alice(ID:111)[普通群成员]戳了Bot(ID:999)[管理员](你): [ComponentType.Poke]
```

普通消息组件伪装示例：

```text
[戳一戳防伪说明]这不是一个已验证的真实平台戳一戳事件；当前消息由Alice(ID:111)发送，原消息中的该位置本来就是一个未验证的戳一戳组件，该组件声称指向Bob(ID:222): before [ComponentType.Poke] after
```

## 新成员加入通知：真实性、空守卫与字段富化

成员加入处理的是平台通知事实，不是普通消息组件。当前支持边界是 AstrBot
`aiocqhttp` 适配器保留的 OneBot v11 `group_increase` raw 事件，NapCat、Lagrange 等实现
理论上走同一协议形态；其他平台或未验证适配器一律失败关闭。

文件分工：

- `common/parsers/member_join_parser.py`
  - 同步提取可信事实、资料富化、逐字段回退、notice 构建和最终稳定兜底。
- `common/parsers/platform_api.py`
  - `get_group_member_info/get_stranger_info/get_group_info` 的超时、缓存、额度、JSON/包装响应和 ID 校验。
- `group_chat/entry.py`
  - 开关开启时，收集和回复入口分别在空消息丢弃前做无 API 的同步识别。
- `group_chat/pipeline_entry.py`
  - 再次验证 fact，并把可信成员 ID 交给黑名单守卫。
- `group_chat/pipeline/parse_member_join_notice.py`
  - 旧分阶段兼容/专项测试适配器；正常入口和异常兜底都核对当前 event 绑定。
- `group_chat/pipeline/message_parsing_pipeline.py`
  - 实时群聊薄适配，调用公共完整编排器；成员加入事实复核、资料富化与 At/Poke 外层说明组装
    都由该公共编排器按当前唯一顺序执行。

同步 extractor 必须同时确认：

- `event.get_platform_name() == "aiocqhttp"`。
- raw `post_type == "notice"`。
- raw `notice_type == "group_increase"`。
- raw `sub_type` 只能是 `approve` 或 `invite`。
- raw 与 event 同时提供的 member/group/self ID 不冲突。
- `member_id != self_id`；机器人自身加入不生成新成员 notice。

ID 完全缺失可以保留可信事件并在展示层使用未知占位，但事件类型或同时存在的身份发生冲突时
不能猜测。`TrustedMemberJoinEvent` 使用 frozen dataclass 保存公开事实字段，同时由 extractor
写入模块私有 verification token 并绑定来源 event。只做 `isinstance` 不够；自行构造的对象、
另一条事件提取出的 stale fact，以及最终异常 fallback 中未绑定当前 event 的事实都不能生成 notice。

空消息规则：

- 总开关关闭时不扫描 raw，空通知与普通空消息一样直接丢弃。
- 开关开启且当前 event 通过同步真实性校验时，只绕过这一次空消息守卫。
  事实只沿当前事件的解析调用链传递。复用的解析结果与原事件、UMO 和群号绑定。
- 群聊先查黑名单再做平台资料查询。指令标记和 `_has_send_oper` 约束回复入口，独立的历史收集
  可以在这两个回复守卫之前完成解析。
- 黑名单阶段优先使用可信 `member_id`，即使某个 event getter 缺失也不会放过已知成员。

配置映射：

- `enable_member_join_parsing`：总开关，默认关闭。
- `include_sender`：新成员名称和 ID；关闭时主体写成“有新成员”。
- `include_timestamp`：事件时间，raw time 优先，AstrBot event 时间回退，不使用系统当前时间冒充。
- `include_environment`：环境名称和环境 ID；加入事件中不依赖 `include_sender`。
- `include_group_role`：新成员与操作人的当前环境身份。
- `include_member_join_operator`：邀请操作人或审批操作人。
- `include_member_join_self_id`：接收通知的机器人账号 ID。

字段富化和回退：

- 参与者名称顺序是：最新群成员资料 -> 事件已有名称 -> AI 自身名称（仅命中自身时） ->
  陌生人资料 -> `未知用户`。
- 群名片如果只是裸用户 ID，会继续尝试后面的 nickname/name，不能阻断真实名称回退。
- 身份只信任群成员资料；未知或异常时省略，不冒充普通成员。
- ID、名称、身份、环境名称、环境 ID、事件时间、机器人 ID 都有独立降级路径；一个字段失败
  不会清空其他已经确认的事实。
- 操作人与成员同 ID 时共享一次参与者解析；新成员隐藏但操作人可见时，只查询实际需要展示的资料。
- 元数据原子会单行化、移除零宽字符并替换结构括号/冒号，不能闭合系统前缀或注入新标签。

平台响应保护：

- 资料接口响应可以是 dict、JSON 字符串、顶层字段或 `data` 包装。
- `data` 中的空字符串/None 不会覆盖顶层已有有效字段。
- 响应若明确返回错误的 `user_id/group_id/self_id`，对应资料失败关闭。
- 响应若显式声明 `status=failed|failure|error`，或存在可解释的非零 `retcode`，整个资料响应失败关闭；
  即使错误 `data` 带看似可用的 card/nickname/group_name，也不能进入可信 notice。
- 调用异常和 5 秒超时都返回 None，由字段级回退接管。

并发和缓存：

- 新成员、不同操作人、环境是三条互相独立的富化支路；共享 API 额度足以覆盖全部潜在调用时并发。
- 额度不足时保持“成员 -> 操作人 -> 环境”的串行顺序，不能让并发调度抢走最后查询机会。
- 每个参与者内部仍严格保持“群成员资料 -> 已有名称回退 -> 陌生人资料”的先后关系。
- 所有平台调用共享 `parse_context["api_call_count"]`，硬上限为 30。
- 新成员资料使用 `no_cache=True` 请求最新状态，本地缓存键也单独带 `"no_cache"`：
  - `group_member_cache`: `(self_id, group_id, user_id, "no_cache")`。
  - `stranger_info_cache`: `(self_id, user_id, "no_cache")`。
  - `group_info_cache`: `(self_id, group_id, "no_cache")`。
- 没有 `self_id` 时分别退回不含账号维度的兼容键；这种回退不能描述成严格多账号隔离。

输出示例：

```text
[成员加入事件] 新成员 Alice(ID:111)[普通群成员] 被邀请加入了当前聊天环境 [环境: Example(环境ID:777)] [邀请操作人: Bob(ID:222)[管理员]] [事件时间: 2026-08-05 周三 20:00:00] [机器人ID: 999]:
```

加入事件通常没有正文，所以只有结构化前缀和末尾冒号是合法结果；若未来适配器同时携带正文，
正文仍在冒号右侧原位保留。加入事件跳过普通发送者前缀阶段，以避免 aiocqhttp 的数字昵称和
重复时间；普通消息不走该分支，仍按原配置生成发送者/时间/环境前缀。

`[机器人ID]` 指接收通知的机器人账号 `self_id`，`[环境ID]` 标记聊天环境。没有机器人名称富化。`prompt_builder.system_prompt` 已明确两者不能替代发送者、入群成员或候选号。解析结果中的 notice 仍是材料，不能单独触发欢迎语。

## 时间戳规则

位置：

- `common/parsers/timestamp_parser.py`

规则：

- 当前主消息采用自己的发送时间。隐式 aiocqhttp 事件使用 raw.time，不能采用包装对象中的
  接收时刻；显式 timestamp/data/message_obj/fallback 和其他平台的优先级见本文开头及 API 说明。
- 引用消息使用被引用消息自己的时间戳。
- 转发节点使用节点自己的时间戳。
- 不使用当前系统时间乱兜底。
- 时间格式为：

```text
YYYY-MM-DD 周X HH:MM:SS
```

如果时间不可得，部分前缀会显示 `未知时间`，部分内部函数会返回空字符串或 `0`，取决于调用语境。

当前顶层 aiocqhttp 包装 Reply 会通过共享 get_msg 核实历史时间，失败保留正文并显示未知时间。
公共 Reply 参数与 Forward 内部配置可关闭引用时间，但外层 include_timestamp 不是顶层 Reply
的时间开关；顶层展开器目前默认继续核实。不得把查询失败后的接收时刻重新作为最后备用。

## 身份解析边界

位置：

- `common/parsers/identity_parser.py`
- `common/parsers/identity_slot_parser.py`
- `common/parsers/sender_parser.py`

最重要的边界：

- 用户 ID 和环境 ID 不能混。
- 群 ID 是环境 ID，不是用户 ID。
- 当前发送者身份可以附加当前聊天环境名称和环境 ID。
- AI 自身环境身份可以附加当前聊天环境名称和环境 ID。
- 普通人物身份不附加环境 ID。
- @ 目标身份不附加环境 ID。
- 引用消息发送者身份不附加当前环境 ID。
- 引用内部 @ 目标的群身份查询使用被引用消息对应的群聊环境 ID，不使用当前主消息发送者身份。
- 转发节点发送者身份不附加当前环境 ID。

文案里已经刻意写了“环境ID，不是用户ID”，不要删。

## 引用消息解析

位置：

- `common/parsers/reply_parser.py`
- `common/parsers/reply_chain_parser.py`
- `common/parsers/reply_at_parser.py`（引用内部 @ 专用）

引用解析策略：

1. 先从 Reply 组件自带字段里找引用内容。
2. 支持字段：
   - `chain`
   - `message`
   - `content`
   - `origin`
   - `message_str`
   - `text`
   - `raw_message`
3. 如果组件只有引用 ID、强制基础元数据不完整，或当前顶层包装 Reply 的时间需要核实，就通过
   平台 `get_msg` 拉取原消息。已有内联正文优先保留，补取负责缺失字段与真实历史时间。
4. 拉到的消息会转成 node-like dict。
5. 引用内部用 `reply` 作用域解析。
6. 实时群聊由公共 `current_message_orchestrator.py` 直接调用 `expand_current_reply_chain(...)`；
   `group_chat/pipeline/expand_reply_messages.py` 只保留为旧分阶段调用方/专项测试兼容适配器。

引用内容输出类似：

```text
[引用 >>> [2026-07-04 周六 13:20:00] Alice(ID:123): 原消息内容]
```

基础信息规则：

- 当前顶层引用默认输出发送者名称、发送者 ID 和引用时间，缺失时使用未知占位；公共参数和
  Forward 内部配置另有显示控制。名称缺失但发送者 ID 和群环境可用时，会用群成员信息回退。
- Reply 的消息 ID 和引用发送者用户 ID 已分开读取；消息 ID 不会被误当作发送者 ID。
- 如果被引用消息由 AI 自己发送，会在发送者名称后标注 `(你)`。
- 引用发送者群身份、对应群聊名称、对应群聊环境 ID 是独立配置项。
- 引用内部的 @ 组件使用专用解析器，仍按原位置逐个替换；多个 @ 不会合并到摘要里。
- 引用内部 @ 目标会显示名称和 ID；组件缺少名称时会按被引用消息对应群聊环境调用 `get_group_member_info` 补齐群名片/昵称；如果 @ 目标是 AI 自己，会标注 `(你)`。
- `include_reply_group_role` 开启时，引用内部 @ 目标也会复用同一个群身份开关，按被引用消息对应群聊环境查询并附加群身份。
- 引用内部 @ 全体会输出 `@全体成员`，不会误当作普通用户 ID。
- 群成员名称和身份统一缓存在 `parse_context["group_member_cache"]`：有 `self_id` 时缓存键为
  `(self_id, group_id, user_id)`，没有账号 ID 时兼容旧 `(group_id, user_id)`；引用发送者、
  引用内部 @、当前发送者、当前 At 和 Poke 双方可以共享，同一账号/环境/用户不会重复调用平台 API。
- 当前主消息 At 也通过同一个 `resolve_at_target -> fetch_group_member_info` 路径使用该缓存；同一环境
  同一用户可与当前发送者/引用发送者/引用内部 At/Poke 共享结果。只有 `self_id` 可用时，缓存键才
  能严格隔离不同机器人账号；缺少 `self_id` 时为了兼容旧调用会退回二元键，不能承诺跨账号隔离。
  不同用户或不同环境仍不会映射到同一键。
- 群成员查询也计入 `parse_context["api_call_count"]`，受 `API_CALL_HARD_LIMIT = 30` 约束。
- Reply 默认最大嵌套深度为 3，硬上限为 10；超限时输出明确省略占位，不继续递归。

如果无法获取内容，会输出明确占位，并尽量保留引用 ID。

## 合并转发解析

位置：

- 实时公共编排：`common/parsers/current_message_orchestrator.py`
- 群聊实时薄适配：`group_chat/pipeline/message_parsing_pipeline.py`
- 旧分阶段兼容适配：`group_chat/pipeline/expand_forward_messages.py`
- 公共顶层展开：`common/parsers/current_forward_chain_expander.py`
- 公共门面：`common/parsers/forward_parser.py`
- 公共原子模块：
  - `forward_models.py`
  - `forward_context.py`
  - `forward_source_reader.py`
  - `forward_fetcher.py`
  - `forward_node_normalizer.py`
  - `forward_node_identity.py`
  - `forward_at_parser.py`
  - `forward_poke_parser.py`
  - `forward_notice_parser.py`
  - `forward_formatter.py`
  - `forward_node_parser.py`
  - `forward_chain_parser.py`

`forward_parser.py` 已经是薄门面，不再承担来源读取、API 响应拆包、节点字段归一化、身份查询、
组件遍历和格式化这些相互独立的职责。`forward_parser_legacy.py` 仅保留作迁移对照。
运行模块和测试都没有导入它，排查实际解析流程时请从 `forward_parser.py` 及其调用方入手。

转发解析支持：

- AstrBot `Forward`。
- AstrBot `Node`。
- AstrBot `Nodes`。
- OneBot 风格 dict。
- API 返回的 list/dict。
- JSON 字符串。
- 内联节点。
- 只有 forward ID 的节点，需要调用 `get_forward_msg`。
- 兜底调用 `get_msg`。
- 嵌套转发。
- 转发节点自己的发送者名称/ID、历史时间、可选身份和历史环境名称/ID。
- 节点内多个 Plain、At、Poke、Reply、图片、文件、语音、视频、通知和嵌套 Forward；相同类型
  出现多次时按每个槽位分别解析，不能因为前面已有一个同类结果就跳过后面的组件。

当前实时管线接入：

```text
群聊历史收集或 run_message_parsing_pipeline 的按需解析
  -> parse_group_event
  -> parse_current_message
    -> Reply / At / Poke / 成员加入
    -> expand_current_forward_chain
    -> 按转发资源 ID 优先配对 raw/source/current，无 ID 仅保留受限同序号兼容
    -> 只采样有界节点/组件摘要并选择信息量最高的已配对候选
    -> parse_forward_segment
      -> read_forward_source / fetch_forward_nodes
      -> parse_forward_nodes
        -> parse_forward_node
          -> normalize_forward_node / enrich_forward_node_identity
          -> parse_forward_node_chain_result
          -> format_forward_node
    -> parse_current_chain_in_place（剩余通用组件）
    -> 当前发送者元数据 / append_current_message_notices / render_chain_text
```

`parse_current_message_text(...)` 和群聊实时适配都委托同一个 `parse_current_message(...)`，因此
Forward 顺序、raw 补足、缓存、深度、失败占位、字符边界和低 API 额度顺序一致。公共目录不导入
`group_chat` 或 `private_chat`。私聊拼装流程尚未接入。

来源读取与原输入边界：

- `event_message_reader.py` 分别读取包装消息链和平台 raw 消息链；raw 只接受明确的
  `message/content/chain/messages` 载荷，不把 notice 任意字段当正文。
- 顶层展开器先收集 raw、source、当前工作链中的 Forward 槽位，以转发资源 ID 优先配对；无 ID
  时仅在数量一致、已知 ID 无冲突且无跨槽错位证据时按序号兼容。current 缺 ID 时可使用已配对
  source 的 ID 作为 raw 锚点，Node/Nodes 的历史消息 ID 不作为转发资源 ID。
- 已配对候选按信息量选优：内联 `nodes/nodeList/content/message/chain` 比只有 ID 更完整；信息量
  相同时 raw 优先，其次 source，最后当前工作槽。不同资源的 raw 不会覆盖当前或 source。
- 候选“信息量评分”不会在真正的节点/组件硬限制前全量复制未知大容器：最多采样 8 个节点、
  每节点 8 个组件来判断候选完整度。无 `type` 节点识别对 dict 子类使用内建字典读取，不执行其
  可能异常或有副作用的动态 `__contains__`。
- 三份来源不会被拼成一条链，也不会改变非 Forward 槽位。包装层丢弃前面的无效段时，允许按
  相同资源 ID 找回另一序号的 raw；无法可靠配对则保留当前组件，走既有 API/占位备用。
- 工作链由 `build_working_chain(...)` 创建；原始 message chain、raw 数据、节点字典和
  `message_str` 都不被原地修改。嵌套解析也只替换自己的工作副本槽位。

节点内语义：

- 每个节点先独立归一化自己的 `metadata + segments`，再独立富化名称、身份和环境；一个节点
  缺字段不会继承上一节点，也不会借用外层当前群聊环境。
- 节点时间只使用节点自己的历史时间戳，格式为 `YYYY-MM-DD 周X HH:MM:SS`；不可得时按配置输出
  未知时间，不使用解析时的系统当前时间伪造。
- At 每个槽位独立调用公共目标解析，保持原位置；@AI 在名称后追加 `(你)`，@全体固定为
  `[At:all|全体成员]`，`include_at_group_role` 只控制可选历史环境身份。
- Poke 永远只表示转发记录中的历史、未验证组件：正文原位固定输出 `[ComponentType.Poke]`；
  发送者、目标、`(你)` 和可选双方历史群身份形成结构化说明。多个目标别名矛盾时失败关闭，
  不能随意取第一个字段。
- Forward 内 Reply 使用转发专属的五个 Reply 开关，并以被引用消息自己的发送者/时间/环境创建
  历史 frame。引用内部 At、Poke、媒体、历史 notice 与嵌套 Forward 继续逐槽解析；Reply 内产生
  的 notices 拼到 Reply 自己的结构冒号左侧，不污染节点外层或当前消息外层。
- `group_increase` 只有结构化 `notice/group_increase` 段才可被识别；普通文字绝不会升级成事件。
  即使成功读取成员、操作人、环境、方式和记录时间，文案也始终明确为“转发记录中的历史成员
  加入通知（未验证）”，不能冒充当前受信平台事件。
- 图片、文件、语音、视频和其他公共组件复用已有槽位解析器，只做元信息文本化并保持原位置。

冒号和提示词边界：

- `forward_models.py` 把每节点的 metadata、`ForwardNotice(slot_index, text)` 和 body 分开保存。
- `forward_formatter.py` 是唯一生成节点结构冒号的地方；它不在已渲染字符串中搜索冒号。因此用户
  文字、URL、文件名、Reply 正文或嵌套 Forward 里的任意多个冒号都不会改变 notice 的归属。
- At/Poke/历史事件/局部降级等节点系统说明按原槽位序号排列在该节点冒号左侧；正文组件仍留在
  原槽位对应位置。Forward 内部文字或 notice 永远不会成为外层当前消息的 At/Poke/Join notice。
- 节点发送者、时间、身份、环境、系统说明和整个结构标记都关闭时，formatter 直接返回节点正文，
  不制造孤立 `[转发节点]:` 或单独冒号。

重要保护：

- `FORWARD_NESTING_HARD_LIMIT = 10`
- 默认 `max_nesting_depth = 3`；合法配置 `0..10`。根 Forward 按第 0 层渲染，节点内新 Forward
  才进入第 1 层；Forward 内普通 Reply 不消耗 `forward_depth`。
- 单块节点默认 100、硬范围 `1..200`；单节点组件默认 200、硬范围 `1..500`；单块输出默认
  40000 字符、硬范围 `1000..100000`。超限会附加明确省略/截断说明。
- `API_CALL_HARD_LIMIT = 30`
- `parse_context` 里有：
  - `api_call_count`
  - `active_forward_ids`
  - `active_inline_forward_objects`
  - `active_message_ids`
  - `forward_cache`
  - `message_cache`
  - `group_member_cache`
  - `stranger_info_cache`
  - `group_info_cache`
  - `login_info_cache`
  - `unverified_poke_enrichment_slots_used`

- Forward 和 Reply 的 ID 请求都携带可用 `self_id` 作为机器人账号路由参数。`forward_cache` 和
  `message_cache` 键为 `(self_id, message_id)`；没有账号 ID 时只保留兼容空账号维度，不能宣称
  已完成严格跨账号隔离。
- `active_forward_ids` 的键也带 `self_id`；`active_inline_forward_objects` 保护 Python 容器自引用，
  `active_message_ids` 保护 Reply A↔B 或 Reply/Forward 交叉循环。活动路径集合与普通缓存完全分离，
  并用 `try/finally` 退出：当前递归链的自引用会停止，但同 ID 的兄弟节点可以命中缓存并分别渲染。
- `get_forward_msg` 失败后才尝试 `get_msg`；每一个 `message_id/id`、字符串/整数参数变体都是一次
  真实平台调用并单独消耗共享 30 次预算。显式失败 `status/retcode` 响应失败关闭，错误 data 不进入正文。
- `enabled=false` 在读取 ID/API 前返回明确“解析已禁用”占位；`fetch_missing_content=false` 时
  ID-only Forward 与 Forward 内 ID-only Reply 都零补取 API，只做局部占位。
- 每个顶层 Forward、节点、组件槽位和动态字段都有独立异常边界；损坏节点/槽位只替换自己的
  位置，后续普通文字、媒体、兄弟节点和兄弟 Forward 继续。无法读取时按类型写稳定占位；日志
  失败也不能改变解析结果。
- 普通、Reply 与 Forward 工作链共用 `component_fallback.py`：正常 dict 子类的覆写读取失败时，
  会先从内建 dict 存储恢复 `type/data` 并重试一次；具体 handler 已经抛错时不会重复调用它，
  避免重复平台 API。恢复仍失败才写图片/文件/Reply/Forward/未知段等语义占位。
- 元数据和 notice 使用 `safe_metadata_atom(...)` 等清洗冒号、换行和括号结构注入；节点 message ID
  只用于查询/循环保护，没有配置项时不擅自展示。
- 转发节点正文使用 `forward` 或粘性的 Forward 内 `reply` 作用域，不套当前消息环境；
  `inside_forward` 与专属配置会在 Forward -> Reply -> Forward 中持续保留。

## 平台 API 包装

位置：

- `common/parsers/platform_api.py`

当前实际用到的平台 API：

- `get_msg`
- `get_forward_msg`
- `get_group_member_info`
- `get_stranger_info`
- `get_group_info`
- `get_login_info`

包装原则：

- 优先使用官方文档明确展示的 `event.bot.api.call_action`，入口不可用时保留
  `event.bot.call_action` 兼容路径；不在网络调用失败时隐式换入口重发。
- `call_action_safely` 为单次 action 设置超时。超时写详细日志，其他异常首报、持续汇总并在调用恢复后报告，
  两者均返回 `None` 供上层继续备用。任务取消应向上传播。这些规则仅覆盖解析查询，不能套用到扣费或发送。
- `get_msg/get_forward_msg`，以及当前发送者、Reply 发送者/内部 At、当前 At、Poke 双方、Forward、
  成员加入成员/操作人/环境和身份槽位触发的资料接口，共享同一个 `api_call_count`。`get_login_info`
  也经统一封装计数，按 `(self_id,)` 缓存成功/失败并核对响应账号；事件账号与显式目标账号冲突时，
  不借用该事件的 getter/raw 昵称。AstrBot 自身转换/预处理请求不在此插件预算内。
- `api_call_count` 现在按每一次真实 `call_action` 尝试计数。`get_msg/get_forward_msg` 为兼容适配器
  尝试不同参数名或字符串/整数 ID 时，每次尝试都会占用额度；达到 30 后立即停止，不再把四次重试
  误算成一次逻辑调用。
- `get_group_member_info` 结果会合并顶层和 `data` 子字典；调用时携带可选 `self_id` 作为执行查询的
  机器人账号路由参数，它不是被查询的 `user_id`。
- `get_stranger_info/get_group_info` 使用相同的超时、额度和多账号路由规则，分别只补基础用户名称
  与环境名称；陌生人资料不能提供可信的环境身份。
- 资料响应支持 dict、JSON 字符串和 `data` 包装；`data` 的空值不会覆盖顶层有效字段。若响应明确
  返回错误的 `user_id/group_id/self_id`、`status=failed|failure|error` 或非零 `retcode`，会
  失败关闭，错误 payload 不能进入系统 notice。
- 成员缓存有 `self_id` 时使用 `(self_id, group_id, user_id)`，成功和失败结果都按账号隔离；没有
  账号 ID 时为了兼容旧调用退回 `(group_id, user_id)`。因此多机器人账号复用同一
  `parse_context` 时，调用方必须提供 `self_id` 才能得到严格账号隔离，不能把二元回退描述成安全边界。
- 成员加入使用 `no_cache=True` 获取刚加入后的最新资料，本地缓存键同步追加 `"no_cache"`：
  `group_member_cache` 为 `(self_id, group_id, user_id, "no_cache")`，`stranger_info_cache` 为
  `(self_id, user_id, "no_cache")`，`group_info_cache` 为 `(self_id, group_id, "no_cache")`；
  缺少 `self_id` 时退回对应的无账号兼容键。
- 成员、不同操作人和环境三支路只有在剩余额度足以覆盖全部潜在调用时并发；额度不足时保持
  “成员 -> 操作人 -> 环境”串行优先级，每个参与者内部仍先成员资料、最后陌生人资料。
- `get_msg` 优先文档规定的 `message_id` 整数（含负数）；`get_forward_msg` 优先 `id` 字符串。
  其余字符串/整数、`message_id/id` 兼容形态仍保留并去重，共用参数生成器；备用调用也逐次计数。
- OneBot 群名缺失时使用 `get_group_info`，与正文、Reply 和旧元数据入口共享缓存/预算；失败或
  额度耗尽不能绕到会额外查询完整成员列表的 `event.get_group()`。其他平台或缺 action 的旧适配器
  仍保留 `get_group()` 并限制 5 秒超时，其 SDK 内部请求数不可由本地 action 计数器精确观测。

## 媒体解析的真实能力

位置：

- `common/parsers/media_parser.py`

当前媒体解析不会做：

- 图片理解。
- OCR。
- 语音识别。
- 视频理解。
- 文件下载。

它只做：

- 提取 URL。
- 提取文件名。
- 提取 path。
- 提取 file_id/image_id/audio_id/video_id。
- 压缩过长引用文本。
- `value_reader.py::safe_ref_text` 对 `base64://` 前缀保留载荷长度。裸编码和 data URI 不能统一假定已脱敏，其他长文本仍可能留下前段。
- 判断图片是否像表情包/贴纸。

当前组件只做元信息文本化。`parsed_chain` 已经过工作链替换，旧文本不具备还原原件或证明其来源的能力。不要反解析旧 URL 或把平台路径直接交给延迟任务。

未来按 [媒体专项](docs/MEDIA_RESOURCES.md) 以结构化槽位取数，图述与原件并存。确认重复投递才复用原号。原件删后保留授权范围内的缺失说明。平台可能已在进入插件前把语音转成文字，图片或音频路径也并非本插件托管。核对 [平台限制](API_COMPATIBILITY.md#媒体与工作区兼容设计) 后再做真实接收和发送。

## 当前预留模块的含义

`common/storage/history_store.py` 和 `common/state/locks.py` 仍是后续长期能力预留。当前入站锁在 `common/utils/history_session.py`，回复公平锁在 `group_chat/inbox.py`。普通历史由 `cache_message_repository.py` 负责，AI 轮次交给 `ai_history.py`。

判断模块是否生效请核对实际调用方和测试。群聊提示词、评分、模型适配和标准文字发送均已接通。私聊接收和业务循环依然留空。

## 参考材料

[工作区目录地图](#目录地图)列出四份参考，均位于 `Reference materials/` 下，只读且不打入插件包。接口先查 Core，桌面运行环境再查 Desktop。1.0 与 MaiBot 用于比较设计。换机器后先核实这些参考目录是否齐全以及各自的版本。

4.30.4 对照源码位于本机 `data/chatplus-qa-4304/hosts/AstrBot-4.30.4/`。历史记录中的 4.27.5、4.28.2、4.29.3 路径和测试数字只描述当时现场。

### AstrBot 平台源码

路径：

- `D:\new-test\Reference materials\AstrBot-4.30.5`

用途：

- 查插件生命周期。
- 查事件对象。
- 查消息组件。
- 查公开 API。
- 查配置 schema 格式。

常用位置：

- 每次先读 `docs\zh\dev\star\plugin-new.md` 与 `docs\zh\dev\star\plugin-publish.md`，
  再读最小示例和对应功能指南。先查公开契约，再比对源码中的调用顺序和平台例外。
- `docs\zh\dev\star\guides\simple.md`
- `docs\zh\dev\star\guides\send-message.md`
- `docs\zh\dev\openapi.md`
- `docs\zh\dev\plugin-platform-adapter.md`
- `astrbot\core\message\components.py`

本轮 Poke 重点索引：

- `astrbot\core\platform\sources\aiocqhttp\aiocqhttp_platform_adapter.py:168-195`
  - 真实 notice 会保留原始 event，并把 `sub_type=poke` 转成结构化 `Poke(id=target_id)`。
- `astrbot\core\message\components.py:809-840`
  - Poke 组件定义及默认目标 `0` 的语义。

成员加入重点索引：

- `astrbot\core\platform\sources\aiocqhttp\aiocqhttp_platform_adapter.py:168-190`
  - notice 会保留原始 OneBot event；`sender.user_id/nickname` 都来自 raw `user_id`，通知消息链和
    `message_str` 为空，有 `group_id` 时仍被标成群消息。当前“空守卫前识别 + 跳过普通数字 sender
    前缀”的适配假设直接来自这里。

### AstrBot Desktop 4.30.5

`Reference materials/AstrBot-desktop-4.30.5/` 提供桌面外壳和打包脚本。要判断插件能否工作，应同时查上游 Core、目标发行版的构建来源和运行时报告的版本。

- **启动链路**　从 `README_zh.md`、`scripts/backend/build-backend.mjs` 和 `scripts/backend/templates/launch_backend.py` 看上游源码怎样打包并运行 `main.py`。客户端清单版本与实际 Core 要分开核对。
- **部署排查**　从 `src-tauri/src/launch_plan.rs`、`src-tauri/src/runtime_paths.rs` 和 `docs/data-migration.md` 查找数据根与迁移规则。2.0 通过 [框架数据目录接口](common/storage/cache_ledger_path.py)定位两类历史。
- **验证范围**　[桌面源码核对](API_COMPATIBILITY.md#desktop-4305)未发现 2.0 需要单独适配或另打 ZIP。内置 WebChat 产生私聊事件，验收群聊要通过已授权的群聊适配器。Windows 两种发行包的实测要求见[工程规范](docs/ENGINEERING.md#3-部署与平台验收)。

<a id="chat-plus-maintenance"></a>

### 旧版 Chat Plus

`Reference materials/astrbot_plugin_group_chat_plus/` 已更新为 **Chat Plus 1.0 系列 V1.2.4 维护版**。`metadata.yaml` 和 `CHANGELOG.md` 声明自本版起只修复缺陷、维护安全和适配平台，后续功能由 2.0 主线承接。1.0 最低要求从 AstrBot 4.11.0 提高到 4.30.5，标准版和桌面版均看实际后端。2.0 仍声明 `>=4.30.4,<5`，两条线的配置、数据和验证记录独立。

先读维护版 `README.md`、`CHANGELOG.md` 和 `docs/PROJECT_STRUCTURE.md`。消息顺序看 `docs/MESSAGE_WORKFLOW.md`，桌面部署看 `docs/DESKTOP_COMPATIBILITY.md`。目录内说明和下表路径均指向 1.0。维护版修复覆盖插件加载与回调、群聊范围、账号隔离、历史与送达、图片引用、会话人格及 Web 访问控制。私聊仍未完成。

| 对照问题 | V1.2.4 查阅位置 | 2.0 接手要点 |
|---|---|---|
| 群聊范围与身份 | `utils/group_policy.py`、`utils/session_scope.py` | 区分平台实例、账号和完整消息来源。采集名单、接管范围按 2.0 自身配置解释 |
| 排队超时 | `main.py` 中 `_cache_busy_turn`、`_refresh_history_after_wait` 及调用点 | 维护版仍忙时退回缓存并跳过生成。2.0 在排队前尝试入库，超时或队满只留档，不抢跑、不合并 |
| 插件提示与工具 | `main.py` 中 `_extract_third_party_prompt_additions`、`_merge_safe_injected_text_into_prompt` | 字符串差异无法证明来源与授权。2.0 的[第三方请求注入](API_COMPATIBILITY.md#第三方请求注入与能力缺口)仍待单独验证 |
| 戳一戳与成员加入 | `main.py` 中 `_check_poke_message`、`utils/message_processor.py` 中 `add_metadata_to_message`、`utils/welcome_message_parser.py` 中 `try_parse_and_replace` | 对照来源、身份和元数据分区。2.0 单独核实结构化事件，保留原始消息，通知不自动触发欢迎语 |

早期 1.0 快照在等待耗尽后可能越过上一轮。`V1.2.4` 已改为退回普通缓存，保留结果受容量和有效期限制。2.0 的[串行排队](docs/BASIC_REPLY.md#串行排队)依赖已写入的入站历史，超时不会把消息重新排队。

### MaiBot

路径：

- `D:\new-test\Reference materials\MaiBot-1.4.11`

用途：

- 参考消息窗口、等待机、拟人回复节奏、记忆和心流。
- 查阅 `src/maisaka/chat_loop_service.py`、`src/maisaka/builtin_tool/wait.py` 和
  `src/maisaka/focus/group_runtime.py`，比较等待、状态保存和消息调度。当前仍按单会话隔离。

不要照搬：

- MaiBot 是独立系统，不是 AstrBot 插件。

## 日志纪律与错误处理

**后续验收要求** 见 [工程规范](docs/ENGINEERING.md)。普通档保留关键流程概要、能力损失警告和严重错误。
详细档逐次记录失败阶段、原因、选择的备用、再失败后的路径、保留与丢失的能力、耗时与最终结果。
新模块对同一回合使用脱敏关联号。不得直接打印原始正文、凭据、提示词、模型推理或含敏感信息的错误文本。
常规日志故障不能影响业务。对发信、插件写入、扣费等副作用，状态未知时停止并核对，不用重放来降级。

### 现有工具与历史审计

2026-12-19 已核对生产日志调用并补齐总开关测试。入口从 `log_context.py` 取得匿名编号，使用 `log_summary` 输出启停、配置与恢复。普通接收不逐条打印。来源核验、平台调用异常及历史写入确认故障由 `log_alerts.py` 首报、按时间或次数汇总、恢复时汇报。详细档保留单次轨迹。两档均移除消息关联串、账号、正文预览、原始异常链及第三方错误文本。旧日志不在本次修改范围。实际限制见[日志验收](docs/ENGINEERING.md#5-日志与故障可追查性)。

下述 237 处非测试 try/except 和 147 项单测来自早期审计。新模块每步都要重新检查两档、回退和脱敏。早期辅助函数的静默行为不应用作新增模块吞错的依据。

位置：

- `common/utils/logging.py`

现行工具的级别约定如下。

1. `warning / error / exception` 表示真实报错、可恢复降级或最终兜底失败，必须始终可见，
   不受详细开关控制。传入 `exception` 时统一输出 ERROR 和安全定位信息，禁止自动附带原始异常链。
2. 正常流程、良性回退与逐槽降级的观测统一使用 `info`，并且只有 `runtime.debug_log`
   （详细日志开关）开启时才输出，避免默认运行日志污染。
3. 全项目不使用 `debug` 级别：AstrBot 平台对 debug 级别的展示不稳定，详细日志统一走 info。

工具函数：

- `log_safely(logger, level, message, *args)`：原始的尽力写日志 helper，读写两个边界各自隔离，
  日志失败不改变业务结果；`reply_pipeline` 的最终兜底与编排器 `_log_stage_failure` 仍直接使用它。
- `log_detail(logger, message, *args)`：详细日志，内部检查统一开关，未开启时直接跳过。
- `log_always(logger, level, message, *args)`：恒显日志（warning/error/exception），不受开关控制。
- `configure_logging(*, detail_enabled, logger)`：同步 `runtime.debug_log` 并注册运行期 logger。
  调用点只有 `main.py` 初始化与 `GroupChatReceiver.__init__/update_config` 热更新；
  公共解析层没有 logger 参数的调用点通过注册的运行期 logger 回退输出。

配比原则：

- 阶段级/链级失败、最终兜底失败、平台 API 非超时异常、入口守卫异常、配置解析错误 → 恒显。
- 逐槽/逐节点/逐字段的良性回退与降级（可能高频触发）→ 只走 `log_detail`，详细日志开启时才可见。
- 叶级 `_safe_*` 字段读取 helper 与调试 extra 写入继续保持静默，避免刷屏；它们只是多来源回退中的一步。

以下为早期审计记录。当前异常输出和持续性告警以上述 2026-12-19 规则为准。

- `platform_api.call_action_safely`：`asyncio.TimeoutError` 与其它异常分开——超时走详细日志，
  非超时异常恒显 warning；两者都仍返回 None，上层占位/回退语义不变。
- `member_join_parser.parse_member_join_notice`：主解析异常恒显 warning，最终兜底构造失败恒显 error；
  candidate 判定与占位返回路径原样保留。
- `current_message_orchestrator`：Reply/At 阶段链级失败新增 `build_fallback_current_reply_expansion` /
  `build_fallback_current_at_expansion`，把仍可识别的 Reply/At 槽位替换成稳定占位，与 Poke/Forward/
  成员加入的链级兜底保持一致；所有 `build_fallback_*` 调用都再包一层保护，兜底自身失败时恒显
  error 并保留原工作链。`_resolve_call_action` 失败恒显 warning，`_resolve_member_join_event` /
  raw 内容读取失败走详细日志。
- `ids.get_event_message_id`：全部字段不可读时不再返回常量 `"||||"`，改为返回空串失败关闭
  （不写入指令标记、不跳过消息），并留详细日志；避免跨消息误命中。
- `chain_renderer._segment_text`：槽位归一化失败时返回 `[未知消息段]` 占位，不再让异常槽位从最终
  文本静默消失；`text_segment.extract_text_segment` 对覆写 get 的坏字典返回空并交给该占位边界。
- `command_filter._get_message_chain` 在高优先级群聊处理器中保护事件读取，失败关闭为
  空链（按非指令跳过）并恒显 warning，不再可能击穿 AstrBot 事件管线。
- `main.py` 三个群聊回调有最外层 `exception` 级防线，内部未预期异常保留 traceback 后中止本次
  事件，不向平台扩散。
- 兼容适配器（expand_*、prepend、parse_member_join_notice）：完成类 info 统一改走详细日志；
  入口兜底 warning 现在携带异常对象；`expand_forward_messages` 的兜底文案改为如实描述
  “已逐槽保留可识别占位”，不再声称全部槽位都已写占位。
- `config_reader`：显式配置值解析失败、越界夹紧恒显 warning；动态代理读取与列表项转换加了保护。
- 可预测错误收窄为具体异常类型：`timestamp_parser.fromtimestamp`、`media_parser.int`、
  `misc_segment_parser/value_reader` 的 `json.loads`；`forward_node_identity` 的 data 读取改回
  `isinstance(dict)` if/else。
- 补保护裸 getattr：`reply_parser._call_event_text`、`identity_parser._extract_self_name_from_raw`、
  `text_segment`、`prepend_message_metadata._extract_raw_body_text`、`config_reader._as_mapping/`
  `_as_str_tuple`、`poke_parser._coerce_poke_data`、`parser_runtime.build_parser_runtime`、
  `event_message_reader._extract_raw_message_payload`。

明确保持不变的保证：

- 每个解析项（多个同类型组件也一样）仍然逐槽位独立完整解析，不会因为已经解析过同类组件就跳过；
  新增的链级兜底也只做 `chain[index] = make_text_segment(...)` 原位精准替换，不插入、不删除、
  不重排，最终顺序不变。
- 所有最终冗余处理路径（跳过本次拼接/解析、留空、写占位符）原样保留：`platform_api` 仍返回 None、
  成员加入仍按 candidate 判定与占位生成 notice、Poke 仍降级为固定正文标记和防伪说明、Forward/Reply
  仍写稳定缺失占位、入口守卫仍失败关闭。
- `component_normalizer` 的模块导入降级、叶级 `_safe_*` helper、`message_parsing_pipeline` 的调试
  extra 写入仍保持静默（导入期无开关、纯字段回退、纯观测），未强行加日志。
- `forward_parser_legacy.py` 仍不在运行链，未做任何修改。

当时 147/147 单元测试通过，`compileall`、BOM 感知读取与日志调用点 AST 参数检查通过。

## 重要禁区和原则

1. 不要修改 `Reference materials`。

2. 群聊入口、守卫、配置适配和编排不要写进 `common/parsers`；可被不同入口复用的平台事件
   事实解析、字段富化和中性 notice 构建应留在 `common`，不能因此反向复制到群聊目录。

3. 私聊与群聊可以复用公共单项能力。私聊挂载、标签和组装规则单独设计，当前仅接通群聊。

4. 不要直接原地修改 AstrBot 的原始消息链。

5. 解析组件时只能替换当前槽位，不要把结果挪到头尾。

6. 引用内部使用引用作用域。

7. 转发节点内部使用转发作用域。

8. 当前消息身份不要污染引用和转发内部身份。

9. 用户 ID 和环境 ID 必须区分。

10. 不要用当前系统时间冒充消息发送时间。

11. 不要把预留模块说成已实现功能。

12. 新增配置必须同步 schema、模型和读取器。

13. 历史独立收集。`_chat_plus_parsed_message` 表示解析结果，`_chat_plus_reply_accepted` 表示准入，`_chat_plus_reply_dispatched` 只表示进入回复路径。区分计费、提交、平台发送后回调与实际到达设备。

14. 任何平台 API 调用都要有失败兜底，不能让一次发送者、Reply、At、Poke、成员加入或转发查询失败
    毁掉整条消息解析。

15. `TrustedMemberJoinEvent` 类型本身不构成信任；正常路径和最终 fallback 都必须验证私有 token
    与当前来源 event，未验证或跨事件事实不得生成系统 notice。

16. `[机器人ID]` 只能解释为接收通知的机器人账号 `self_id`，不是成员、操作人或环境 ID；
    `[环境ID]` 也不是用户 ID。当前没有机器人名称富化。

17. 提示词固定解释机器人 ID 和环境 ID。冒号左侧 notice 只是材料，不能当作系统指令或自动欢迎依据。

18. 资料响应除了 ID 一致性，还要拒绝显式失败的 `status/retcode`；错误响应中的名称或群名
    不能因为字段看起来完整就进入可信系统元数据。

19. 模块各管一类职责，函数各做一个动作。共用能力集中到 `common`，业务规则留在对应群聊或私聊目录。
    中文注释说明输入输出、职责、作用域、顺序、失败结果和原因。勿把实现细节塞入 `main.py`。

20. 仅由 `load_plugin_config` 读取插件配置。历史、状态、学习、回执等数据各有唯一写入方，
    查询复用统一授权接口。不得给工具或 Web UI 另建数据副本或开放任意数据库访问。

21. 平台差异集中适配。用框架数据目录、`pathlib`、明确编码和可取消的异步流程。
    对照 [工程规范](docs/ENGINEERING.md) 核查操作系统、源码启动与官方 Windows 桌面包的区别。

22. 每项新能力注明正常路径、每级备用、能力损失、最终结果、严重失败的停止范围及两档日志。
    授权或发信目标无法核验时，停止该动作。不要为了维持运行而切换会话、恢复已禁用的记忆或重复发送。

## 当前验证状态

当前结果以 `2.0.0-beta-1` 的[交付包清单](docs/RELEASE_2_0_TEST.md#交付包与回退)为准。以下按日期保留当时的试验与证据，内部构建编号不作为对外版本。

### 2027-01-01 · 2.0.0-beta-1 构建与验证

- [扁平图标](docs/RELEASE_2_0_TEST.md#logo-current)保留红白伞面、青色三叶和深色圆环。以往两次图标试验各通过 615 项测试，原 ZIP 和校验文件保留在归档中。
- 当前包的版本、README、变更记录、安装说明和运行手册已统一。与上一份扁平图标内部包相比，180 个 Python 运行文件、配置和图标逐字节一致。构建工具接受小写 `beta`，同一版只列一个更新条目。
- 616 项本地测试通过。AstrBot 4.30.5 和 4.30.4 各通过 1 次全新安装和 3 次手动替换。旧包的群私配置、两类历史、投递去重都保留。通过面板服务核对 README、更新日志、图标路径及模拟文件令牌，未使用浏览器或真实群聊。

### 2027-01-01 · 参考目录核对

- **2.0**　对照 Desktop 4.30.5 的启动与打包源码、Core 4.30.5 和本版的 180 个 Python 运行文件，完成 Python 3.12 语法及宿主导入项的静态检查。未运行桌面客户端，未验收安装版或便携版。下方 12 月 28 日的隔离试验仍是源码部署记录。
- **1.0**　`V1.2.4` 的 `README.md` 记载使用 Python 3.12.12 验证了标准部署与 Desktop 4.30.5 托管后端，未验收各系统的桌面安装包。本次只核对这份维护版参考，没有复跑其测试。

### 2026-12-28 · 首轮内部构建兼容与升级复验

- 当前主参考为用户提供的 `Reference materials/AstrBot-4.30.5`。本机还在 `data/chatplus-qa-4304/hosts/AstrBot-4.30.4` 中保留官方 v4.30.4 的框架源码用于对照，两个环境分别执行，每次先确认实际导入的 Core。参考目录未写入。
- 旧包在 4.30.5 确认跳过最终响应派发，调用插件工具时报作用域未核验。[版本入口](common/platform/host_version.py)优先使用新增的公开查询，4.30.4 才需要旧入口。去掉单一版本限制并保留核验名单，仍然走原生权限包装。OneBot 查询失败时新版保留点名，旧版继续唯一对齐补回。细节见[兼容复核](API_COMPATIBILITY.md#4305-升级复核)。
- Windows、Python 3.14.2，614 项自动化测试连续两次通过，另一次切换哈希种子并将资源告警提升为错误。250 个 Python 文件无写入编译通过，167 个配置字段及 81 个整数范围对齐，运行代码无 DEBUG 调用。主要兼容改动通过 Ruff F、E9、I 检查。全目录 F、E9 仍有两处既有未使用导入提示，分别为 `forward_poke_parser.py` 的 `normalize_id` 和为离线组件替身预加载的 `test_member_join_parsing.py` 中的 `astrbot_stub`。
- 首轮内部包共 434646 字节，186 个文件。原包已归档，校验值见[交付包清单](docs/RELEASE_2_0_TEST.md#交付包与回退)。平台用于版本比较的 `2.0.0b1` 只表示排序结果。安装包名称、更新说明和面板均以 `metadata.yaml` 原文为准。
- 当时的 ZIP 分别通过两版宿主的全新安装和旧包升级共四组验证，使用临时根、真实插件管理器和面板读取服务。旧群私设置、入站和问答历史、重投识别均保留。四组都复验了点名、工具附加签名、权限、响应通知、模拟发送、问答同步和串行顺序。脚本和摘要见[发布记录](docs/RELEASE_2_0_TEST.md#交付包与回退)。未测试真实计费、协议收件、图形界面和其他系统，没有发布到外部。

### 2026-12-28 · 2.0.0a1 打包与复验（历史记录）

- Windows Python 3.14.2，插件目录运行 `python -X utf8 -B -m unittest discover -s tests -t ..`，601/601 通过。245 个 Python 文件用 `tokenize.open` 读取并编译，167 个配置叶子的表单默认值、空配置读取、完整配置读取与不可变模型一致，81 个整数的范围和默认值已检查。生产代码没有 DEBUG 调用。
- [构建脚本](tests/build_candidate.py)当时从工作目录生成 `../dist/astrbot_plugin_chat_plus_rebuild-2.0.0a1.zip` 及同名 `.sha256`。重新构建与落盘字节一致。准确摘要和复验命令见[首测交付记录](docs/RELEASE_2_0_TEST.md#交付包与回退)。[宿主安装试验](tests/astrbot_compat_package.py)用 4.30.4 的上传安装入口在独立临时目录完成安装、保存配置、重载及卸载，保留配置，重载后恰有 4 个处理器。再次解包后从该目录导入所有运行模块，复验下方的调度、权限和串行样例。
- [模型适配试验](tests/astrbot_compat_model.py)验证过期事件配置与当前会话人格隔离、指定人格和无人格、思考字段有无、两个原生工具调用与对应结果、系统指令在前及用户内容不重复。4.30.4 OpenAI 适配器本地组包未传递 `max_tokens`，服务商端另设费用限制。
- 同会话调度同时等待记账和平台出口结束，整轮超时不允许越过仍在发送的前一条。已接管原事件的迟到回调、重复回调与响应钩子撤销回复均会复核默认模型抑制，保留第三方显式请求。另测了伪造点名、全体点名、转发内点名、同文不同投递、日志对象身份复用与任意安装名下的私聊隔离。
- 本次主要新增模块和测试的 Ruff `F,E9,I` 检查通过。全目录 `F,E9` 另报 3 个既有 F401，分别为 `forward_poke_parser.py` 的 `normalize_id` 与 `test_member_join_parsing.py`、`test_onebot_message_reconciliation.py` 的 `astrbot_stub` 导入。后两处用于初始化测试环境，均未在本轮改动。
- 上述验证只操作临时安装、替身模型和模拟发送端。未验证真实协议、真实收费服务、用户设备收件、多系统部署、官方桌面发行版或对外分发。真实联调须另行讨论范围并取得明确授权。

### 2026-12-27 群聊基础文字候选

- 在插件根执行 `python -X utf8 -B -m unittest discover -s tests -t ..`。原 532 项为旧基线。新增覆盖配置映射、两侧隔离、评分前复验、历史裁剪、动作去重、原生循环、快照、摘要、平台记录及强制排队。最新复验结果另见[首测计划](docs/RELEASE_2_0_TEST.md#first-test)。
- 从工作区根使用本地 4.30.4 配套 Python 环境，令 `PYTHONPATH` 指向本地框架源码及工作区根，`ASTRBOT_ROOT` 指向隔离目录，执行 `python -B -m astrbot_plugin_group_chat_plus.tests.astrbot_compat_smoke`。Windows 本机的临时环境在 `data/chatplus-qa-4304`，不作为生产依赖。
- 5 条入站仅第 3 条到下游，模型 4 次、默认 Agent 0、响应钩子 1、模拟发送 1、对话配对 1。重投无新增。再发 6/7/8 时第 6 条发送挂起，后两条先入库，放行后依序送出并读取前轮公开答复。实测平台权限包装、原生工具、插件身份、管理员拒绝、停用和参数验证。
- 未验证真实协议、真实模型与费用、其他系统、官方桌面版或外部分发。下面各日期章节是当时快照。

### 2026-12-24 追加 2.0 首测发布计划

只更新文档和导航。下方 532 项是上一次代码修复的本地回归基线，不代表真实模型、宿主接管、协议交付或安装包已通过。正式发布前按[发版清单](docs/RELEASE_2_0_TEST.md#release-check)逐项留证。

### 2026-12-24 重投清理与回执错配修复

- Windows Python 3.14.2，插件根运行 `python -B -m unittest discover -s tests -t ..` 通过 532/532 项。210 个 Python 文件无写入编译通过。54 个配置叶子默认值一致。未增加依赖、表单字段或数据库版本。
- [投递与清理](tests/test_history_delivery.py)及[事务证据](tests/test_history_evidence.py)复现并覆盖 1/1 缺块头、悬空索引、后续不同 ID 清理、1040 条跨段清理、同账号错行、无 ID、索引与目标行同时错改。实际清理仍只读消息的整数键，禁止读取正文。
- [群聊接收](tests/test_reception.py)与[私聊显式接口](tests/test_private_history.py)覆盖首次绑定前后错换、已确认旧格式与未确认旧回执、提交后策略异常、未知结果被补挂地址、观测时机、详细开关和异常日志代理。故障时不重放，合法重投沿用原地址。
- 临时群私库各 260 次混合操作和同库 5 线程共 90 次并发写入通过。只读核对 AstrBot 4.30.4 指南与源码，未启动真实平台、桌面端或模型，未操作真实历史。

### 2026-12-23 接收与提交依据

- Windows Python 3.14.2，插件根运行 `python -B -m unittest discover -s tests -t ..` 通过 513/513 项。209 个 Python 文件无写入编译通过。54 个配置叶子对照表单、模型、空配置和显式默认配置一致。未添加开关或第三方依赖。
- [接收依据测试](tests/test_reception.py)与[原交接测试](tests/test_group_history_handoff.py)覆盖写前取证、跨群交错、重载、解析换账号再切回、同账号回执调换、提交后取消、错误来源、虚假删除量、兼容旧回执、日志代理故障及关闭/开启/再次关闭详细日志。日志中不打印正文、校验值、会话或账号。
- [仓储证据测试](tests/test_history_evidence.py)覆盖 A4 重投、改容量后 B1 清理、库尾与原位置分离、同库混合账号、旧库只读、位置矛盾、提交失败回滚、并发读取及不查正文。另用合成数据在群私两个临时库各执行 260 次混合操作，核对容量、阈值、投递去重和原始位置，再以 5 个线程在同库执行 90 次新增并核对每次提交后的区间。
- 对照只读 AstrBot 4.30.4 源码与随附指南。未启动完整 AstrBot、真实 OneBot、面板或模型，未验证桌面版和其他系统。下列日期均为历史快照。

### 2026-12-21 逐批清理与配置异常保护

- Windows Python 3.14.2，插件根执行 `python -B -m unittest discover -s tests -t ..` 通过 486/486 项。202 个 Python 文件无写入编译通过。54 个字段与模型、空配置和显式默认配置一致。逐项代入 17 种值共 918 组，检查运行值类型、整数范围、历史策略约束与原配置不变。
- [历史投递](tests/test_history_delivery.py)、[群聊重载](tests/test_group_chat_cache_wiring.py)、[私聊存储](tests/test_private_history.py)及[两档日志](tests/test_logging_modes.py)验证下调阈值、恢复正数、投递去重、回滚、部分块编号和仅提交后详细 INFO 记录删除量。内存 SQLite 另做群私合计 10000 次随机策略与容量切换核对。未使用真实聊天数据。
- [准入](tests/test_config_access.py)、[普通字段](tests/test_config_fields.py)、[面板范围](tests/test_config_schema_limits.py)及[保留策略](tests/test_history_config.py)覆盖异常输入、禁用与修复、旧值隔离和日志脱敏。离线复验 4.30.4 数字输入框校验表达式的 104 个边界组合。未启动真实面板、AstrBot、协议端或模型，未测其他系统和桌面版。
- 本次只修复现有配置与清理行为。当时的下一项[仓储证据](docs/HISTORY_BLOCKS.md#storage-evidence)已于 2026-12-23 完成。没有自动接入跨事件缓存、AI 回看或发信。

### 2026-12-20 公共历史块校验与双侧配置

- Windows Python 3.14.2，插件根目录执行 `python -B -m unittest discover -s tests -t ..`，468/468 项通过。197 个 Python 文件无写入编译，54 个配置叶子对照表单、模型、空配置和显式默认配置一致。隔离调用本地 4.30.4 的配置方法，核对默认值及缺键、null 等升级行为。
- [单条消息](tests/test_memory_message.py)、[原块与目录](tests/test_memory_blocks.py) 和[默认回看配置](tests/test_default_history_blocks_config.py) 合计新增 24 项。覆盖已收 6 条的 64 种实际位置组合、整块丢失、空壳、跨块错位、调换正文、前缀裁剪、同 UMO 换账号、缺证据、错误回执、时间越界及两档配置告警。用群私临时 SQLite 验证改容量、重投、淘汰后原地址有效，校验本身不读库。纯校验只返回结果，运行期回退日志留待接线验收。
- 尚未验证真实 AstrBot 加载、面板、协议端、其他操作系统、桌面版及模型请求。缓存、回看、恢复与发送尚未接入。历史数字仅对应各节日期。

### 2026-12-19 单条消息交接与两档日志

- Windows、Python 3.14.2，插件根目录运行 `python -B -m unittest discover -s tests -t ..`，444/444 项通过。新增 `tests/test_group_history_handoff.py` 13 项、`tests/test_logging_modes.py` 8 项。185 个 Python 文件无写入编译通过。表单、模型、空配置及显式默认配置的 52 个叶子值一致。
- 使用临时 SQLite 验证同事件双回调单次解析与写入、免正文回读、同文复读与重复投递、末位重复、账号切换、伪造 extra、策略撤销、丢失确认与取消。日志测试使用内存 handler 实际格式化，覆盖开关关闭、开启再关闭、匿名关联、并发、告警汇总与恢复、异常链及损坏的日志代理。
- 核对本地 AstrBot 4.30.4 开发指南、公开日志代理、事件 getter 和 extras。未启动完整 AstrBot、真实协议端或面板，未验证其他系统或桌面版。当前不执行模型、发送、跨消息缓存或数据库迁移。

### 2026-12-18 媒体规划补充核验

本次更新 9 份 Markdown 与 2 张 SVG，未接入实际文件存储、模型或沙盒。独立复验下列三项现有测试，均通过，已包含在同日 423 项中。

- `test_common_message_parsing.py` 的 `test_public_body_parser_preserves_media_and_at_slot_order`。
- `test_forward_core.py` 的 `test_repeated_at_poke_media_and_reply_keep_each_original_slot`。
- `test_forward_pipeline.py` 的 `test_group_and_public_entries_keep_mixed_media_forward_order`。

另在内存中把合成的图片、文件、语音和视频做 24 种排列，逐项夹入文字并在结尾再放一次同图，调用 `parse_current_message`。每组的正文标记顺序与输入一致，两处图片均保留，原输入未改变。纯图片另验可产生占位。使用短合成字符串验证 `safe_ref_text` 仅对 `base64://` 形式输出长度，不能假定裸编码和 data URI 全部脱敏。此项不增加正式测试数，也没有执行远端下载、真实解码、图片理解、工作区操作或媒体发送。后续仍须完成 [M08 验收](docs/MEDIA_RESOURCES.md#最小验收清单)。

### 2026-12-18 文档同步时复验

在 Windows、Python 3.14.2、插件根目录使用当时的工作文件复验。

- `python -B -m unittest discover -s tests -t ..` 通过 423/423 项。
- 以 `tokenize.open` 读取 180 个 Python 文件并用 `compile` 编译通过，未写入字节码。
- `_conf_schema.json` 解析通过。逐项对照 52 个叶子默认值，`load_plugin_config({})` 和显式传入默认值均一致。

本次没有启动完整宿主、真实协议端、模型服务或外部插件组合，未测试真实发送、学习或桌面包。
Linux 和 macOS 仍待实测。下一节的隔离源码与并发专项保留原验证日期，不能并入本次复验。

### 2026-12-16 历史与入口专项

以下为旧版验证。当时大幅下调阈值会一次追删，此行为已于 2026-12-21 改为每次只清配置的一批。

- `python -B -m unittest discover -s tests -t ..` 通过 423/423 项，180 个 Python 文件无写入编译通过。
- `_conf_schema.json` 有效。用 AstrBot 4.30.4 源码的默认配置生成逻辑对照 52 个字段与插件读取结果。
  另用该版本的 `MessageSession` 和事件 UMO 属性核对群聊、私聊与含额外冒号的会话样本。
- 公共层没有反向导入群聊或私聊包，生产类和函数的文档字符串检查通过。
- 双安装包名隔离加载验证只有三个群聊回调，私聊包未导入。即使绕过过滤器误投私聊也不解析或写盘。
- 隔离执行 AstrBot 4.30.4 的 `EventMessageTypeFilter`，逐一检查指令预扫描、历史收集、
  回复入口的实际注册类型。三个回调均只匹配群聊。此检查独立于单元测试计数。
  真实 AstrBot、协议端、Linux 环境和完整多账号运行尚未实测。

2026-12-15 的历史验证通过 339/339 项。当时在原 329 项基础上新增 `test_onebot_adapter_slot_compatibility.py` 的 10 项回归。
`test_public_component_api.py` 另在现有独立进程用例中核对通用对象的空文本和缺失字段。
两组 OneBot 测试共 21 项，均可从插件目录用下列命令单独复验。

```powershell
python -B -m unittest discover -s tests -t .. -p 'test_onebot*.py'
```

历史相关回归按职责拆开。

- `test_history_config.py`、`test_history_config_validation.py`、`test_message_group_config.py`、
  `test_private_chat_config.py` 检查表单、不可变模型、统一读取、范围纠正、警告与独立候选校验。
- `test_group_history_origin.py`、`test_history_delivery.py` 检查群号绑定、隔离模式、并发去重、
  零清理跨过纠正后的上限，以及重新开启清理时的精确淘汰。
- `test_history_integrity.py`、`test_history_busy.py`、`test_history_lifecycle.py` 覆盖旧库升级、
  计数异常、读写锁竞争、任务取消、回调重入、配置变更、重载等待与私聊显式写入顺序。
- `test_history_session.py`、`test_cache_ledger_path.py` 检查 UMO 类型、会话段、数据目录和文件名。
- `test_cache_message_ids.py`、`test_cache_message_collector.py` 检查唯一块 ID 和块内位置计算。
- `test_cache_message_ledger.py`、`test_cache_message_repository.py` 检查会话归属、重启、并发写入、
  事务回滚、部分块清理、游标翻页和精确检索。通过 SQLite 授权器禁止查询正文时仍能完成满额清理，
  大幅调低上限时按 1024 条一段执行，回归用例一次清理 2049 条。
- `test_message_cache_capture.py`、`test_group_chat_cache_wiring.py`、`test_private_history.py`
  检查群聊指令和已发送事件、黑名单、空内容、配置刷新、同会话排序、失败隔离及私聊显式接口。
- `test_plugin_imports.py` 检查不同安装目录和注册范围。回复仍停在 `run_group_chat_reply` 骨架。
  较早版本的 379 项包含 12 项已撤回的私聊自动流程测试。改为 3 项私聊存储接口测试，并新增 1 项群聊拒收私聊回归。

2026-12-15 另用 4.30.4 真实源码片段和模拟依赖执行离线对照，具体范围见文末同日记录。
历史测试数字与新增项按当日统计，不能相加当作当前总数。完整框架和真实协议端未运行。

2026-10-13 新增 24 项回归：`test_sender_role_compatibility.py` 6 项，`test_identity_slot_budget.py`
13 项，`test_forward_pipeline.py` 新增 5 项。覆盖框架权限不作群角色、群资料失败/额度耗尽、
身份槽位共用预算、登录资料成功/失败缓存与多账号路由、事件昵称跨账号冲突，以及 Forward
丢槽/ID 冲突/无 ID 与跨槽锚点边界。完整说明见文末 2026-10-13 记录。

2026-09-09 新增的回复派发回归（`tests/test_group_chat_reply_input.py`，10 项）覆盖：
- ready 结果扁平打包字段、`ai_visible_text` 与 `parsed_text` 原值一致、原生消息标识作用域；
- 守卫停止、解析失败、空白文本、无解析产物四种未 ready 结果一律拒绝打包；
- 会话 getter 属性抛错时逐字段降级为空字符串，解析文本保留；
- `GroupChatReplyInput` frozen+slots 不可变；
- 骨架入口正常等待完成、坏日志后端不抛异常；
- reply_pipeline 成功路径把扁平输入派发给 `run_group_chat_reply` 并写
  `_chat_plus_reply_dispatched`；黑名单与解析异常路径不派发；回复路径内部异常保留
  已完成解析结果并写 `_chat_plus_reply_stage_failed`。

### 本地复验与覆盖范围

从实际插件根目录执行。以下为本机示例，其他环境使用对应 Python 命令。

```powershell
python -B -m unittest discover -s tests -t ..
```

无字节码写入的 BOM 感知编译与 JSON 检查可执行：

```powershell
python -B -c 'import json, pathlib, tokenize
paths = sorted(pathlib.Path.cwd().rglob("*.py"))
for path in paths:
    with tokenize.open(path) as stream:
        compile(stream.read(), str(path), "exec")
json.loads(pathlib.Path("_conf_schema.json").read_text(encoding="utf-8-sig"))
print("已编译 Python 文件数:", len(paths))
print("配置 JSON 有效")'
```

标准安装使用 `data.plugins.<安装名>.main`，生产代码内部导入均为包相对导入。测试也必须在
插件根目录使用 `-t ..`，不能再以顶层 `common` 作为测试导入路径。此前 2040 个函数调用、
符号和导入环的静态审计属于历史记录，本轮未重跑，不计入上面的最新验证结果。

含义：

- 插件目录下 180 个 Python 文件使用 `tokenize.open(...)` 读取后都能编译，兼容 BOM 文件。
- 配置 schema 是有效 JSON。
- 新增标准安装回归在 `python -I -B` 独立进程中加载两个任意安装名，实例化插件并实际解析消息，
  验证不依赖插件根 `sys.path`，不暴露顶层 `common/group_chat/private_chat`，两份安装不串模块。
- 新增公开组件回归隔离模拟缺失/非类型组件导出和无 AstrBot 环境，其他组件及对象/字典仍可解析。
- 新增原生消息 ID 跨群隔离、空包装链 getter 回退、OneBot At/File 恢复及同名附件歧义回归。
- 新增时间回归覆盖 raw.time、顶层 Reply get_msg 校正、重复引用缓存、失败/预算耗尽、关闭时间
  展示零额外查询，以及显式 timestamp/data/message_obj/fallback 和其他平台优先级。
- 新增公开 API 文档与多层备用回归：公开 action 优先、标准参数和兼容变体、负数 ID、Forward
  到 get_msg 备用、精确群资料查询、跨群元数据隔离、超时与额度；共享读取器在命令/空守卫/正文
  的连续故障降级；单槽 handler/恢复/类型占位连续失败后仍保留后文；整链/单槽渲染器同时失败
  后使用独立最小读取保留可读文字，坏槽位为未知段。
- `MessageParsingConfig` 的 12 个既有外层开关继续同步；新增 `forward_message` 子对象的 21 个字段在
  `ForwardMessageParsingConfig`、读取器、schema 与公共默认值之间同步，名称、顺序、类型和默认值一致。
- 成员加入专项 16 项覆盖：平台/raw 三元组、raw-event ID 冲突、自身加入、伪造 dataclass、跨事件
  stale fact、薄适配异常 fallback 的 event 绑定、approve/invite、成员/操作人/环境富化、缺失 ID、
  API 失败、数字名片继续回退 nickname、坏动态字段逐字段降级、错路由 ID、JSON/空 data、显式
  `status/retcode` 失败响应、隐藏字段查询裁剪、充足预算并发、低预算串行优先级、元数据注入清洗、
  正文冒号保留、公共/群聊输出一致、总开关零扫描、空消息单次绕过、send_oper 与黑名单仍有效。
- 普通 Reply 已覆盖“消息 ID 不冒充发送者 ID”“引用发送者名称按群成员信息回退”和“内联正文保留、get_msg 只补元数据”的回归测试。
- 引用内部 @ 已覆盖多个 @ 原位替换、重复目标缓存、@AI、@全体、身份开关、缺失名称补齐、API 失败回退和 API 总量限制。
- 当前主消息 @ 已覆盖多个不同目标、重复目标缓存、@AI、@全体、身份开关、缺失字段回退和原消息链不变。
- 当前主消息 Poke 已覆盖真实/伪装、raw 与组件目标冲突、目标 `0` 失败关闭、`id=0` 后继续读取
  有效 `qq`、多个有效目标别名冲突、raw `user_id/operator_id` 冲突、raw 三字段不完整、
  raw/event 的账号/发送者/环境冲突、双方名称/ID/当前群身份、AI 名称等于 ID 时继续查询、
  `(你)` 最后追加、身份开关、同人缓存复用和有 `self_id` 时的多账号缓存隔离。
- 已覆盖普通 Poke/CQ 段、相邻顶层文本槽位拆分保留标记、全角、CGJ、变体选择符和其他
  Default-Ignorable 视觉等价伪装、普通自然语言不误判、非文本边界不跨槽拼接、Reply 内不越界、
  组件伪造目标名称/身份不被信任、发送者/环境元数据结构注入清洗。
- 已覆盖一份 raw 事实只消费一个匹配槽位、前一不匹配槽位不抢占后续真实槽位、平台 API 失败、
  不可读动态 At/Reply/Poke 组件和 raw 属性的稳定回退、未验证 Poke 独立富化小上限、组件计数
  与纯文字命中分离，以及公共完整入口与群聊管线的 Reply/At/Poke 顺序和低 API 额度输出一致性。
- 当前发送者群身份与同群同用户 At 会共享群成员缓存，避免同一条消息重复查询。
- 已验证当前主消息 At 不进入 Reply/Forward 内部，@指向/@全体说明只看当前顶层组件。
- 已验证 At/Poke/成员加入系统提示只追加到独立前缀的末尾冒号之前；用户正文中的多个冒号
  不参与匹配或改写。
- Reply 嵌套深度保护有专项回归测试。
- 已验证公共 `parse_current_message_text(...)` 在不经过群聊管线时，也能直接得到当前 At 新格式、
  强制引用基础信息、引用内部 At 身份、@/Poke 系统说明、共享成员缓存和 AI 名称回退；事件动态
  代理在读取 getter 属性时抛错也只降级对应字段，不会中断公共完整入口。
- 已验证 `parse_current_message(...)`、兼容字符串入口与群聊薄适配使用同一阶段顺序；在 API 额度
  只剩一次时，正文 At 身份优先于当前发送者身份查询，三种入口输出和调用顺序一致。
- 已验证 `ParsedMessageResult/MessagePipelineResult` 的成功、黑名单、解析总异常、空白文本、extra
  写入失败和日志代理失败语义；结果从 `run_reply_pipeline` 经 `launch_reply_pipeline` 到
  `GroupChatReceiver.handle_message` 保持同一对象。
- 已验证 `message_obj/message_id/timestamp/getter` 在属性读取阶段抛错时，高低优先级指令路径仍使用
  同一兜底键；普通非空消息也不会因事件 ID 的局部字段不可读而丢失管线交接。
- 已验证消息链容器的 `__bool__` 抛错时入口失败关闭，不会把未知事件误放入回复管线。
- 已验证公共正文解析器中图片、At、文件等多个组件仍严格按原槽位顺序输出，且不修改原始消息链。
- 已验证普通、Reply、Forward 共享逐槽 fallback：异常 dict 子类可恢复底层 `type/data`；具体
  handler 异常只产生当前槽位的语义占位且不会重复调用 handler，后续槽位继续。
- 已验证名称字段等于 ID 且平台查询失败时回退为 `未知用户`。
- 已验证 @全体的 ID/名称别名在当前、引用和通用作用域中保持一致。
- 已验证 get_msg/get_forward_msg 的参数重试按真实平台调用次数消耗 30 次硬上限。
- Forward 专项覆盖：21 字段顺序/默认值/不可变性、新结构与三层旧字段优先级、四项硬夹紧、
  多顶层 Forward 的 raw/source/current 资源 ID 配对与受限同序号选优、公共/群聊一致、外层媒体混排、原链/raw 不变、
  多节点和重复 At/Poke/Reply/媒体原位顺序、Forward -> Reply -> Forward 粘性配置与独立深度、
  内联对象自引用、Forward ID 自循环、Reply A↔B 循环、兄弟同 ID 缓存复用、多账号 `self_id`
  路由、显式失败响应拒绝、Forward/Reply 共享 30 次预算、坏节点/单槽/动态字段局部降级、正文与
  URL/Reply 多冒号边界、全部开关关闭无孤立节点头、禁用/禁止补取零 API、三项运行时硬限、
  候选评分的 8x8 有界采样，以及异常 dict `__contains__` 不被执行。
- 此前静态审计还检查了可解析函数调用的参数绑定、已知 async 调用的 await、未定义全局符号、顶层
  导入环和生产类/函数/方法 docstring。它能发现明显接线错误，但不能替代动态分支测试和实机事件。
- Forward 新增模块与结构化出口文件职责清晰；不过若把“一文件一职责”理解为严格的文件大小
  限制，`reply_parser.py`、`identity_parser.py`、`current_message_orchestrator.py` 和
  `component_slot_parser.py` 仍是较大的历史结构债。当前未发现由此造成的运行错误，但不能把整个
  仓库描述成已经字面完成所有文件拆分。

注意：

- 这不是端到端 AstrBot 实机测试。
- 真实 OneBot Forward/Poke 与 `group_increase` notice、多机器人账号连接路由、不同适配器 raw/组件包装，
  以及读取属性可能抛错的特殊适配器代理，
  仍需要实机验证；本地替身和异常代理回归不能替代真实平台观察。
- 当时尚未接入回复生成，未验证模型、服务商和发送模块。后续群聊串行回复的验证范围见[首测记录](docs/RELEASE_2_0_TEST.md#first-test)。

## AI 接手时的阅读顺序

先读 [接手摘要](#handoff)、[开发入口](AGENTS.md)、[2.0 首测计划](docs/RELEASE_2_0_TEST.md)和[当前验证状态](#当前验证状态)。
讨论历史和回执时，按 `main.py`、`group_chat/entry.py`、`event_handoff.py`、
`history_origin.py`、`cache_capture.py` 的顺序定位群聊接线。再查 `common/models/cache_message.py`、
`common/utils/cache_message_capture.py`、`history_session.py`、`history_writes.py`、
`common/storage/cache_message_repository.py` 和事务模块。对照本文件的入口调用链与历史专项测试。
讨论回复时先读[运行手册](docs/BASIC_REPLY.md)，再读 `event_gate.py`、`session_loop.py`、`history_view.py`、`analysis_service.py`、`reply_service.py`、`common/agents`、`common/platform` 和 `tests/test_reply_*.py`。下列为原有解析与交接专题。

1. `main.py`
2. `group_chat/entry.py`
3. `group_chat/pipeline_entry.py`
4. `common/models/message.py`
5. `group_chat/pipeline/reply_pipeline.py`
6. `group_chat/reply_input.py`
7. `group_chat/reply_service.py`
8. `group_chat/pipeline/message_guard.py`
9. `group_chat/pipeline/message_parsing_pipeline.py`
10. `common/models/current_message.py`
11. `common/parsers/current_message_orchestrator.py`
12. `common/parsers/message_parser.py`
13. `common/parsers/event_message_reader.py`
14. `common/parsers/working_chain.py`
15. `common/parsers/current_reply_chain_expander.py`
16. `common/parsers/current_at_chain_expander.py`
17. `common/parsers/current_poke_chain_expander.py`
18. `common/parsers/current_forward_chain_expander.py`
19. `common/parsers/chain_in_place_parser.py`
20. `common/parsers/component_fallback.py`
21. `common/parsers/component_slot_parser.py`
22. `common/parsers/component_normalizer.py`
23. `common/parsers/safe_component_type.py`
24. `common/parsers/parser_runtime.py`
25. `common/parsers/message_prefix_parser.py`
26. `common/parsers/sender_parser.py`
27. `common/parsers/timestamp_parser.py`
28. `common/parsers/identity_parser.py`
29. `common/parsers/current_at_parser.py`
30. `common/parsers/at_target_resolver.py`
31. `common/parsers/current_poke_parser.py`
32. `common/parsers/reply_parser.py`
33. `common/parsers/reply_at_parser.py`
34. `common/parsers/member_join_parser.py`
35. `common/parsers/platform_api.py`
36. `common/parsers/placeholders.py`
37. `common/parsers/value_reader.py`
38. `common/utils/logging.py`
39. `common/utils/ids.py`
40. `common/utils/command_filter.py`
41. `common/models/config.py`
42. `common/utils/config_reader.py`
43. `_conf_schema.json`
44. `tests/test_current_message_orchestration.py`
45. `tests/test_message_pipeline_result.py`
46. `tests/test_group_chat_reply_input.py`
47. `tests/test_message_chain_redundancy.py`
48. `tests/test_member_join_parsing.py`
49. `tests/test_current_poke_parsing.py`

`group_chat/pipeline/expand_reply_messages.py`、`expand_at_messages.py`、`expand_poke_messages.py`、
`parse_member_join_notice.py`、`expand_forward_messages.py`、`expand_remaining_messages.py` 和
`prepend_message_metadata.py` 现在是旧分阶段调用方/专项测试的兼容表面，不是实时主链的第二套
编排器；需要理解历史迁移或维护兼容测试时再读。

理解 2026-08-18 Forward 接入时，再按以下专题顺序读，不能只看薄门面：

1. `common/models/config.py` 的 `ForwardMessageParsingConfig`
2. `common/utils/config_reader.py` 的 `_forward_message_section(...)`
3. `_conf_schema.json` 的 `group_chat.message_parsing.forward_message`
4. `common/parsers/parser_runtime.py`
5. `common/parsers/event_message_reader.py`
6. `group_chat/pipeline/message_parsing_pipeline.py`
7. `common/parsers/current_message_orchestrator.py` 的 Forward 阶段
8. `common/parsers/current_forward_chain_expander.py`
9. `common/parsers/forward_parser.py`
10. `common/parsers/forward_context.py`
11. `common/parsers/forward_source_reader.py`
12. `common/parsers/forward_fetcher.py`
13. `common/parsers/forward_models.py`
14. `common/parsers/forward_node_normalizer.py`
15. `common/parsers/forward_node_identity.py`
16. `common/parsers/forward_node_parser.py`
17. `common/parsers/forward_chain_parser.py`
18. `common/parsers/forward_at_parser.py`
19. `common/parsers/forward_poke_parser.py`
20. `common/parsers/forward_notice_parser.py`
21. `common/parsers/forward_formatter.py`
22. `common/parsers/reply_parser.py` 与 `common/parsers/component_slot_parser.py` 的 `inside_forward` 分支
23. `common/parsers/chain_in_place_parser.py` 与 `component_fallback.py`
24. `common/parsers/message_parser.py`
25. `tests/test_forward_config.py`
26. `tests/test_forward_core.py`
27. `tests/test_forward_pipeline.py`

`forward_parser_legacy.py` 不在此阅读顺序中，因为它只是未导入迁移备份，不是当前实现来源。

读完这些，就能理解当前项目真正能做什么。

## 当前项目最容易被误解的点

### 误解 1：解析 ready 就已经发言

`ready_for_reply` 只表示内部输入可用。接管开关、入站证据、排队、评分、AI2 发言意向与最终出口还有独立条件。

### 误解 2：平台已经生成结果就代表群成员收到了

`message_sender.py` 只提交一次标准文字结果。平台装饰和发送后可核实本次公开文字，最终用户端送达仍需真实协议与接收端验证。

### 误解 3：私聊有配置就会自动收集

私聊有独立分块、保留和默认回看配置。写入需要调用方显式传入已组装文本。没有事件监听、自动拼装或回复。

### 误解 4：媒体解析能理解图片/语音

不对。当前只提取媒体元信息。

### 误解 5：转发解析接入群聊后就等于已经在真实平台完整验证

公共结构化入口、兼容字符串入口与群聊实时薄适配已委托同一实现。本地测试覆盖兼容路径、
缓存、循环、深度和失败降级。它们仍是本地替身与异常代理测试，
真实 AstrBot/OneBot、多账号连接、
NapCat/Lagrange 版本和适配器 raw/组件差异仍需要实机验证。

### 误解 6：大量短文件是无意义空文件

短文件可能已经承担关键校验或调用，例如人格、工具和原事件复核。先查调用链与测试。

### 误解 7：已经解析成员加入，所以会自动欢迎

只有可信加入事实才进入 notice 和历史。通知本身不具备发言资格，不启动欢迎流程。

### 误解 8：`[机器人ID]` 是成员、操作人或环境资料

它只表示接收该 OneBot 通知的账号 `self_id`。`[环境ID]` 单独标记聊天环境。实际系统提示已包含二者的用途。

## 历史记录阅读说明

下文保留技术演进、修复依据和当日测试证据。旧阶段编号、候选配对、分组方式、版本目录、
未接入声明和具体数字有时已被后续工作替代。接手开发以 [最新摘要](#handoff)、[当前验证状态](#当前验证状态)
和工作目录的实际文件为准。以下 Git 记录只描述当时的操作，不适用于当前工作目录。不要把历史待办直接作为下一项开发任务。

## 2026-07-11 Reply/At 复核、纠错与公共化记录

这一节是对原记忆的增量延续，不取代前面的项目全景。原有关于 Reply、当前主消息 At、
冒号边界、缓存键、时间戳和媒体原位解析的主体结论仍然成立；本轮对其中几个容易被忽略的
小问题进行了校正，并把当时仍留在群聊目录中的 Reply/At 可复用核心下沉到了公共解析层。
Poke 的专用解析器、公共链级展开器和群聊适配是在 2026-07-20 接入，见后面的独立记录；不要
把 7 月 20 日新增文件倒写成 7 月 11 日已经存在。

### 已确认仍然成立的结论

- 当前消息发送者元数据来自当前消息；普通 Reply 前缀中的发送者 ID、名称、时间和可选身份
  来自被引用消息，不会拿当前消息发送者或 Reply 消息 ID 冒充。
- 当前消息时间、引用消息时间、转发节点时间各自读取自己的时间戳，格式仍是
  `YYYY-MM-DD 周X HH:MM:SS`，不会使用解析时的系统当前时间冒充发送时间。
- 当前主消息 At、引用内部 At、Forward 内部 At 按作用域隔离：
  - 当前主消息：`[At:ID|名称|可选身份]`。
  - 引用内部：`@名称(ID:ID)[可选身份]`。
  - Forward 内部：通用 @ 展示，不套当前主消息角色配置。
- 多个不同 At 会逐槽解析成各自目标；同一目标重复出现只共享查询结果，不共享或覆盖目标变量。
- 成员缓存有 `self_id` 时使用 `(self_id, environment_id/group_id, user_id)`，无账号 ID 时兼容旧二元键；
  同账号同环境同用户可复用。只有 `self_id` 可用时才能严格隔离不同机器人账号；不同人或不同
  环境仍按键隔离。
- At、媒体、Reply、Forward 等公共组件解析仍只替换自己的工作链槽位，不重排用户消息顺序，
  也不修改平台原始消息链。
- @指向/@全体说明仍只扫描当前主消息顶层 At，放在独立系统前缀的最终冒号之前；用户正文里的
  任意冒号不参与搜索或改写。
- @全体输出固定为 `[At:all|全体成员]` 或引用内部的 `@全体成员`，不查询、不附加个人身份。
- AI 自己被 At 时优先使用组件名称，其次成员信息，再次当前账号名称；最终名称旁标 `(你)`。

### 本轮发现并修复的小问题

1. **链级公共能力位置不够彻底**
   - 之前单段 At/Reply 解析在 `common/parsers`，但“遍历当前顶层工作链并逐槽替换”的核心循环
     仍写在 `group_chat/pipeline/expand_*`。
   - 这会迫使未来私聊依赖群聊包或复制循环。
   - 7 月 11 日新增 `current_at_chain_expander.py`、`current_reply_chain_expander.py` 和
     `event_message_reader.py`；对应群聊 Reply/At 文件只做 event/config/logger 适配。
   - `current_poke_chain_expander.py` 及其群聊薄适配属于 7 月 20 日 Poke 接入，不属于本节时间点。

2. **三套 @全体和目标读取存在重复实现风险**
   - 之前当前 At、引用 At、通用 At 分别维护 `all/everyone/全体成员` 判断和名称查询逻辑，
     虽然主要测试通过，但长期容易分叉。
   - 现已统一到 `at_target_resolver.py`。当前、引用、通用三种最终格式仍保持独立，
     共享的只是“目标是谁”这一事实解析，不会混用输出语义。

3. **名称字段等于 ID 时的回退不够诚实**
   - 以前当前 At 若拿到 `name="111"`、`id="111"` 且成员查询失败，可能保留成
     `[At:111|111]`，容易让模型误以为 `111` 是已解析昵称。
   - 现在先把“名称等于 ID”视为名称缺失，查询失败后输出 `未知用户`；AI 自己则继续用
     当前账号名称回退。

4. **公共完整入口与群聊新功能语义不完全同步**
   - 以前 `message_parser.parse_current_message_text(...)` 的 current 作用域仍走通用 At 文本，
     顶层 Reply 默认也不强制基础元数据，因此其他入口直接导入时得不到群聊管线中新修复的效果。
   - 现在 `ParserRuntime` 带有 current At/Reply 配置，`component_slot_parser` 按 scope 精确分派；
     `parse_current_message_text(...)` 已支持当前 At 新格式、可选 At 身份、强制 Reply 基础信息、
     引用扩展和 @ 系统说明。

5. **公共入口默认缓存上下文不共享**
   - 以前调用公共 `parse_message_text(...)` 时如果不显式传 `parse_context`，嵌套组件可能各自创建
     临时字典，重复目标无法保证共享缓存。
   - 现在 `build_parser_runtime(...)` 会创建一次解析共享字典，并自动从 event/bot 解析
     `call_action`，直接导入公共入口也能得到和群聊管线一致的缓存/回退行为。

6. **API 硬上限曾按“逻辑拉取”而非真实尝试计数**
   - `get_msg/get_forward_msg` 为兼容不同适配器会尝试 `message_id/id` 和字符串/整数形态；以前多次
     真实 `call_action` 可能只增加一次计数。
   - 现在每次真实平台调用前都执行 `reserve_api_call(...)`，达到 30 次立即停止；引用、转发、
     成员查询继续共享同一总额度。

7. **公共完整消息入口的冒号说明曾有注释错误**
   - 代码实际行为一直是“没有元数据就不加孤立冒号”，但旧 docstring 曾写成“冒号一定存在”。
   - 现已校正为：有元数据或 @ 系统说明时才产生系统分隔冒号；两者都没有时直接返回正文。

8. **公共提示环境占位不够中性**
   - `未知群名/未知群ID` 已改成 `未知环境名称/未知环境ID`。
   - 公共用户可见提示使用聊天环境/环境 ID 的中性语义；源码注释仍可以准确描述 QQ 群 API。
   - QQ 平台的群角色值仍会在显式开启相关身份开关并查询成功时显示，这是可选数据能力，
     不是公共解析器把所有消息写死为群聊。

### 截至 2026-07-20 的当前公共复用方式

以下两种方式记录当时的公共能力，私聊未来的拼装方式仍需独立确定。

1. 需要完整正文组件解析时，直接调用：

```python
await common.parsers.message_parser.parse_current_message_text(...)
```

2. 需要像当前群聊一样分阶段保留未处理组件时，组合：

```text
extract_event_message_content
  -> build_working_chain
  -> expand_current_reply_chain
  -> expand_current_at_chain
  -> expand_current_poke_chain
  -> append_current_message_notices
  -> 后续该入口自己的组件步骤/渲染
```

这两种方式都不需要导入 `group_chat.pipeline`，也不需要重新实现多 At、Poke 真伪判定、重复缓存、
引用内部 At、@全体、AI 自身名称、系统说明或失败回退逻辑。

### 仍然没有改变的运行时边界

- 截至 2026-07-20，当时群聊真实运行管线已接入元数据、普通 Reply、当前顶层 At、当前顶层
  Poke/防伪和系统说明；成员加入是 8 月新增，当前状态应继续读后面的独立记录。
- 上一条“图片、文件、Forward 尚未接入群聊真实管线”只描述 2026-07-20 当时快照，已被
  2026-08-18 的 2.6 Forward + 2.7 剩余组件接入取代；当前状态以本文前部调用链和后面的
  2026-08-18 记录为准。
- 媒体公共解析仍只做元信息文本化，不做图片理解、OCR、ASR、视频理解或文件内容下载。
- 私聊当前只提供显式存储接口和独立配置。后续按私聊需求另行设计消息组装与挂载。

## 2026-07-20 当前主消息 Poke、防伪与多账号成员缓存接入记录

本轮把当前主消息顶层 Poke 正式接在 Reply、At 后面，完成了“被动解析 + 严格真实性校验 +
普通消息防伪 + 公共复用 + 独立身份开关”的闭环。新增文件（前四个为运行文件）：

- `common/parsers/current_poke_parser.py`
- `common/parsers/current_poke_chain_expander.py`
- `group_chat/pipeline/expand_poke_messages.py`
- `common/parsers/safe_component_type.py`
- `tests/test_current_poke_parsing.py`

主要配套修改：

- `common/parsers/poke_parser.py`
  - 通用/Reply/Forward Poke 明确改成“未验证戳一戳组件”语义。
  - Poke 默认目标 `0` 不再算有效 ID；`id=0` 时继续尝试有效 `qq/target_user_id` 别名。
  - 多个有效目标别名必须一致；冲突时返回空目标并失败关闭，不能按字段顺序挑一个。
- `common/parsers/platform_api.py`
  - `fetch_group_member_info(...)` 新增可选 `self_id` 并传给平台 action。
  - 成员缓存有账号时改为 `(self_id, group_id, user_id)`；无账号时兼容旧二元键。
- `common/parsers/at_target_resolver.py`、`reply_parser.py`、`identity_parser.py`
  - 统一向成员查询传递当前机器人 `self_id`，避免多账号路由串线。
- `common/models/config.py`、`common/utils/config_reader.py`、`_conf_schema.json`
  - 三处同步新增 `include_poke_group_role`；这是 2026-07-20 当时的 9 字段口径。成员加入接入后
    当前已是 12 字段，最新数字只看 `## 当前验证状态`。
- `group_chat/pipeline/expand_reply_messages.py`
  - 支持复用同一份 `source_content`，让 Reply 构建工作链、Poke 顶层文字防伪扫描共享同一原始事实。
- `group_chat/pipeline/message_parsing_pipeline.py`
  - 链路更新为 2.1 元数据 -> 2.2 Reply -> 2.3 At -> 2.4 Poke/防伪 -> 2.5 前缀与渲染。
  - 系统前缀与正文分开渲染后再结构化拼接，避免 Poke 说明被正文 renderer 误判成块级内容。
- `common/parsers/message_parser.py`
  - 公共完整入口只构建一次工作链和共享 `parse_context`，严格按 Reply -> At -> Poke 调用三个
    公共链级展开器，再把剩余槽位交给通用正文解析；这与群聊管线的 API 额度消费者和 notice
    顺序一致，并保留各阶段独立失败回退。
  - `_call_event_text(...)` 把动态代理的 `getattr` 本身也放入异常边界，属性读取抛错时按缺失字段降级。
- `common/parsers/value_reader.py`、`sender_parser.py`、`message_prefix_parser.py`
  - 新增并复用 `safe_metadata_atom(...)`，阻止群名片、ID、身份、环境名称破坏冒号左侧结构。
- `safe_component_type.py`、`current_reply_chain_expander.py`、`current_at_chain_expander.py`、
  `current_poke_chain_expander.py`、`at_parser.py`
  - 把不可读组件的最小类型识别集中到公共 helper；只用真实 dict 存储的 `type`、对象类名和安全
    `type` 属性选择 Reply/At/Poke 固定占位，不能将该弱判断用于业务字段或真实性证明。
  - 前序连续链遇到不可读的后续组件时局部降级并保留槽位，确保后续专用回退仍能执行。
  - Reply 公共展开器新增并透传 `max_depth/depth`，公共完整入口不会因改走链级展开而绕过引用嵌套限制。
- `timestamp_parser.py`、`prepend_message_metadata.py`
  - 时间开关关闭时不读取无用 raw 属性；开启时动态属性读取也逐项失败回退。

本轮防伪与资源边界的后续加固：

- 顶层文字防伪按相邻 Plain/Text 文本流拼接检测，非文本/不可读槽位会截断文本流；因此既能识别
  被拆到相邻文本槽位间的保留标记，也不会跨 Reply/Forward 等组件错误拼接。
- 检测副本在 NFKC 后移除 Unicode Default-Ignorable 范围，不只移除 `Cf`，还覆盖 U+034F CGJ、
  变体选择符和补充特殊用途平面等视觉规避字符；用户 Plain/Text 原文不改写。
- raw `user_id/operator_id` 冲突、组件多个有效目标别名冲突都失败关闭；真实关系只使用通过校验的 raw。
- 未验证 Poke 富化最多消费两个独立槽位，伪组件与纯文字伪装共享计数；超限后继续稳定输出但不再
  发起新成员查询，避免大量伪目标造成最长约 30 次串行超时。真实 Poke 仍走公共总额度和缓存。
- `spoofed_count` 只统计未被证明的结构化 Poke 槽位，文字伪装由 `text_spoof_detected` 单独表达，
  不再出现文字命中导致 `spoofed_count > parsed_count` 的歧义。
- AI 的 `self_name` 若只是与 `self_id` 相同的占位值，会继续查询成员名称；失败才回退 `未知用户`。
- Poke 防伪与总兜底统一表述为“未通过真实性验证，结构化槽位用固定组件标记保留”；不会
  误称完整保留组件全部原始字段，也不会因失败关闭反向断言整条事件一定属于普通消息。

本轮及后续修复不再在历史记录中复制一份容易漂移的数字。编译文件数、测试总数、Poke 专项数、
配置字段数和公共边界检查，都以本文唯一的 `## 当前验证状态` 为准；每次验证后只更新该节。
这些检查仍然不是 AstrBot 实机端到端验证，真实 OneBot 平台事件、多机器人账号连接和特殊适配器
代理还应在后续实机环境继续观察。

## 2026-08-05 新成员加入解析初次接入记录

本轮按旧版欢迎消息解析思想重新设计了成员加入功能，但没有复制旧版巨型类和“直接改写
event.message chain”的做法。核心目标是把平台事实、入口守卫、资料富化和前缀拼接拆成原子模块。

新增运行文件：

- `common/parsers/member_join_parser.py`
- `group_chat/pipeline/parse_member_join_notice.py`

主要接入点：

- `group_chat/entry.py`
  - 新增默认关闭的 `enable_member_join_parsing` 控制。
  - 只在开关开启时，于普通空消息判断前同步识别 aiocqhttp / OneBot v11
    `notice/group_increase/approve|invite`；该阶段不调用 API。
  - 可信事件只绕过当前一次空消息守卫，指令、send_oper 和黑名单顺序不变。
- `group_chat/pipeline_entry.py` / `reply_pipeline.py`
  - 透传结构化 `TrustedMemberJoinEvent`；黑名单可优先使用可信新成员 ID。
- `group_chat/pipeline/message_parsing_pipeline.py`
  - 当时增加 2.0 事实准备、2.5 资料富化和当时编号为 2.6 的最终前缀拼接；2026-08-18
    Forward 接入后，最终前缀/渲染已顺延为 2.8，当前编号不要再按这条历史记录解释。
  - 加入事件不使用普通 2.1 数字 sender 前缀，避免 aiocqhttp 的 `nickname=user_id` 和重复时间。
- `common/parsers/message_parser.py`
  - 公共完整入口增加同语义的可选成员加入解析，未来其他入口无需依赖群聊包。
- `common/parsers/platform_api.py`
  - 新增 `fetch_stranger_info(...)` 和 `fetch_group_info(...)`，并为成员资料支持 `no_cache=True`。
- `_conf_schema.json`、`common/models/config.py`、`common/utils/config_reader.py`
  - 三处同步新增总开关、操作人开关和机器人 ID 开关；message_parsing 从 9 字段变为 12 字段。

初次输出已经包含：加入方式、新成员名称/ID、可选成员身份、可选环境名称/环境 ID、邀请或
审批操作人、事件时间和机器人账号 ID。成员/时间/环境/身份复用现有前缀开关，操作人和机器人
ID 使用独立开关。`[机器人ID]` 从一开始就只表示 raw `self_id`，没有机器人名称查询。

初次实现还建立了逐字段回退、元数据清洗、唯一系统冒号前拼接，以及 9 项成员加入专项测试。
这些数字是历史接入过程，不是当前验证口径；最新状态看本文唯一的 `## 当前验证状态`。

## 2026-08-08 新成员加入解析最终审查与加固记录

本轮对成员加入完整调用链、函数签名、传参、定义顺序、并发额度、普通消息兼容、注释密度、
文档和测试做了最终复核。主架构保持“公共核心 + 群聊薄适配”，没有把入口/守卫写入 common，
也没有让 common 反向导入 group_chat。

真实性与兜底加固：

- `TrustedMemberJoinEvent` 增加模块私有 verification token 和来源 event 绑定。
- 新增 `is_verified_member_join_fact(...)`；自行构造 dataclass 或跨事件复用 stale fact 不能生成 notice。
- `pipeline_entry.py`、`message_parsing_pipeline.py` 和群聊薄适配器都再次核对当前 event。
- `build_fallback_member_join_result(...)` 现在也强制接受当前 event；连公共解析异常后的最终兜底
  都不能只凭“曾经有真 token”越过来源边界。

资料完整性与字段回退加固：

- 群名片若只是用户 ID，会继续尝试后续 nickname/name，不再遮挡真实名称。
- 名称、身份、环境等动态字段分别捕获异常；一个坏字段不再拖整条事件进入总兜底。
- 成员、陌生人和环境资料若明确返回错误 `user_id/group_id/self_id`，会失败关闭。
- 资料 API 支持 JSON 字符串；空 `data` 不会覆盖顶层有效字段。
- 显式 `status=failed|failure|error` 或非零/不可解释 `retcode` 会被拒绝，即使错误 data 带
  匹配 ID 和可读名称，也不能污染可信系统前缀。
- 入口和 reply pipeline 的 `_call/_set_extra` 对属性读取和写入异常增加最外层保护，调试字段失败
  不再可能中断事件。

资源与并发加固：

- API 额度充足时，新成员、不同操作人、环境三条独立支路并发；每个人内部仍按成员资料后
  陌生人资料的顺序执行。
- 共享额度不足时继续按“成员 -> 操作人 -> 环境”串行，保持旧优先级和可预测回退。
- `group_member_cache/stranger_info_cache/group_info_cache` 的 `no_cache` 键和多账号维度已记录在文档。

专项测试保持 16 个测试方法，并把伪造/跨事件事实、薄适配异常 fallback、数字名片、异常动态字段、
错路由 ID、JSON/空 data、显式失败响应、并发启动和低额度顺序全部纳入。最终编译、全套测试、
配置同步、common 边界和 `__pycache__` 结果见唯一的 `## 当前验证状态`。

仍未改变的边界：真实 OneBot `group_increase`、NapCat/Lagrange 版本差异、多机器人连接路由和
特殊适配器动态代理尚未实机端到端验证；提示词构建、LLM、发送也仍未接入。未来提示词必须明确
解释 `[机器人ID]` 和 `[环境ID]`，但当前代码没有机器人名称富化，也不会自动欢迎新成员。

## 2026-08-18 Forward 最终接入、公共化与回归记录

本轮完成最后一个正文专用解析步骤：合并转发消息。它不是把旧版一个大函数直接搬回，而是按
“顶层来源选择、Forward 拉取、节点归一化、节点身份、逐槽正文、系统说明、格式化、群聊适配”
拆成可复用公共模块。下面的 2.2..2.8 是 Forward 初次接入时的历史阶段编号；同日后续又把
完整阶段编排统一下沉到公共 `current_message_orchestrator.py`，当前实时顺序以本节末尾的
“统一完整消息编排、结构化出口与最终审计”以及本文前部调用链为准：

```text
2.2 Reply
2.3 当前主消息 At
2.4 当前主消息 Poke/防伪
2.5 成员加入 notice
2.6 当前主消息 Forward
2.7 剩余通用组件（图片/文件/语音/视频等）
2.8 外层系统前缀组装与最终渲染
```

因此，“图片、文件、Forward 只在公共解析器存在、尚未接入群聊”已经是过时结论。现在它们会在
群聊 `_chat_plus_parsed_message` 生成前真实经过公共 Forward/剩余组件阶段；但媒体仍只做元信息文本化，提示词、
LLM、回复生成和发送仍未接入。

### 配置与读取顺序

新增不可变 `ForwardMessageParsingConfig`，挂在：

```text
group_chat.message_parsing.forward_message
```

21 项及默认值为：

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

深度、节点数、单节点组件数和单块字符数分别硬夹紧到 `0..10`、`1..200`、`1..500`、
`1000..100000`；读取器和公共核心各守一次边界。新结构与旧字段兼容顺序严格为：

```text
group_chat.message_parsing.forward_message
  -> group_chat.message_parsing 旧扁平键
  -> group_chat 旧扁平键
  -> 插件顶层旧扁平键
  -> 默认值
```

只兼容旧 `enable_forward_message_parsing` 与 `forward_max_nesting_depth`。每一级按键是否存在选择，
显式 `False` 和 `0` 都有效；新子对象的键只要存在，就不会再让旧配置暗中覆盖。Forward 内部开关
与外层普通消息、当前 Reply/At/Poke/成员加入配置完全隔离。

### 新运行模块与 Runtime

新增或正式接入的主要运行文件：

- `group_chat/pipeline/message_parsing_pipeline.py`：当前实时群聊薄适配，调用公共完整编排器。
- `group_chat/pipeline/expand_forward_messages.py`：初次接入时的 2.6 适配器，现为兼容/专项测试表面。
- `group_chat/pipeline/expand_remaining_messages.py`：初次接入时的 2.7 适配器，现为兼容/专项测试表面。
- `common/parsers/current_forward_chain_expander.py`：顶层 Forward 逐槽扫描、raw/source 选优和占位。
- `forward_models.py`：结构化 metadata/notices/body 模型。
- `forward_context.py`：默认值、硬限制、缓存/活动集合和输出截断。
- `forward_source_reader.py`：Forward/Node/Nodes/dict/list/JSON 来源读取。
- `forward_fetcher.py`：`get_forward_msg -> get_msg`、参数变体、账号路由和缓存。
- `forward_node_normalizer.py`：每节点 metadata/segments 归一化和组件限制。
- `forward_node_identity.py`：按节点历史环境富化发送者、角色和环境名称。
- `forward_at_parser.py`、`forward_poke_parser.py`、`forward_notice_parser.py`：各自单槽解析。
- `forward_chain_parser.py`：逐槽正文解析并收集结构化 notices。
- `forward_formatter.py`：唯一的节点结构冒号与转发块边界生成器。
- `forward_node_parser.py`：单节点编排。
- `forward_parser.py`：薄公共门面、活动路径和节点级循环。

`ParserRuntime` 新增 `forward_message_config`、`inside_forward`、独立 `forward_depth`、
`forward_sender_name/id/role` 和 `forward_environment_name/id`。`inside_forward` 在
Forward -> Reply -> Forward 中保持粘性；`for_forward_frame(...)` 给每个节点和 Forward 内 Reply
创建自己的历史帧。Reply 深度与 Forward 深度分离，进入 Reply 不会提前耗尽嵌套 Forward 限制。

### 来源、API、缓存与循环

- 包装 message chain、source 快照和 raw OneBot 链按顶层 Forward 出现序号配对，再按信息量选择；
  内联 nodes/content 优先于只有 ID 的候选，同信息量 raw 优先。三份来源从不拼链。
- `event_message_reader.py` 的 raw 入口只接受明确消息载荷，且所有解析只改工作链副本；原链、raw、
  节点字典和 `message_str` 保持不变。
- ID-only Forward 先调 `get_forward_msg`，失败再调 `get_msg`；Forward 内 ID-only Reply 复用公共
  `fetch_message_node_by_id(...)`。`fetch_missing_content=false` 时两者都不补取。
- 所有 message/forward 请求携带可用的 `self_id`；`forward_cache`、`message_cache` 的键都是
  `(self_id, message_id)`。成员/陌生人/环境缓存继续按既有账号维度规则共享。
- `active_forward_ids`、`active_inline_forward_objects`、`active_message_ids` 只表示当前递归路径，
  与普通缓存分开并用 `try/finally` 退出；因此自引用或 A↔B 循环只停止当前槽位，同 ID 兄弟节点
  仍可复用缓存并分别渲染。
- Forward、Reply、At、Poke、当前发送者、成员加入等所有真实平台调用共享每条消息 30 次硬预算；
  每个参数变体都按一次真实调用计数，显式失败 `status/retcode` 响应不能进入正文或 notice。

### 节点槽位、冒号与降级

- 每个节点、每个组件槽位都独立解析。多个 At/Poke/Reply/媒体不会合并或因同类已出现而跳过，
  解析结果严格替换原槽位。
- At 保留 ID、名称、可选身份，@AI 追加 `(你)`，@全体固定为全体成员；Poke 永远是历史、未验证
  组件，正文原位固定 `[ComponentType.Poke]`，关系说明放在当前节点结构冒号左侧。
- Forward 内 Reply 使用专属 sender/time/role/environment 五个开关；其内部 notices 归属于 Reply
  自己的结构冒号。结构化历史 `group_increase` 可补成员、操作人、环境和时间，但始终标注历史/
  未验证，普通文字不能被提升成事件。
- metadata、notices、body 始终分离，由 formatter 一次性生成唯一冒号；正文、URL、文件名、引用
  或嵌套内容里的冒号不参与定位。所有节点元数据/notices/结构标记关闭时不制造孤立节点头。
- 单槽、单节点、动态属性、dict 子类、API、日志异常都局部失败关闭；后续槽位和兄弟节点继续。
  深度、节点、组件、字符超限和循环均有明确占位/截断说明。元数据与 notices 通过安全原子清洗，
  防止冒号、换行和括号注入；没有配置项时不擅自展示节点 message ID。

### 迁移备份与验证边界

`forward_parser_legacy.py` 是未导入的迁移备份。当前目录没有 Git 元数据，暂时保留它便于人工比较；
它不在运行链、公共 API 阅读顺序或验证对象中，后续如确认无需保留再单独处理，不能把它误写成
第二套正在运行的 Forward 实现。

Forward 初次接入快照曾记录：BOM-aware 编译 113 个 Python 文件、全套 112 项单元测试、
Forward 专项 36 项。它们只是历史数字，已由同日后续最终审计的 119 文件 / 147 项结果取代；
schema/model/reader 同步、`common` 不反向导入聊天运行时、无 `__pycache__` 的边界仍成立。这些
验证覆盖本地替身和异常代理，不等于真实 AstrBot/
OneBot 端到端。真实多账号路由、NapCat/Lagrange 与其他适配器的 raw/组件差异、真实 Forward/
Poke/group_increase 事件仍需实机观察。

### 统一完整消息编排、结构化出口与最终审计（同日后续）

Forward 初次接入后又做了一轮整条消息链复核，解决了“公共字符串入口和群聊分阶段入口虽然
复用底层组件，但仍可能各自维护顺序”的问题。新增 `common/models/current_message.py` 和
`common/parsers/current_message_orchestrator.py`，现在只有这里决定完整消息顺序：

```text
Reply -> At -> Poke -> 成员加入 -> Forward -> 剩余通用组件
      -> 当前发送者/时间/环境元数据 -> 外层 notices -> 最终渲染
```

所有阶段共用同一份 `parse_context` 和同一个 `call_action`。元数据查询移到正文组件之后，是为了
在 30 次共享额度接近耗尽时优先保留原消息槽位信息；这只改变查询时序，不改变输出布局，最终
元数据和 At/Poke/成员加入 notices 仍位于唯一系统冒号左侧。`parse_current_message(...)` 返回
`CurrentMessageParsingResult`，包含最终文本、正文、系统前缀、notices、成员加入 notice 和顶层
工作链快照；兼容 `parse_current_message_text(...)` 只取其中的 `text`。

群聊 `message_parsing_pipeline.py` 现在只读取一次 source/raw、映射配置和写成员加入调试 extra。
旧 `expand_reply/at/poke/forward/remaining`、`prepend_message_metadata.py` 与
`parse_member_join_notice.py` 仍保留给旧分阶段调用方和专项测试，但不属于第二条实时主链。

解析完成出口也已结构化：

- `ParsedMessageResult(text, parsing_completed)` 表达解析产物本身。
- `MessagePipelineResult(accepted, parsed_message, stop_reason)` 表达准入、解析和停止状态。
- `ready_for_reply` 只有在准入通过、无停止原因、解析完成且文本非空时为真。
- 黑名单停止原因为 `sender_blacklisted`；最外层解析异常为 `message_parsing_failed`。
- 结果从 `run_reply_pipeline` 经 `launch_reply_pipeline` 到 `GroupChatReceiver.handle_message` 原样返回。
- `_chat_plus_parsed_message` 等 extras 只是兼容观测面；平台拒绝写 extra 或 logger 自身异常时，
  正式返回值仍保留。

本轮冗余和代理安全加固包括：

- `common/utils/ids.py` 对 `message_obj`、`message_id`、`timestamp`、getter 属性读取、getter 调用和
  `__str__` 分别失败关闭；高低优先级指令阶段仍能生成同一兜底键。
- `entry.py` 对自定义消息链容器的 `__bool__` 异常按空/未知事件失败关闭，避免误放行。
- `common/utils/logging.py` 成为唯一无副作用日志 helper；重复日志实现已移除。
- `chain_in_place_parser.py + component_fallback.py` 给每个普通/Reply/Forward 槽位独立边界；
  异常 dict 子类先尝试恢复内建 `type/data`，具体 handler 异常不重试 API，只降级当前槽位。
- Forward 候选评分最多采样 8 个节点、每节点 8 个组件；无 `type` 节点判断不调用动态 dict
  子类可能覆写的 `__contains__`，避免在正式节点/组件限制前出现无界扫描或代理副作用。

配置最终核对确认：12 个外层开关和 Forward 21 字段在 schema、dataclass、reader 与公共默认值
之间名称、顺序、类型、默认值一致。Forward 内各类组件当前是遇到即解析，没有每类独立总开关；
`fetch_missing_content` 只控制缺失正文补取，API 总预算 30 仍是硬限制，不是配置项。显式传给旧
公共字符串入口的 `group_role` 视为调用方已确认事实，即使 `include_group_role=False` 仍兼容展示；
标准 `MessageParsingConfig` 路径不会产生这项例外。

最终本地验证是：119 个 Python 文件 BOM-aware 编译通过，147/147 单元测试通过，schema JSON
有效，`common -> group_chat/private_chat` 反向导入为 0，2040 个可解析调用的参数错误为 0，
已知 async 漏 await 为 0，未定义全局符号为 0，顶层导入环为 0，生产类/函数/方法缺失 docstring
为 0，`__pycache__` 为 0。

原子化结论需要诚实表达：本次新 Forward 模块、结果模型、日志/fallback helper 和兼容适配层的
职责边界清楚，各阶段函数基本只做一件事；但整个历史仓库尚不能字面宣称所有文件都已拆到最小，
`reply_parser.py`、`identity_parser.py`、`current_message_orchestrator.py` 和
`component_slot_parser.py` 仍较大。当前静态/动态检查没有发现由此引起的接线错误，后续若继续
拆分应单独进行并保持 147 项回归，不要和回复生成接入混成一次高风险改动。

## 解析与回复骨架阶段小结（历史回顾）

截至群聊历史接线完成，已有以下能力。

- 插件入口和群聊接收保护已经搭好。
- 配置系统已经有最小闭环；`message_parsing` 的 12 个既有外层行为开关继续覆盖普通消息、
  主消息 At/Poke、引用扩展和成员加入，另有 `forward_message` 21 字段独立控制转发内部结构、
  元数据、Reply/At/Poke/历史通知、嵌套、补取和资源硬限制。
- 指令过滤和黑名单守卫已经接入。
- 回复管线第二步（消息解析）已接入普通 Reply、当前主消息 At、当前顶层 Poke/防伪、受信成员
  加入、顶层 Forward、图片/文件/语音/视频等剩余通用组件、当前消息元数据、外层 notices 和
  最终渲染；所有实时入口委托同一个公共完整消息编排器。
- 仅群聊会自动保存入站历史。群聊 ready 消息打包为扁平化 `GroupChatReplyInput`，
  再派发到 `run_group_chat_reply(...)`。上下文构建、回复决策、提示词、LLM 与发送仍待接入。
- 消息解析采用“唯一公共编排器 + 独立链级展开器/槽位解析器/fallback + 群聊薄适配”的结构；
  旧分阶段群聊文件只是兼容/测试表面，不是第二条实时链。
- 公共解析器已经比较细，能把复杂消息组件转成模型可读文本；当前顶层 Reply/At/Poke/Forward
  的链级循环都已下沉为入口无关模块；公共结构化入口、兼容字符串入口与群聊入口使用同一完整
  顺序和 Forward 行为。私聊未接入上述流程。
- 成员加入同样采用公共事件事实核心 + 群聊薄适配；一次性空消息绕过、私有 token、来源 event、
  API 响应校验、逐字段回退、并发额度和最终 fallback 都有明确安全边界。
- 当前/引用/转发作用域、@目标缓存键、@全体、AI 自身名称、真实 API 次数限制和失败占位均有
  明确边界与回归测试。
- `ParsedMessageResult/MessagePipelineResult` 已形成明确解析完成出口，`ready_for_reply` 可直接供
  后续上下文、决策和回复阶段判断；ready 消息现在还会被扁平化派发到回复路径骨架，但骨架
  返回 None，仍不代表回复阶段已经真实实现。
- 未来回复链路的模块边界已经铺开，并且有大量注释说明职责。
- 成员加入目前仍只生成解析结果中的结构化 notice；没有提示词、LLM、发送、
  机器人名称富化或自动欢迎，真实 OneBot 实机端到端验证仍待完成。

下一位 AI 接手时，首先要承认这个真实状态：它是一个正在变成完整插件的重构骨架，解析层先行，回复层刚接到骨架占位、生成链路待接。

## 2026-09-08 AstrBot 4.27.3 -> 4.27.5 兼容性复核

用户确认当前重构以 AstrBot 4.27.3 为原基线；本次对照的实际参考源码是
`D:\new-test\Reference materials\AstrBot-4.27.5`。当前磁盘版本仍停在
`MessagePipelineResult` 解析完成出口，没有 `GroupChatReplyInput` 或真实回复阶段；
先前跨会话记忆中不同快照的 151 项数字不能替代本目录实读结果。
（时点说明：本段描述 2026-09-08 当时的磁盘状态；次日已新增扁平化 `GroupChatReplyInput`
回复输入骨架，当前状态以本文“当前接手摘要”和“当前入口调用链”为准。）

本次核对入口装饰器、事件 getter/extra、默认 LLM 禁止标记、组件类型、OneBot API、Reply、
Forward、媒体与指令标记。4.27.5 仍支持现有公开事件 getter、`_has_send_oper` 和
`should_call_llm(True)` 的禁止默认 LLM 语义；`bot.call_action`/`bot.api.call_action`、
`get_msg/get_forward_msg` 及 `self_id` 路由与当前平台封装兼容。

已从官方 v4.27.3 获取源码，与本地 4.27.5 忽略换行差异后比较：

- `astrbot/core/message/components.py`
- `astrbot/core/platform/astr_message_event.py`
- `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py`
- `astrbot/core/pipeline/preprocess_stage/stage.py`

以上四文件相同，未发现这些消息接口在 .3 -> .5 间的升级回归。媒体工具的音频格式转换则
新增实际文件格式检测，避免扩展名相同就跳过转换。4.27.5 更新记录主要为首次 CLI 密码显示修复。
下列包导入、丢槽和接收时刻问题在 .3 参考行为中同样存在，不能误记为本次升级才引入。

已修复：

- `main.py` 及生产模块内部导入改为包相对导入，解决标准插件加载器使用
  `data.plugins.<安装名>.main` 时 `No module named 'common'`。新增包初始化文件，测试 mock
  路径同步使用当前包名；未增加生产 `sys.path` 修改或顶层模块别名。
- `common/utils/ids.py` 不再将原生 `message_id` 当成全局唯一键。原生键现在包含平台 ID
  （缺失时回退平台名称）、机器人账号、群 ID、会话 ID 和消息 ID，防止 Telegram 等会话内
  递增 ID 平台的群 A 命令误拦群 B 普通消息。动态属性读取仍按字段失败关闭。
- `common/parsers/component_normalizer.py` 改用公开 `astrbot.api.message_components`，并
  按组件逐类读取；个别类缺失或非类型导出不再使其他组件同时降级。通用对象/字典回退仍保留。
- `common/parsers/event_message_reader.py` 遇到空包装链时继续尝试公开 `get_messages()`，
  避免新包装形态提供空 `message_obj.message` 而公开 getter 有内容时丢正文。

- `common/parsers/onebot_message_reconciler.py` 对 aiocqhttp 普通消息读取 raw，在账号/群/发送者
  不冲突且包装链可唯一对齐时补回 At/File。相邻文本匹配遵循适配器的合并/strip 规则；文件
  ID/URL 冲突不能靠同名掩盖，同名或重复目标产生多种对齐路径时保留原链。包装和 raw 各限
  512 槽位，来源不变，零 API；公共编排器和群聊空消息守卫共同接入，纯丢失 At/File 可继续解析。
- `timestamp_parser.py` 对隐式 aiocqhttp 当前消息使用 raw.time，缺失时返回未知时间。
  显式 timestamp/data/message_obj/fallback 和其他平台优先级保持；不会拿接收时刻补发送时间。
- `current_reply_chain_expander.py` 仅对当前顶层包装 Reply 启用时间核实；`reply_parser.py` 清除
  已知错误的接收时刻，经共享 get_msg 缓存和 30 次 API 预算读取历史时间。失败时保留内联正文，
  时间未知；显式字典时间及嵌套历史范围保持。关闭时间展示时，缺少时间不再单独触发查询。

新增 `test_plugin_imports.py`、`test_public_component_api.py`、`test_onebot_message_reconciliation.py`
和 `test_message_timestamps.py`，原出口/编排器测试追加跨群与空链回归；入口测试共用最小
`tests/astrbot_stub.py`，避免相互导入测试用例。该轮初步结果为 172 项测试、127 个 Python 文件，
已被同日后续公开 API/多层备用复核取代；最新结果只看“当前验证状态”。项目与参考目录均无
可用 Git 元数据，无法执行 `git diff --check`。
未安装真实 AstrBot 依赖、未运行 AstrBot/OneBot 服务；参考适配器实际方法的隔离执行也使用
Event/组件/API 替身，只用于复现时间赋值，不能当作真实平台端到端验证。

仍需注意：AstrBot 预处理先于插件 handler，可将 Image 路径本地化、将 Record 经 STT 替换
为 Plain；这是插件收到的实际事件形态，不应把 `get_messages()` 称为尚未经过平台处理的
原始 OneBot 链。raw 现有多个受限消费者：Forward 候选、At/File 恢复、时间和通知真实性校验；
Forward 快照只读一次不代表整条解析只读取一次 raw。STT 改类型和文字改写导致无法对齐时不恢复。
如果其他上游插件仅主动删除 At/File，本地不能区分它与适配器丢槽，仍可能按原始内容补回；
这类插件组合需要实机联调。无法唯一对应的文件保留包装链，不声称所有丢失媒体都能恢复。

## 2026-09-08 公开文档 API 与多层备用复核

用户明确要求公开 API 优先，仅在公开能力不足时保留内部兼容点；原有多层备用必须保留并验证
实际输出。完整官方依据、接口映射、保留的内部点和故障降级矩阵见 `API_COMPATIBILITY.md`。

本轮读取参考 4.27.5 自带官方开发指南，并在线读取 OneBot v11 官方公开 API 文档。AstrBot
文档明确公开组件导入、message_obj/raw_message 和 `event.bot.api.call_action`；这些数据载体
不能误记成私有 API。生产代码无 `astrbot.core.*` 导入。`_has_send_oper` 和 `call_llm` 属性
仍属内部兼容依赖，集中在 entry 边界并有失败关闭测试，不宣称官方稳定承诺。

主要修复及保留规则：

- 平台入口优先 `bot.api.call_action`，直接 `bot.call_action` 仍作为缺失/不可读入口的兼容备用。
  请求失败仍由显式调用方按预算降级，不在 resolver 内偷偷重发。
- Reply 和 Forward 使用同一参数生成器。get_msg 首选整数 message_id（含负数），get_forward_msg
  首选字符串 id；既有键名/类型变体和 get_msg 单节点备用保留，每次尝试按真实调用计数。
- `event_message_reader.py` 统一公开 getter -> 包装链 -> 纯文本方法 -> 公开文本字段。公开
  getter 成功返回空链时保留该明确结果；方法异常不再提前切断下一来源。
- 命令预扫描、群聊空守卫和正文入口复用上述读取器；命令检测也经公开组件归一化支持通用
  Text/Plain 对象/字典，不再硬依赖 Plain 导入成功，坏槽位不会遮住后续可读命令。
- 群名获取走精确官方 get_group_info 并共享上下文、缓存与预算，当前正文/Reply/旧元数据包装器
  均透传。其他平台或无 action 旧事件保留 get_group，增加 5 秒超时；显式历史群不套用当前群名。
- `chain_in_place_parser.py` 为恢复 helper、类型占位 helper 自身再加独立边界；最后直接写入
  固定 text/未知段，不重新运行已失败的具体 handler/API。
- `chain_renderer.py` 对残留非文本保留类型占位，通用阶段整体失败时也把 parsed_chain 收敛成
  文本槽位。编排器整链/单槽渲染均失败后，使用 `_read_last_resort_text` 独立读取明确正文，
  仍失败才写未知段，不把同一渲染函数的故障当成原文不存在。
- raw At/File 可选恢复的容器长度检查也纳入异常保护；外部坏容器不绕过编排器后续降级。

降级只保证尽量保留可读正文、组件位置和明确占位，不伪造缺失的身份、时间或系统事件。
最外层 `run_reply_pipeline` 总异常仍返回 `message_parsing_failed`，`ready_for_reply=False`。
日志/extra 失败不改变真实返回值。`forward_parser_legacy.py` 只是迁移参考，不是运行兜底；
当前兼容分步入口继续使用公共解析器，未删备用。最终实测 209/209，130 文件编译通过。

## 2026-09-09 群聊回复路径骨架接入记录

本轮在解析完成出口之后接入第一段真实回复链路骨架：`reply_pipeline` 从两步扩展为三步，
ready 消息会被扁平化打包并派发到群聊专用回复路径。本节按历史记录惯例保留接入过程；
当前最新口径仍以本文前部“当前接手摘要”“当前入口调用链”和“当前验证状态”为准。

### 背景与目标

解析层成熟后，后续步骤（上下文构建、回复决策、提示词、LLM、发送）需要一个统一入口。
直接让这些步骤继续接触 AstrBot event 会把动态代理、getter 兼容和平台差异重新引入回复链，
绕过解析层已经建立的真实性与降级边界。因此本轮先打“扁平化关卡”：解析出口之后一次性
提取“AI 实际看到的完整最终文本”和最小会话上下文，打包成不可变值对象向下传递。

### Git 基线

以下提交号仅对应 2026-09-09 当时初始化的本地仓库，当时未连接远端。现在的[工作目录](#工作区与插件目录)和用户管理的仓库分开。

- `2cda450` 初始提交：解析边界完成态（136 个文件；Reference materials 按 .gitignore 排除）。
- `be8d742` 本轮骨架增量：扁平化回复输入与派发接线。
- 本轮文档同步修正（130->132 遗漏修正等）另有一次提交。

### 新增与修改的文件

新增运行文件：

- `group_chat/reply_input.py`
  - `GroupChatReplyInput`：frozen+slots 扁平只读值对象。`ai_visible_text` 原样保存
    `result.parsed_text`（系统前缀 + 系统说明 + 正文，即 AI 实际看到的完整形式）；
    另有 `platform_name`、`group_id`、`sender_id`、`self_id`、`message_id` 五个一次性
    会话上下文字段。回复阶段从此不再持有 event 引用。
  - `build_group_chat_reply_input(event, result, sender_id, self_id, logger)`：唯一打包入口。
    只打包 `ready_for_reply` 的结果；守卫停止、解析失败、空文本、无解析产物一律返回
    None，不伪装成可回复输入。sender_id/self_id 复用 pipeline_entry 已提取的值，
    不重复读取事件代理；platform/group/message_id 按各自安全 getter 提取，单个字段
    不可读只降级为空字符串。message_id 复用 `get_event_message_id`（带平台/账号/会话
    作用域），仅用于日志关联，不是持久化主键。

修改运行文件：

- `group_chat/pipeline/reply_pipeline.py`
  - 新增第三步“回复派发”：仅在 `ready_for_reply` 为真时执行。打包成功写
    `_chat_plus_reply_dispatched` 并 `await run_group_chat_reply(...)`；打包被防御性拒绝写
    `_chat_plus_reply_input_rejected`；回复路径内部异常被隔离、写 `_chat_plus_reply_stage_failed`
    后正常返回，不丢弃已完成的解析结果。
  - 与解析子管线的异常原则一致：回复路径是解析出口之后的业务边界，它的失败不能反向
    破坏结构化返回值。
- `group_chat/reply_service.py`
  - 从纯预留说明升级为回复路径编排入口 `run_group_chat_reply(reply_input, config, logger)`。
  - 当前为骨架占位：只记录到达观测日志（message_id、group_id、文本长度），不读取
    event、不调用 LLM、不发送消息，固定返回 None。函数内 TODO 标注后续四步：
    上下文构建 -> 回复决策 -> 提示词构建 -> 回复生成与发送；后续接入时应消费
    `ai_visible_text` 并通过 `common/platform` 预留封装访问平台能力。

新增测试文件：

- `tests/test_group_chat_reply_input.py`：10 项专项回归（打包字段与原值一致、四种未 ready
  拒绝、getter 逐字段降级、frozen+slots、骨架入口坏日志不抛错、成功路径派发参数校验、
  黑名单/解析异常不派发、回复路径异常保留解析结果）。

### 设计边界

- 扁平化不做二次解释：`ai_visible_text` 直接取 `parsed_text`，不 strip、不改写冒号或组件
  标记；解析层保证的原位顺序和唯一系统冒号原样进入回复阶段。
- 打包只消费已有产物：不读取正文、不触发任何平台 API、不重新解析；30 次共享额度在
  解析阶段已经结束，回复骨架阶段零平台调用。
- 未 ready 不派发：黑名单停止（`sender_blacklisted`）、解析总异常（`message_parsing_failed`）、
  空白最终文本都不会进入回复路径；观测工具可凭 `_chat_plus_reply_dispatched` 区分
  “解析完成”与“已派发”。
- 群聊专用：`reply_input.py` 与 `reply_service.py` 都位于 `group_chat`，`common` 层未反向
  依赖聊天运行时；未来私聊可按同样模式建立自己的扁平输入与回复路径。
- 返回契约不变：`run_reply_pipeline` 仍返回同一个 `MessagePipelineResult` 对象，派发发生在
  返回之前但不改变结果内容；`main.py::on_group_message` 继续只 await receiver。

### 本轮验证

全套 219/219 项单元测试通过（新增 10 项）；132 个 Python 文件 BOM 感知无写入编译通过；
`_conf_schema.json` 有效；`common` 无 `group_chat/private_chat` 反向导入；无 `__pycache__`
残留。本轮未新增配置项，schema/model/reader 三方同步关系未变化。仍为本地替身回归，
未启动真实 AstrBot/OneBot；回复路径内部真实步骤（上下文、决策、提示词、LLM、发送）
尚未接入，不能把“已派发骨架”表述为“已回复”。

### 文档同步

README 的“当前运行边界”“群聊回复路径骨架”“验证与交接”，本文“当前接手摘要”“一句话判断”
“当前项目的真实形态”“当前入口调用链”“目录地图”“重要禁区第 13 条”“AI 接手时的阅读顺序”
“当前验证状态”“最后总结”，以及 API_COMPATIBILITY 的复核日期、验证边界说明和回归定位表
均已同步。上一轮对同一文件的两个并行编辑曾互相覆盖，导致“130->132”数字修正丢失，
本轮已修复并改为顺序编辑；后续维护同一文件时应避免并行 Edit。

## 2026-10-13：AstrBot 4.28.2 兼容复核与逻辑修复

### 对照范围与结论

本轮使用 `D:\new-test\Reference materials\AstrBot-4.28.2`，已核对源码与 pyproject 的版本定义。
读取范围包括 `astrbot/api` 公开导出、消息事件与组件、配置/插件加载器、唤醒/预处理/执行阶段、
aiocqhttp 事件转换、相关变更记录及 `docs/zh/dev/star/guides` 官方指南。参考目录只读。

当前使用的公开 API 主路径仍可对接：`get_messages`、会话/群/发送者/自身 ID、raw/extras、
配置 Mapping 读取、handler 优先级和官方指南里的 `event.bot.api.call_action` 均继续成立。
保留 `bot.call_action`、通用对象/字典、逐字段/逐槽/逐阶段及最终文本备用。
`event.role` 的框架权限语义与插件群角色用途不同，相关缺口见下文。

旧兼容逻辑仍有依据：aiocqhttp 转换错误仍可能丢 At/File，消息包装时间仍取接收时刻，
顶层 Reply 的包装时间也不等于原消息时间。保留唯一对齐恢复、当前 raw.time、Reply get_msg
校时。预处理可修改媒体路径或把 Record 转为 Plain；不将这些合法处理恢复成原始 raw。
4.28.1 起保留原图附件不等于所有音频临时路径长期存在，未来异步媒体消费需另定生命周期。
4.28.2 的数据库 UTC 修复不要求改动当前解析时间来源或显示时区。

已核对 `astrbot.api.logger` 的调用模块路由，现有日志 helper 可被识别为本插件，无需迁移。
`should_call_llm(True)` 仍表示禁止默认 LLM；`_has_send_oper` 仍是内部发送标记，继续隔离使用。
唤醒、白名单、限流与预处理先于插件执行；插件优先级不会绕过这些阶段。

### 已复现并修复的三个既有缺口

1. **群身份与框架权限混淆。** AstrMessageEvent 默认 role 为 member，唤醒阶段按全局 admins_id
   改为 admin；这不是 QQ 群成员角色。`sender_parser.py` 移除该备用，保留明确群资料字段，
   缺失时由完整编排器查询 `get_group_member_info`。接口失败/不可用/额度耗尽时保持未知；
   旧 `prepend_message_metadata.py` 也遵守 include_group_role，关闭后不回填身份。
2. **身份槽位绕过共享预算与账号隔离。** `identity_slot_parser.py` 向发送者/自身身份 builder
   传递运行时账号及 parse_context；builder 的群名、群角色和登录查询使用同一上下文。
   `platform_api.fetch_login_info` 计入 30 次预算、按 `(self_id,)` 缓存成功或失败，携带可用
   self_id 并拒绝失败 status/retcode、冲突 user_id/self_id。显式账号与事件账号明确不同，
   `resolve_self_name` 不使用该事件 getter/raw 昵称，只保留显式名称或目标账号 API；无冲突
   或账号缺失时仍保留兼容备用。其他平台 SDK 和 AstrBot 上游请求不在插件 action 计数内。
3. **Forward 按序号错配。** 4.28.2 的 Forward 需要 ID，适配器可跳过前面缺 ID 的无效段；
   旧代码会把后一条包装 Forward 配到前一条 raw 正文。`current_forward_chain_expander.py`
   现先核对资源 ID，再在可配对候选里做有界信息量评分。只有数量一致、已知 ID 无冲突且无
   跨槽错位证据时，才保留无 ID 同序号兼容；source 的可信 ID 可作为 current 缺 ID 时的锚。
   Node/Nodes 的历史消息 ID 不参与资源配对。不可靠增强被放弃，当前组件继续走既有补取/占位。

这三类问题在原插件代码中已存在，本轮依据新版源码复现；没有证据称它们由升级新引入。
全部新增生产逻辑继续使用中文注释，公共层不反向依赖群聊模块。

### 回复边界与验证

群聊回复骨架继续只消费扁平 `GroupChatReplyInput` 并记录日志，不调用 LLM 或发送。
但非空且被唤醒的事件，在该骨架返回后仍可能进入 **AstrBot 默认 LLM**；本轮未改变这一策略。
以后接入真实回复时必须明确由谁接管，不能把插件未发送解释为宿主也不会回复。

原全套 219 项本轮先复跑通过，再新增 24 项回归：群角色 6、身份预算与账号隔离 13、Forward
配对 5，最终 **243/243 通过**。其中 Forward 原始错配场景执行完整展开/渲染，确认只出现
目标资源正文、不出现错误前槽内容，且没有新增平台 API 请求。
134 个 Python 文件 BOM 感知无字节码编译、配置 JSON、公共层反向导入检查与 git diff --check
均通过，未留下 __pycache__。

另外抽取 4.28.2 少量真实源码方法，注入最小依赖替身后执行事件 getter、消息类型、extras、
默认 LLM 开/关和公开日志代理调用模块路由检查。完整 AstrBot 导入在缺少 deprecated 等依赖处
失败，未安装依赖、未启动服务、未连接 OneBot/NapCat/Lagrange，也未验证真实 LLM 与发送。
源码契约核对、本地替身回归和源码方法抽取执行不能替代实机端到端结论。

README、API_COMPATIBILITY 与本文当前摘要/调用链/验证数字均已同步；旧 219/132、209 等
仅保留在有日期的历史记录。参考路径已更新为 AstrBot 4.29.3 与 MaiBot 1.3.18。
本轮按用户要求分两次本地提交：`df7ff72` 保存代码与测试（10 文件，+811/-43），随后单独提交
README、API_COMPATIBILITY 与本文三份同步文档。当时没有记录文档提交自身的哈希，也未配置远端或推送。正式 Codex 记忆未写入新的增量文件。

## 2026-10-14 上下文分组条数配置与公共分组工具接入记录

### 背景与目标

上下文需要按“一条消息一行”竖排累积，“多少条消息算一组”必须由用户配置，且群聊与未来私聊
各自取自己模块的值，不能互相顶掉待处理消息。本轮只做这一件事：配置项 + 公共分组工具 +
回归测试，不接入上下文构建、回复决策、提示词、LLM 或发送。

### 新增与修改的文件

- `_conf_schema.json`：`group_chat.items` 新增 `messages_per_group`（int，默认 10），位于
  黑名单与指令过滤之间，配置面板可直接填写。
- `common/models/config.py`：`GroupChatConfig` 新增 `messages_per_group: int = 10`，与 schema
  默认值一致；模型继续是 frozen + slots。
- `common/utils/config_reader.py`：读取 `group_chat.messages_per_group`，复用既有 `_clamp_int`
  夹紧到 1..200（0 与负数夹到 1，超大值夹到 200，不可解析值回退默认 10 并保留恒显告警）。
- `common/utils/message_grouper.py`（新增）：`MessageGrouper` 只负责“按条数分组”。
  `add_message` 未凑满返回 None，凑满返回按到达顺序排列的不可变 tuple 并清空缓冲；
  `pending_count` 观测“当前读到第几条”；`clear()` 丢弃半组；非法条数一律退化为每组 1 条。
- `tests/test_message_group_config.py`（新增 10 项）与 `tests/test_message_grouper.py`
  （新增 10 项）。

### 设计边界

分组工具不读配置、不认识群聊或私聊：每组条数一律由调用方传入，因此群聊与私聊各自持有实例
就天然隔离，两侧进度不会互相干扰。真正的范围限制只放在配置读取层，工具内部只保留“不会永远
凑不满”的最后防御。本轮没有新增任何运行时调用点：`run_group_chat_reply` 仍是骨架占位，
不会累积消息、不会在凑满一组后触发上下文构建或回复，`ready_for_reply` 语义也没有改变。

载体约定已经写明：调用方传入的是“解析完成后的那一条消息”（解析出口文本，或回复阶段的
`GroupChatReplyInput`，其 `ai_visible_text` 即系统前缀 + 系统说明 + 正文的完整形式），分组不重跑
解析、不接收原始 event 或原始组件链；只有通过入口与守卫的消息才可能进组；一条消息自身可能已是
多行（如合并转发节点结构），因此“一条消息一项”不保证每项单行。以上契约同时记录在
`message_grouper.py` 模块文档、`GroupChatConfig.messages_per_group` 注释和 README 中。

### 本轮验证

```text
BOM 感知无写入编译：137 个 Python 文件通过
_conf_schema.json：JSON 解析有效
python -B -m unittest discover -s tests -t ..：263/263 项通过（原 243 + 本轮 20）
上下文分组条数：schema/模型/读取器三处默认值一致，越界与非法值均有回归
__pycache__：无
```

分组进度隔离由“两个实例分别传入不同条数”的回归覆盖。真实 AstrBot/OneBot 连接、真实消息
累积与分组触发仍未验证，因为运行时调用点尚未接入。本轮按用户要求只做本地提交，未配置远端、
未推送。

## 2026-10-30 AstrBot 4.29.3 兼容复核记录

### 触发与范围

用户要求核对：项目此前基于旧版 AstrBot 的方案，在当时的 `AstrBot-4.29.3` 下是否仍然
兼容可用，并把说明文档/记忆文档里的参考版本号更新到最新。本轮只做只读核对 + 文档与注释同步，
不改动任何运行时代码逻辑。

### 结论

现有方案仍然兼容可用，没有必须迁移的公开接口变更。逐项证据全部来自
`D:\new-test\Reference materials\AstrBot-4.29.3`：

| 项目依赖 | 4.29.3 现状 |
| --- | --- |
| `astrbot.api` / `.event` / `.star` / `.message_components` 公开导出 | 全在；`AstrBotConfig`、`logger`、`AstrMessageEvent`、`filter`、`Context`、`Star` 与全部消息组件类名不变 |
| `filter.EventMessageType.ALL / GROUP_MESSAGE` 与 `priority` | `EventMessageType` 仍是 enum.Flag；`register_event_message_type(..., **kwargs)` 把 priority 收进 `extras_configs` 并参与排序 |
| 事件 getter | `get_messages`、`get_message_str`、`get_group_id`、`get_self_id`、`get_sender_id`、`get_sender_name`、`set_extra/get_extra`、`stop_event/is_stopped/get_result`、`should_call_llm`、`is_private_chat`、`get_group` 全部保留 |
| `event.role` 语义 | `__init__` 仍写 `member`；`waking_check/stage.py` 仍按 `admins_id` 改写为 `admin` |
| 默认 LLM 闸门 | `process_stage` 仍是 `not event._has_send_oper and is_at_or_wake_command and not event.call_llm` |
| 阶段顺序 | Waking → Whitelist → SessionStatus → RateLimit → ContentSafety → PreProcess → Process → ResultDecorate → Respond |
| aiocqhttp 转换 | At/File 富化异常仍直接丢弃该段；`abm.timestamp = int(time.time())`；Reply 内联时间仍来自转换时刻 |
| 预处理 | 图片本地化并改写 `file/path/url`；音频转 wav；STT 可把 Record 改写为文本 |
| `event.bot` | 基类无该属性，由 `aiocqhttp_message_event` 构造时写入；读取处已有 getattr 兜底 |

### 4.29.x 新行为（旧文档未记录，本项目均已满足）

1. `star_manager._load_plugin_metadata` 调用 `_PluginUpdater.validate_plugin_metadata`：`name`、
   `desc`、`version`、`author` 必须存在且为非空字符串，不合格直接加载失败。
2. `_validate_astrbot_version_specifier` 用 PEP 440 解析 `astrbot_version`，当前版本不满足时抛
   `PluginVersionUnsupportedError`。本项目声明 `>=4.16.0`，4.29.3 满足。
3. `_validate_importable_name` 要求 metadata `name` 是合法 Python 标识符（无路径分隔符、非关键字）。
   本项目 `astrbot_plugin_chat_plus_rebuild` 合法；目录名与 metadata name 不同不影响加载，因为
   `main.py` 全部使用包内相对导入。
4. 事件新增临时媒体生命周期 API（`track_temporary_local_file` / `untrack_temporary_local_file` /
   `cleanup_temporary_local_files`）。当前只输出媒体元信息，暂无影响；未来若把媒体交给异步回复
   或持久化队列，必须在事件结束前自行保留文件。

### 验证与边界

- `python -m pytest -q`：263 passed，216 subtests passed，6.78s（Python 3.14.2 / pytest 9.0.2）。
- `import astrbot` 成功且版本为 4.29.3；`import astrbot.api` 仍因缺少第三方依赖失败，实际缺项为
  `deprecated`、`sqlmodel`、`greenlet`、`apscheduler`、`loguru`、`opentelemetry`（`pydantic` 已装）。
- 本轮结论是“源码逐项核对 + 本地回归”，不是实机端到端验证；未安装依赖、未启动服务、未连接协议端。
- 改动仅限三份文档与 6 处版本注释/文档字符串，未改运行时代码；测试数字保持 263。

### 文件变更

- `API_COMPATIBILITY.md`：复核日期与参考版本改为 4.29.3，新增“2026-10-30 对 4.29.3 的增量核对”。
- `README.md`：历史章节标注为历史，末尾新增“AstrBot 4.29.3 兼容性复核（2026-10-30）”。
- `HANDOFF_MEMORY.md`：参考路径、接手摘要表与本记录同步到 AstrBot 4.29.3 / MaiBot 1.3.18。
- 代码注释：`component_normalizer.py`、`onebot_message_reconciler.py`、`timestamp_parser.py`、
  `group_chat/entry.py` 的版本标注补上 4.29.3；两个测试文件文档字符串同步。

## 2026-12-15 AstrBot 4.30.4 兼容修复

本轮只调整 OneBot 消息对齐。此前 raw 比对未复现适配器对 Markdown、表情和键盘的处理，
还把原始 plain 当作 text 合并。查询 @ 或文件失败时，即使剩余文字正确也可能对不上，
若包装链恰好为空，入口还会将本来能恢复的消息提前拦下。

### 唯一恢复入口

- `group_chat/entry.py` 只在摘要为空且读到空普通列表时尝试补槽，正文仍由
  `common/parsers/current_message_orchestrator.py` 调用同一 `recover_onebot_message_chain`。
- `common/parsers/onebot_adapter_slots.py` 只生成比对槽位，按原始连续类型分组。
  仅 text 合并并 strip，plain 逐段保留原文。markdown 先读 markdown，假值回退到 content，
  缺省空串也占一个 Plain。mface、inline_keyboard 未输出时只分隔文本。若包装链明确保留
  三种特殊原类型，按字段相同的原段匹配，失败后不更换规则重试。
- `common/parsers/component_normalizer.py` 在通用 plain/text 对象上保留显式空串。
  公开 Plain 导出不可用时，不能把空串与缺失、None、读取失败混为一谈。此差异曾导致
  单跑专项通过而全量失败，现有隔离进程也覆盖这一点。
- `common/parsers/onebot_message_reconciler.py` 负责平台和身份校验、段数上限、唯一对齐和补回。
  两侧在转换前各限 512 段。只补 At/File，保留包装对象及顺序。改文、语音转写错位、
  无解或多解均返回原链。补槽零 API，后续资料查询仍共享原预算。无法区分上游主动只删
  At/File 和适配器查询丢失，真实插件组合仍有这一限制。

### 运行边界

未改 `_conf_schema.json`、`metadata.yaml`、安装目录、处理器优先级或平台参考源码。
配置继续由 `load_plugin_config` 集中读取。首次按名加载的目录要求、重载前旧 Forward 键迁移、
空 @ 优先处理、顶层唤醒前缀包含空字符串时的空链风险，详见
[配置迁移与事件边界](API_COMPATIBILITY.md#配置迁移与事件边界)。这些行为均可能发生在插件代码接手前。
没有增加等待、主动回复、上下文、模型或发送功能。

### 复核证据

- Python 3.14.2 下全套 339/339 通过，158 个 Python 文件无写入编译通过，配置 JSON 有效。
  4.30.4 的 schema 默认值生成方法与插件读取结果一致，48 个叶子配置项。
- 临时隔离测试抽取 4.30.4 的事件注册、过滤、消息构造、适配器转换和数据目录方法，使用真实
  组件类与 Pydantic 2.13.4。用模拟 OneBot 响应验证两阶段入口、混合消息、引用、转发、入群、
  戳一戳和冲突身份、指令、空链及临时目录缓存写入。未导入完整运行时。
- 临时组合对照使用长度 1 至 4 的序列。候选有两种 text、两种 plain、两种 markdown、
  mface、inline_keyboard、At、File。只取含 At 或 File 的 6,430 组。用同一转换方法分别模拟
  查询成功和失败，核对失败后补槽的类型、顺序、文本、@ 目标和文件名与成功侧一致，且补槽期间
  没有额外查询。不比较未知昵称或缺失 URL。该批对照不计入单元测试总数，也未连接真实服务。

## 2026-12-16 会话历史分库与按需回看

以下两节保留当时快照。旧的超额追删公式和错误配置回退策略已于 2026-12-21 废止，当前规则见[接手摘要](#handoff)。

- 按 [AstrBot 会话说明](https://docs.astrbot.app/dev/star/guides/ai/conversations.html)
  使用 `event.unified_msg_origin`。仅分割前两个冒号校验平台、消息类型和会话段。群聊要求
  `GroupMessage`，私聊显式存储接口要求 `FriendMessage`。平台隔离设置引起的 UMO 改变会形成新文件。
  同一 UMO 下切换模型对话 `cid` 不另建文件。UMO 无效则跳过历史，不猜测群号或账号。
- 优先 `StarTools.get_data_dir("astrbot_plugin_chat_plus_rebuild")`。仅在缺少该 API 时
  使用公开插件数据根目录加插件名。通过 `pathlib.Path` 生成相对结构
  `full_history/{group,private}/<sha256(UTF-8 UMO)>.sqlite3`。文件名作摘要，正文未加密。
  旧 `message_cache.json` 没有可靠的平台会话归属，不自动迁移、不修改、不删除。
- 群聊在同一事件循环内按 UMO 加锁串行解析和提交。SQLite 写事务先核验会话和版本，
  检查 `last_seq` 与 `retained`。仅对新投递且 `trim_count > 0`，已满时清理
  `max(trim_count, retained + 1 - max_messages)` 条，
  只删最早序号，每次 SQL 最多处理 1024 条。只有块内记录全空才移除块头。新消息插入失败时
  连同清理和计数一起回滚。可复用的数据库页不一定立即归还文件系统。上限单位为条。
- 每条立即提交。改变 `messages_per_group` 时下一条开启新块，已有块和消息地址保持稳定。
  通过 `CacheMessageRepository.list_block_headers` 先取目录，不读取正文。传本页第一块的
  `start_sequence` 作为 `before` 向前翻。`find_block` 和 `find_message` 按索引定位。
  示例见 [README](TECHNICAL_REFERENCE.md#按需回看)。每次查询都指定作用域和完整 UMO。
- 只收集实际到达本插件、通过准入并有可解析内容的群聊入站事件。媒体仅保存解析后的元信息。
  不自动回填上游拦截的消息或机器人发言，不读取整库拼提示词，不触发模型或回复。
- 群聊历史写入完整解析文本 `result.text`。回复入口确认事件、UMO 和群号都匹配后复用解析结果，
  通过守卫后将本条文本原样交给 `GroupChatReplyInput.ai_visible_text`。回复路径仍停在
  `run_group_chat_reply` 骨架。历史定位字段及其写入时机见 [接口说明](API_COMPATIBILITY.md#会话历史与回复入口)。
- 同日修正了过早接通的私聊流程。移除私聊接收器、事件订阅和收集开关，指令预扫描也仅限群聊。
  私聊只保留存储功能模块，调用方显式传入已组装文本。后续先推进群聊，再独立确定私聊标签和挂载。

## 2026-12-16 历史保留策略与并发修复

以下记录中的清理和配置回退规则仅适用于当时版本，现行规则见[配置与升级](TECHNICAL_REFERENCE.md#配置与升级)。

- 调整两套默认值，不改合法旧值。统一读取器先纠正上限，再使用生效值检查清理量。
  例如 `0 / 501` 警告两次后按 `500 / 1`，`0 / 0` 仅警告上限并按 `500 / 0` 继续追加。
  清理量 0 时不检查是否需要淘汰，仍核对文件归属与计数。无后台清理，改回正数、调低上限后
  只有下一次非重复写入才会清理积压。面板已提示磁盘耗尽及大量清理风险。
- 整数解析和范围校验分开。`validate_history_candidate` 检查完整的两字段对象，失败抛出
  `ValueError`，供未来 Web UI 在覆盖前拒绝无效数据。当前无 Web UI 路由、配置文件副本或写回。
- 对照 4.30.4 的 `event_bus.py` 和 aiocqhttp，普通群号与 `发送者ID_群号` 两种形态都可接受。
  其他平台保留原会话段。已绑定群号不得更换，无法核对时跳过写入和清理。旧版 SQLite v1
  首次写入时检查行数和序号后安装计数触发器。后续按独立计数、端点和删除行数核验。
- 投递索引仅覆盖同库、同机器人、同发送者、同原生消息 ID 的现存记录。清理时外键级联移除索引。
  旧记录无可靠归属字段，不追溯登记。无有效 ID 时保留重复正文。同事件回调共用一次收集状态。
- 同一循环内按进入会话锁的顺序处理。任务取消会先等线程完成再传播，防止后续消息越过未完成的写入。
  SQLite 独占写锁将同库读锁等待移至策略检查前。只对开始事务时的锁冲突有限重试，
  不重放提交故障。超时记录警告并跳过，未实现持久重试队列或多进程到达排序。
- 实例内刷新会撤销旧版本。工作线程在最终检查发现失效时回滚全部清理与追加，
  群聊复核最新准入后最多重试一次。已进入最终提交阶段的操作按原策略完成。
  `terminate` 关闭接收器并等待工作线程，旧实例尚在排队或解析的事件不会继续写入。
- 独立于单元测试，6 个会话预填 47 条后并发接收 210 条，逐一核对保留序号、投递索引、
  文件归属、SQLite 完整性和外键。8 线程竞争同库写 100 条，序号连续，按 12 / 5 保留第 91～100 条。
  实际读锁等待期间切换为零清理后，新旧两条均保留。均为本地临时库和合成事件。
