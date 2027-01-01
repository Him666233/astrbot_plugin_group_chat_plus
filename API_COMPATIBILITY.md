# 公开 API 与多层兜底约定

**2027-01-01 参考资料更新**　接手先看 [AI 工作约定](AGENTS.md) 和 [当前交接](HANDOFF_MEMORY.md#handoff)。
[完整计划](PLAN.md) 说明产品目标，[分步实施计划](docs/IMPLEMENTATION_PLAN.md) 说明模块依赖，
[工程规范](docs/ENGINEERING.md) 说明通用降级、日志和发布验证。下文按证据分区。

- [桌面版与维护版对照](#desktop-4305)区分 Core、Desktop 和两条插件版本线的证据。
- [当前接口边界](#当前接口边界) 到 [回归定位与升级复核](#回归定位与升级复核) 记录当前源码。
- [历史块与只读校验](#历史块与只读校验) 区分已有纯函数、仓储证据和后续接线。参见[历史块说明](docs/HISTORY_BLOCKS.md)及[分块与校验图](docs/history-blocks.svg)。
- [群聊被动回复兼容设计](#群聊被动回复兼容设计) 区分 2.0.0-beta-1 的接线、两个版本的隔离验证和后续能力。操作见[群聊基础回复](docs/BASIC_REPLY.md)。
- [媒体与工作区兼容设计](#媒体与工作区兼容设计) 核对附件来源、图文顺序、受限目录、沙盒和协议交付。施工与回放见 [资源专项](docs/MEDIA_RESOURCES.md)。
- 末尾按日期保留旧版本复核结果。实现状态以当前工作区、当前交接和对应测试为准。

## 4.30.5 升级复核

当前候选包为 [2.0.0-beta-1](docs/RELEASE_2_0_TEST.md#交付包与回退)。首次适配、图标调整和手册勘误都归入这一版。宿主内部比较版本时会归一化，插件界面、文件名和更新日志保留元数据原文。

**2026-12-28 · 首次适配复验**　当时核对的源码为 `Reference materials/AstrBot-4.30.5`。`astrbot/__init__.py` 和 `pyproject.toml` 均标识 4.30.5，要求 Python 3.12 或更高版本。对照 [4.30.5 官方发行说明](https://github.com/AstrBotDevs/AstrBot/releases/tag/v4.30.5) 与[上一版源码](https://github.com/AstrBotDevs/AstrBot/tree/v4.30.4)，分别在两套框架上安装同一构建并复验。旧版源码仅用于隔离测试。

| 核查项 | 兼容决策与证据 |
|---|---|
| Core 版本 | 4.30.5 新增[公开查询](https://docs.astrbot.app/dev/star/plugin-new.html#获取当前-astrbot-版本)。[统一版本入口](common/platform/host_version.py)先读 `astrbot.api.util.get_astrbot_version()`，旧版缺少函数时才取根包版本。公开返回异常、不合法或未核验的版本均不开启内部适配 |
| 最终响应 | 旧包在 4.30.5 返回空委托，平台插件收不到最终响应。两版的 `MainAgentHooks.on_llm_response` 接线相同，恢复派发一次。响应可被修改或终止，已开始的派发不重放。原始事件仍只交付一个标准结果 |
| 工具身份与权限 | 旧包在 4.30.5 会拒绝进入所属插件的作用域。已核对 `plugin_scope` 的设置与恢复。4.30.5 会把后台任务标记复制到权限包装器，4.30.4 还须核对原对象。两版都只执行包装后的 `call`，禁止后台任务和权限不足的查询 |
| 工具协议 | 保留宿主转换出的逐工具 `extra_content` 和独立调用 ID。用两个工具、单独的第二项签名、思考开关两种响应验证，不拼接不同请求的结果。平台默认 Agent 的压缩与重查行为不接入本插件的独立上下文 |
| OneBot | [真实转换器试验](tests/astrbot_compat_onebot.py)模拟成员查询失败。4.30.5 仍产生有效 At，沿用其对象，不复活上游删掉的点名。4.30.4 的 At 缺失时按原规则复核。两版均只产生一次有效点名，不增加查询 |
| 版本与升级 | `metadata.yaml` 使用带引号的 `2.0.0-beta-1`。按 PEP 440 比较时等于 `2.0.0b1`，处于 `2.0.0a1` 与 `2.0.0` 之间。大小写变化不代表升级。安装名和作者保持不变。两版宿主均已完成[全新安装](tests/astrbot_compat_package.py)与[手动替换内部包](tests/astrbot_compat_upgrade.py)的隔离验证 |

宿主版本范围 `>=4.30.4,<5` 用于安装前检查。只有表中两版经过本地复验。其余允许加载的版本维持标准消息出口，跳过未核验的内部响应派发和插件身份切换。外部模型、真实协议端及桌面部署须另测。详见[验证范围](docs/RELEASE_2_0_TEST.md#first-test)。
其中 4.30.4 是向后兼容对照，当前 Core 源码基线为 4.30.5。两版均要求 Python ≥ 3.12。原适配基线为 4.27.3，4.27.5、4.28.2、4.29.3 及历次 4.30.4 验证记录按原日期保留。

群聊原有采集路径独立保留。指定群可开启接管，单条事件经 `GroupChatReplyInput` 和 `run_group_chat_reply` 进入串行队列。
只有同时启用回复、身份和新写入可验证且本地放行时才使用模型。公开文字交回原事件，发送后确认 AI 大块并尝试同步平台。
完整项目交接见 [HANDOFF_MEMORY.md](HANDOFF_MEMORY.md#handoff)，快速入口见 [README.md](README.md)。

<a id="desktop-4305"></a>

## 桌面版与维护版对照

**2027-01-01 · 源码核对。** 本机新增 `Reference materials/AstrBot-desktop-4.30.5/`。对照[官方 Desktop v4.30.5 发布记录](https://github.com/AstrBotDevs/AstrBot-desktop/releases/tag/v4.30.5)，该发行版采用上游 AstrBot `v4.30.5`。[当前候选包 2.0.0-beta-1](docs/RELEASE_2_0_TEST.md#交付包与回退)的 180 个 Python 运行文件与当时核对桌面源码时一致。暂未发现需要单独适配或另打桌面专用包的接口差异。Windows 安装版和便携版都尚未实机验证。

| 问题 | 源码依据与结论 |
|---|---|
| 到底运行哪一版 | Desktop 内的 `package.json`、`src-tauri/tauri.conf.json` 在该快照仍写 4.30.4。构建工作流 `.github/workflows/build-desktop-tauri.yml` 会同步版本，`scripts/backend/build-backend.mjs` 分别记录 `desktopVersion` 与 `coreVersion`。插件按[运行中 Core](common/platform/host_version.py)选择兼容逻辑 |
| 谁加载插件 | Desktop 的 `scripts/prepare-resources/context.mjs` 默认选择 CPython 3.12.12。构建脚本复制上游 `astrbot/`、`main.py` 和依赖清单，`scripts/backend/templates/launch_backend.py` 运行上游入口。插件加载、事件、工具和发送仍由 Core 负责 |
| 数据写在哪里 | Desktop 的 `src-tauri/src/launch_plan.rs` 和 Core 的 `astrbot/core/utils/astrbot_path.py` 优先采用非空 `ASTRBOT_ROOT`，打包桌面端默认使用用户目录下的 `.astrbot`。插件调用 [StarTools.get_data_dir](common/storage/cache_ledger_path.py) 取得实际目录，在其下区分 `full_history` 与 `ai_history` |
| 为什么在 ChatUI 看不到接管 | Core 的 `astrbot/core/platform/sources/webchat/webchat_adapter.py` 将内置聊天标为 `FRIEND_MESSAGE`。[插件入口](main.py)只订阅群消息。验证接管应使用获准的群聊适配器，操作边界见[工程规范](docs/ENGINEERING.md#3-部署与平台验收) |

**区分两条插件版本线。** 参考目录中的 [Chat Plus 1.0 维护版](HANDOFF_MEMORY.md#chat-plus-maintenance) 自 `V1.2.4` 起要求 Core ≥ 4.30.5。它的配置路径、Web 端口与依赖处理可供排查部署问题时对照。其托管后端验证不计入 2.0 的桌面验收，也不改变 2.0 的宿主版本声明。

## 依据与优先级

接口依据包括参考源码随附的官方开发文档与此前读取的 OneBot 官方公开 API 文档：

- [AstrBot 会话与对话](https://docs.astrbot.app/dev/star/guides/ai/conversations.html) 区分
  `event.unified_msg_origin`（UMO，消息来源）与 `cid`（同一来源下的模型对话）。
- [AstrBot 处理消息事件](https://docs.astrbot.app/dev/star/guides/listen-message-event.html) 说明
  `AstrMessageEvent`、`message_obj.message`、`message_obj.raw_message` 与隔离对话对会话标识的影响。
- [AstrBot 插件存储](https://docs.astrbot.app/dev/star/guides/storage.html) 规定大文件放在
  `data/plugin_data/{plugin_name}/` 下。实际目录通过公开 API 获取。
- [AstrBot 发送消息](https://docs.astrbot.app/dev/star/guides/send-message.html)：公开组件导入入口
  `astrbot.api.message_components`。
- [AstrBot 杂项](https://docs.astrbot.app/dev/star/guides/other.html)：QQ 协议端的
  `event.bot.api.call_action`，以及 NapCat/Lagrange 官方协议端文档入口。
- [OneBot v11 公开 API](https://github.com/botuniverse/onebot-11/blob/master/api/public.md)：
  `get_msg`、`get_forward_msg`、`get_group_member_info`、`get_stranger_info`、`get_group_info`
  和 `get_login_info` 的参数与响应。

会话、事件和存储已对照在线官方指南，并以 4.30.5 随附的
`docs/zh/dev/star/guides/`、公开导出和源码确认该版本行为。在线站点可能随最新版变化。
OneBot 公开协议文档沿用 2026-09-08 的查阅记录，实际 action 调用方式另与 4.30.5
随附指南和适配器核对。

选用接口时按下列顺序核实其契约。官方指南明确展示的接口 -> 公开导出类型的方法/字段 -> 平台公开协议 API ->
已隔离的兼容来源。只有公开能力确实缺失或语义不足时，才保留必要的内部字段；不得为了新增
能力随意导入 `astrbot.core.*`。文档示例中用于 `isinstance` 的内部适配器类不是必需依赖，
本项目不复制这种类型耦合，而是检查公开能力并保留对象/字典回退。

## 当前接口边界

| 用途 | 主路径 | 保留的备用路径/限制 |
| --- | --- | --- |
| 插件、事件、配置和组件类型 | `astrbot.api`、`.event`、`.star`、`.message_components` | 组件逐类加载；单类缺失/非类型导出不影响其他类，仍可解析通用对象与字典 |
| 读取消息正文 | `event.get_messages()` | getter 缺失/异常/返回 None 后读 `message_obj.message`，再读纯文本方法及字段；成功返回空链是明确结果 |
| 平台查询入口 | `event.bot.api.call_action` | 入口不可读或缺失时退到 `bot.call_action`；不因一次网络失败偷偷换入口重发 |
| 查询引用 | `get_msg(message_id=<整数>)` | 保留字符串及 `id` 兼容变体，包括负整数消息 ID；每次实际尝试都消耗共享额度 |
| 查询转发 | `get_forward_msg(id=<字符串>)` | 保留 `message_id` 等变体及 `get_msg` 单节点备用；不删除历史兼容路径 |
| raw 补充 | 官方公开的 `message_obj.raw_message` | raw 的 OneBot 字段属于平台协议，需核对平台/身份/来源；不是跨平台通用结构 |
| 禁止默认 LLM | 公开导出 `AstrMessageEvent.should_call_llm(True)` | 指南未单列该方法，4.30.5 和 4.30.4 仍以 True 禁止默认请求；方法失效才写内部 `call_llm=True` |
| 判断其他处理器已发送 | 内部 `_has_send_oper` | 当前无等价公开 getter。读取异常时跳过群聊回复，不影响历史收集 |
| 会话历史归属 | `event.unified_msg_origin` | 缺失、不可读或与入口类型不符时跳过历史，不猜测群号、用户 ID 或默认会话 |
| 事件订阅范围 | `filter.EventMessageType.GROUP_MESSAGE` | 三个消息处理器只接群聊。全局 `after_message_sent` 只查找同一对象上已有的待交付动作，不给私聊创建状态 |
| 模型及人格 | `Context.llm_generate`、`get_current_chat_provider_id`、`persona_manager` | UMO 实时解析，失败不使用全局默认人格替代 |
| 最终交付 | `event.plain_result` 与 `ResultContentType.LLM_RESULT` | 一次性提交，继续装饰与发送。无回执不能补发 |
| 插件数据目录 | `astrbot.api.star.StarTools.get_data_dir(插件名)` | 缺少该入口才使用 `astrbot.api.util.get_astrbot_plugin_data_path()` 拼接插件名。运行时目录不可写不会切换位置 |

`stop_event()` 在本插件的活跃处理器结束前阻止之后的普通处理器，不能追溯取消前置权限检查、等待器或已启动的工作。
接管群的非中心事件同时禁止默认模型并停止传播，中心事件只保留默认模型禁用标记，允许后续插件工作。
`is_stopped()/get_result()` 表示传播或结果状态。升级时单独复核 [事件控制](common/platform/event_control.py)、[中心校验](group_chat/focus_selector.py) 与采集入口。

这里的“公开”有不同证据强度：指南明确举例的入口优先；公开导出事件类型上的方法仍须核对
具体版本语义；平台 raw 字段服从 OneBot 协议，不能推广为所有适配器都具有相同结构。
`get_group_name` 等可选 getter 和通用对象字段属于能力探测，缺失时正常回退，不要求平台实现。
`self_id` 附加参数用于 AstrBot/协议端的多账号路由；它不在上述每个 OneBot action 的标准参数表中，
应作为适配器路由扩展保留，不能声称所有 OneBot 实现都会接受它。

`_has_send_oper` 缺失时按 False 处理，读取或布尔转换抛错时才按“已发送”跳过回复。
`should_call_llm(True)` 读取或调用失败后才尝试 `call_llm=True`；两条路径均失败时，本插件仍会退出
当前空消息处理，但不能保证 AstrBot 后续默认 LLM 已被禁止。这是尽力控制的边界，不能写成绝对保证。

接管默认关闭。只有采集与接管白名单都允许、身份可确认、事件未被占用时才接管。`takeover.groups=[]` 不接管任何群。
唤醒、白名单、限流、前置过滤和更早的处理器仍然在先。显式 `ProviderRequest` 与默认模型开关相互独立。
接管后若平台主动回复或分段设置有冲突，本插件只保留采集并告警。接管范围之外继续遵从平台原流程。

当前消息/引用时间的优先级修复、OneBot At/File 恢复都使用公开载体中的数据，未调用私有
适配器转换函数。恢复只接受唯一对齐，STT 改类型、文字改写、同名附件歧义或超限时保留包装链。
上游主动移除的文件可能与适配器遗漏文件无法区分，旧版点名也有同样限制。4.30.5 缺少点名时保持包装链。

## 配置迁移与事件边界

- **加载和名称。** 常规扫描按实际安装目录导入，当前包名和 `metadata.yaml` 无需变更。
  `astrbot/core/star/context.py` 的 `Context.reload_star()` 在插件尚未注册时按名查找，
  `star_manager.py` 要求目录名和元数据名都等于传入的 `astrbot_plugin_chat_plus_rebuild`。
  已注册插件的重载走已有模块路径。配置文件名按安装目录决定，历史目录按元数据名决定。
- **旧配置。** 4.30.5 和 4.30.4 的 `AstrBotConfig.check_config_integrity` 会在插件初始化前按 schema
  补默认值并移除未声明的键。若仅有旧键，首次重载前应备份 `data/config/<插件目录名>_config.json`，
  将 `enable_forward_message_parsing` 和 `forward_max_nesting_depth` 的值分别迁入
  `group_chat.message_parsing.forward_message.enabled` 和同一对象的 `max_nesting_depth`。
  显式 `false` 与 `0` 均有效。已有新对象时沿用新值。旧键仅在传入时仍存在且新对象缺失时
  才由 `common/utils/config_reader.py` 兼容读取。没有在解析器中重读配置文件。
- **默认回看块数。** 按 [4.30.4 插件配置指南](https://docs.astrbot.app/dev/star/guides/plugin-config.html) 的整数与滑块格式，分别在 `group_chat`、`private_chat` 下声明 `default_history_blocks`。两侧各自默认 2，范围 0～20，步长 1。0 只关闭自动附带旧块。该字段独立于 `messages_per_group`、`history`、未来的判断时机和 AI 补查预算，群聊已按此读取。`ai_history.default_rounds` 独立控制往轮公开大块。私聊只保留预设与显式接口。
- **区分框架预处理和插件校验。** `astrbot/core/config/astrbot_config.py` 中的 `_config_schema_to_default_config` 递归生成默认值，`check_config_integrity` 会把缺键和 JSON `null` 补为默认值，整个模块类型不符时也可能恢复该组默认值。因此从配置文件传入的 `null` 可能先变成 2。插件只校验实际收到的值，关闭时请明确填写 0。
- **区分重新加载和实例内刷新。** `load_plugin_config(raw_config, *, previous=None)` 保留原调用方式。回看数缺键始终取 2。显式非法值只影响该侧，若调用方传入上次生效配置，才沿用同侧有效的 0～20 整数，否则取 0。两种回退均告警并提示字段、范围及实际采用值，不打印原始输入，不写回。当前 `main.py` 只在初始化时调用读取器，没有传 `previous`。面板保存触发插件重载，不能据此承诺跨实例沿用旧值。
- **面板和保存接口分开验证。** 本地 4.30.4 的 `dashboard/src/components/shared/ConfigItemRenderer.vue` 将 `integer`、`min`、`max` 传给 `ConfigNumberInput.vue`。具体约束见 [配置表单](_conf_schema.json)。数字框默认必填，`views/extension/useExtensionPage.js` 保存前执行表单校验。滑块还可能先把值限制在范围内。表单无法比较同一侧的清理量和阈值，插件另做关联校验。
- **直接调用 API 的限制。** `astrbot/dashboard/services/config_service.py` 的 `validate_config` 和 `try_cast` 可能把整数项的小数截断，或将 `null` 替换为类型初值。例如 `trim_count` 的 ±0.5 和 `null` 可能都成为 0。布尔和列表项提交裸数字会报类型错误，列表内部仍须插件校验。手改 JSON 走前述文件加载路径。已被宿主改写成合法值的输入无法还原，插件不绕开框架重读原文件。
- **统一入口。** 4.30.5 和 4.30.4 的 `AstrBotConfig` 继承 `dict`，优先使用映射自身。仅非映射包装器尝试取 `.config`。[普通字段](common/utils/config_fields.py)区分缺键、合法值与显式错误。分块大小、指令标记和转发预算只接受严格整数或十进制整数字符串，类型错误使用初值，范围错误取最近边界。显式刷新优先复用同字段有效旧值。指令标记限定 1～300 秒，初值 10 秒，防止过期标记长期积压。
- **准入错误。** [准入读取](common/utils/config_access.py)识别布尔、整数 0/1 和兼容字符串。无效总开关或群聊开关关闭对应入口。无效白名单、黑名单开关或启用中的无效黑名单暂停群聊，未启用的坏黑名单只告警。空数组仍合法。兼容单个非空字符串、列表中的整数及非空字符串 ID，拒绝裸数字、空白项及混合坏项。群聊三处回调复用同一开关，原先合法配置的采集范围不变。
- **事件到达。** `astrbot/builtin_stars/astrbot/main.py::handle_empty_mention` 排在本插件接管入口之后、低优先级出口之前。
  非接管群的单独 @ 或唤醒词仍可能进入平台等待逻辑。接管群对无顶层文字的事件不请求回复。
  更早启动的等待器仍可能消费或重投输入。只能收集实际到达插件的事件。
- **空链通知。** `waking_check/stage.py` 在唤醒前缀命中后可能读取 `messages[0]`。
  顶层 `wake_prefix` 含空字符串时，尚未唤醒的群聊空链可能在此触发 `IndexError`，
  此时插件收不到入群通知。默认 `["/"]` 不触发这个条件。请区分顶层设置与
  `provider_settings.wake_prefix`，插件不改写框架配置。

## 会话历史与回复入口

`main.py` 注册三个群聊入口和一个只认已有交付的发送后钩子。业务对象只在插件内部传递。

| 过滤器 | 优先级 | 回调及职责 |
| --- | --- | --- |
| `GROUP_MESSAGE` | `sys.maxsize` | `command_filter_handler` 预标记指令。在接管群内先采集再等待本条决定 |
| `GROUP_MESSAGE` | `sys.maxsize - 2` | `collect_group_history` 在可接收范围内解析并收集，已采集的对象直接复用 |
| `GROUP_MESSAGE` | `-sys.maxsize` | `on_group_message` 复核放行的中心，至多 `yield` 一次标准模型结果 |
| `after_message_sent` | `sys.maxsize` | `capture_public_reply` 仅确认同一原事件及同一结果中的公开文字 |

- 群聊在平台资料查询前检查用户黑名单。采集范围内解析出正文或可信加入通知后，`_collect_once` 再核实身份，建立接收依据后调用 `_save_current` 尝试入库。
  不等待回复守卫、评分或模型选择。普通闲聊、指令和其他处理器已回应的消息同样留档。现有黑名单会阻止采集，拆分权限待另议。
  按事件对象身份传递指令标记和收集结果，复用时须同时核对完整 UMO、群号、发送者、机器人和可用的原生消息 ID。
  同一事件已进入收集后，写入期间取消回调也不会让后续回调重复收集。
  写入失败不影响原有解析，禁止据此进入新模型轮。私聊未注册消息入口，不构造接收器。
- 01.1 通过 `EventState.collection` 携带同次解析的只读 `CollectedMessage`。`GroupChatReplyInput` 增加有默认值的 `history_status` 和 `history_receipt`，取值见[写入结果](TECHNICAL_REFERENCE.md#本条消息的写入结果)。直接调用仍可省略，公共 `MessagePipelineResult` 和私聊显式收集接口不变。没有跨消息队列。
  OneBot 同时保留包装与 raw 已核验的账号证据，普通 getter 缺失时可用已核实的机器人 ID。成员加入事实重新同步核验，不保留对 event 的强引用。收集后身份变更则放弃旧解析和回执并独立解析，打包瞬间再变化则拒绝该次派发。复核不调用平台 API。
  `state.collected` 在 `finally` 内设置，只表明收集流程已经走过。工作线程可能提交后才传播取消，缺回执不能推定未写入。
- 群聊事务提交后，`group_chat/cache_capture.py` 通过 `event.set_extra` 写入
  `_chat_plus_history_block_id` 和 `_chat_plus_history_message_id`。已登记的重复投递返回原地址，
  追加 `_chat_plus_history_duplicate=True`。兼容字段 `_chat_plus_message_cache_block`
  只在新消息填入小块最后一个位置时设置。观测字段写入失败不会重放事务。
- 继续使用 4.30.5 和 4.30.4 的公开日志代理 `astrbot.api.logger`。普通档保留关键节点、故障和恢复摘要，详细档由 `runtime.debug_log` 控制，以 INFO 输出。两档都禁用 DEBUG。最终异常用 ERROR 记录类型和位置，避免附加第三方原始异常链。日志和 extra 仅作观测。面板显示没有实机验证。
- `private_chat/cache_capture.py` 只接受已组装的私聊文本和元数据。标签和拼装顺序留待私聊独立设计。
  显式调用按私聊 UMO 排队，当前没有私聊事件入口。群聊和私聊的 `bot_id` 参与有效原生投递去重。
  相同 UMO 的多个机器人仍共用同一历史文件，现有消息表没有逐条的机器人账号和人格列。
  不得用去重索引、当前账号或当前人格推断旧消息的读取权限。
- 依据 `MessageSession.from_str` 的格式，只拆分 UMO 前两个冒号以校验平台、类型、会话段。
  直接保留完整字符串。群聊要求 `GroupMessage`，私聊存储接口要求 `FriendMessage`。
  遵循平台实例和 `unique_session` 产生的分区，同一 UMO 下切换模型对话 `cid` 不分文件。
  `group_chat/history_origin.py` 交叉核对公开 getter、封装消息与可用的 OneBot 原始字段。
  针对 4.30.5 和 4.30.4 的 `aiocqhttp`，普通会话须匹配群号，隔离会话须匹配 `发送者ID_群号`，
  原始包装的 `session_id` 允许仍为群号。其他适配器保留复合会话段。无法核实群号时不写入。
  文件首次接收已核实的群号时建立绑定，之后来源缺失或不一致会在清理前被拒绝。
- `load_plugin_config` 一次加载各模块的 `messages_per_group`、`history` 和 `default_history_blocks`。
  缺键分别补默认值。历史阈值范围为 1 至 2⁵³−1，保证面板 JavaScript 安全整数精度。清理量为 0 到该侧阈值。两者缺省为 500 和 1。
  若插件收到损坏的历史分区或任一显式非法字段，该侧清理量设为 0，只追加。无法核定阈值时，诊断值取同侧有效旧阈值或 500。不得从旧策略恢复正数清理量。
  `main.py` 在读取前注册 `astrbot.api.logger`，通过 `log_always` 发出字段级 `warning`，不改平台配置。
  2026-12-16 曾隔离核对 4.30.4 的默认值生成逻辑、当时的 52 个字段和 UMO 样本。新增回看项的验证见[当前验证状态](HANDOFF_MEMORY.md#当前验证状态)。
- `common/utils/config_integer.py` 接受整数或十进制整数字符串，拒绝布尔值和小数。
  `validate_history_candidate` 仅接受含上述两个历史字段的完整映射，成功返回不可变的
  `MessageHistoryConfig`，失败抛出 `ValueError`。供未来外部 Web UI 在覆盖前检查，当前无读写和路由接入。
  新增的 [validate_default_history_blocks](common/utils/history_block_config.py) 独立校验单个值，复用上述整数解析，拒绝越界，不夹到上限或截断小数。
- 使用官方插件数据根目录，`pathlib.Path` 逐段拼接 `full_history` 和 `group` 或 `private`。
  文件名为完整 UMO 的 UTF-8 SHA-256 十六进制摘要加 `.sqlite3`。每次访问核验库内版本、
  类型和 UMO。归属冲突或文件损坏时不覆盖。旧 `message_cache.json` 无法可靠还原 UMO，原样保留。
- 同一事件循环内按作用域和 UMO 排队。群聊在解析前加锁，通过 `capture_locked` 提交，
  私聊显式调用由 `capture` 加锁。`HistoryWrites` 用 `loop.run_in_executor` 执行磁盘操作，
  用 `asyncio.shield` 等待底层工作实际完成后传播取消。不同进程依赖 SQLite 串行写入，不保证跨进程到达顺序。
- 4.30.5 和 4.30.4 的 `dashboard/services/config_service.py` 保存后触发插件重载，`core/star/star_manager.py`
  在卸载阶段等待 `terminate`。插件只实现生命周期回调，停收并等待已提交的工作线程结束。
  旧实例排队或仍在解析的消息不再写入。实例内 `update_config` 另有版本检查，等锁后和最终提交前
  检测到策略失效会回滚。仅对确认撤销的群聊操作重新校验准入，按新策略至多重试一次。
  已通过最后检查并进入提交阶段的操作按原策略完成。
- 存储只用 Python 标准库。`BEGIN EXCLUSIVE` 将同库读锁等待移至策略检查前。仅获取写锁时对
  `SQLITE_BUSY` 或 `SQLITE_LOCKED` 有限重试，默认总等待约 10 秒。超时会警告并跳过该次保存，
  不重放已进入提交的事务。存储异常保留原有解析，接管消息不据此启动模型。
- 旧 v1 库第一次写入时用 `COUNT(*)` 核对行数。之后由触发器维护独立行数，写事务核对计数、
  主键首尾及块边界。先按本库机器人、发送者、原生消息 ID 检查重复，再按写入序号清理最早的连续记录。
  空白、0、占位和异常类型的消息 ID 不参与去重。旧数据缺少完整去重键，不补建历史投递映射。
  [逐批清理](common/storage/history_retention.py)只在真正新增前且现存条数达到阈值时删除最早的 `trim_count` 条。降低阈值或恢复清理均不追删，清 1 条时已有积压总量不变，清 0 条时只追加。
  首次删除前用主键范围核对本批待删记录的原块和序号容量。原块缺失或越界时回滚，防止后续新消息覆盖损坏记录。仅访问本批消息的 `seq` 与 `block_start`。
  清理、写入、计数和去重映射共同提交或回滚，容量检查不读取正文。成功回执的 `removed_count` 为本次实际删除量，确认重复时为 0。成功清理仅在详细 INFO 中显示阈值、配置批量和删除数。
  `list_block_headers` 分页只查目录和有效编号边界，`find_block` 或 `find_message` 才读取所需内容。
  未安装 AstrBot 的离线测试可以使用相对目录，线上数据目录错误不会触发离线回退。

## 历史块与只读校验

**01.2 提供可独立调用的数据结构与纯函数。** 校验只比较传入的证据和实际内容，不访问平台、数据库或模型，不分配入队序号，不写日志或修复数据。群聊和私聊共用校验规则。本次保留事件订阅、私聊显式接口和 SQLite 表结构，扩展了可选回执与接收依据。无跨事件缓存。

| 能力 | 输入与约束 | 失败边界 |
|---|---|---|
| [群聊转换](group_chat/memory_message.py) | `group_memory_message(collection, *, received_at=None, arrival_sequence=None)` 复核同次采集，优先取接收依据中的时间和顺序，旧调用方仍需显式传两者，原样复用解析正文。接收时间、本地到达序、库序号和平台 ID 各有用途 | 解析未完成、正文为空、身份冲突等抛出 `ValueError`。不靠读取 event 或历史补齐，后续调用方只放弃不可信的跨事件保留 |
| [来源与消息](common/models/memory_message.py) | `MemorySource` 核对类型、完整 UMO 和机器人账号。群聊须有群号，私聊禁止带群号。`MemoryMessage` 校验时间、正整数到达序、正文、写入状态与回执 | 公共 [HistoryStatus](common/models/cache_message.py) 保留原有五态。仅 `written`、`duplicate` 有地址，其他状态不能按相邻记录补号 |
| [地址](common/utils/history_address_validation.py)与[原块](common/models/memory_block.py) | `history_position` 要求规范的 ASCII 十进制编号 1～200，不接受前导零。`MemoryBlockKey` 保留来源、原块 ID、原起点、建块时容量。`MemoryMessageBlock` 保持原顺序，允许空块供检查 | 拒绝无效回执或结构。不预排序、补位或合并，实际位置还需和原容量核对 |
| [位置校验值](common/utils/memory_slot.py) | `memory_slot` 只登记原始 `written` 消息，核对来源、块号、容量、末位标记及 `sequence = start_sequence + position - 1`。将会话与账号、原块信息、库序号与位置、发送者、平台消息 ID、接收时间和正文绑定为 16 字节校验值 | 重复投递可能有新的展示文本，不得当成旧正文登记。校验值只用于比对意外替换，不提供身份、权限或持久化真实性保证，不输出到日志 |
| [独立目录](common/models/memory_block_index.py) | `MemoryBlockIndex` 保存原块身份、已收末位、保留首位和独立的位置凭据，不复制正文。保留首位等于已收末位加一表示整块已清理，`None` 表示未知 | 不能从待查正文重建一份目录再自证完整。未到达的尾部不参与缺失判断，缺少可信范围或完整凭据时不能判为正常 |

[单块检查](common/utils/memory_block_validation.py) `check_memory_block` 接收独立核实的调用方来源、目录和实际副本，返回 `BlockCheck`。当前块与旧块执行相同规则。

- `ok` 表示传入证据一致。`unknown` 表示目录、保留范围或凭据不足。`trimmed` 表示整块已清理，即使还有旧副本也不能恢复。
- `missing_block`、`empty_block`、`missing_slots` 分别标出缺块、空壳和局部缺失，并给出缺少的原位置。只有仍应保留的位置才参与比较。
- `wrong_source`、`wrong_block`、`invalid_address`、`unexpected_slot`、`out_of_order`、`content_mismatch` 分别指出来源、块身份、回执地址、额外位置、顺序或重复、内容校验值冲突。不得将这些冲突当成普通缺行直接补齐。

[批量目录检查](common/utils/memory_directory.py) `check_memory_directory` 按原始起点与已收末位检查重叠和顺序。允许明确选取不连续的块，不推断间隔。目录缺失与明确选择零块分开处理。重复块号、乱序、范围重叠，或同一快照中旧块仍有记录而新块已被清理头部时，返回 `invalid_directory`。目录或块头来源不符、实际块重复、多出或互换时整批拒绝。缺块仍按原 ID 对齐后续结果，不能拿下一块顶替。

**2026-12-24 接收与存储契约。** 以本机 4.30.4 的消息事件、会话、配置和存储指南及 `astr_message_event.py`、`star_tools.py` 核对。仍取完整 UMO、独立群号和账号，未改变框架导入、平台权限和历史目录。

- [公共接收依据](common/models/reception.py) 和 [校验函数](common/utils/reception.py) 不持有 event 或正文。群聊收集器在异步解析前固定本地到达序与解析代次，返回后再验身份。解析期间换账号则放弃该次结果，即使低优先级入口前又切回也不能继承。接收代次仅在当前接收器内有效，不能当成库版本或多进程排序。
- `CollectedMessage.reception`、`GroupChatReplyInput.reception` 为可选关键字参数。缺少接收依据仍保留原解析与历史路径。若发现接收依据与交接内容冲突，拒绝当前派发，不影响已提交历史。正常路径不从 extra 取回凭据。接收依据不等于原始消息真实性保证，也不产生回复资格。
- [HistoryReceipt](common/models/cache_message.py) 增加仅限关键字的 `evidence`，缺省为 `None`，不参与原回执相等性、哈希和 repr。完整序列化结构因此增加字段，不能整包写入日志或平台 extra。比较进度请显式核对 [HistoryEvidence](common/models/history_evidence.py)，不要比较两份回执是否相等。
- [原生投递查重](common/storage/history_delivery.py)以当前库命中的投递键为准。原消息或块头缺失时抛出 `HistoryDeliveryConflict`，不会进入容量清理。提交前交叉核对目标行的发送者、原生 ID 与索引。新增必须保留原值，重投按既有规则忽略 ID 首尾空白。冲突回滚后群聊记 `failed`，私聊显式接口返回 `None`。
- [HistoryWriteAttempt](common/storage/history_write_attempt.py) 仅在本次提交期间使用。同步调用 `CacheMessageRepository.append` 可省略关键字 `attempt`。公共收集每次提交都传入独立对象。自定义仓储或测试替身应透传此参数和原回执，自行实现时须核对本次身份，提交成功后调用 `attempt.confirm(receipt)` 并返回同一对象。旧格式无范围证据且已确认的单条回执仍可用。未登记、返回其他对象或不接受新参数时，收集端不采信地址，也不会去掉参数重试。
- 群聊首次绑定前再核对同一次提交，成功后由 `observe_receipt` 写入观测字段。缺确认或回执错配时保留解析和 `unknown`。已确认提交后收到策略撤销异常也不重写。单次提交对象不保存正文，不写入 event、日志、历史表或回复输入。未增加私聊订阅或配置。
- [同事务核对](common/storage/history_evidence.py) 覆盖新增和重投。提交失败不交付，交付后回执不可靠时保留未知状态，不重放。记录原块身份、容量、已收及保留位置，库内首尾和实际数量。仅有可靠投递索引时给出该条账号，无账号证据时保持空值。当前文件来源不能证明所有旧记录归属。
- `CacheMessageRepository.find_evidence(scope, conversation_id, block_id, message_id)` 只在单个只读事务内查询目标块索引、相邻位置、计数与该条投递属性。无可用地址或旧库无独立计数保护时返回 `None`，不建表。已识别的数据矛盾拒绝交付。进度元组只反映同库正常追加/清理，不是永久版本号。详见[字段与限制](docs/HISTORY_BLOCKS.md#storage-evidence)。

群私独立的通用异常策略仍是计划。当前单条入口在首次评分前用 [reply_history](common/storage/reply_history.py) 核实原地址，必要时只恢复内存并复验。放行后另取可见背景和最近确认的 AI 轮。跨消息常驻缓存、数据库升级和私聊监听均须另行确认。

## 入口读取与来源隔离

`common/parsers/event_message_reader.py::extract_event_message_content` 的顺序是：

1. 读取并调用 `event.get_messages()`。任何非 None 返回值都作为结果，包括 `[]`；只有方法缺失、
   不可调用、属性读取异常、调用异常或返回 None 才进入下一来源。
2. 读取 `event.message_obj.message`。非空链直接返回；空链继续文本备用。容器的布尔判断若抛错，
   读取器仍返回该容器，后续入口守卫或解析器各自处理，不在读取器里猜测它的内容。
3. 调用 `get_message_str()`。成功返回的空文本也是结果，不再复活低优先级文本字段；方法不可用
   或抛错才继续读取字段。
4. 依次读取 `event.message_str`、`message_obj.message_str`，接受字符串，包括空字符串。
   来源均不可读时返回空字符串。

指令检测、群聊空消息守卫和正文适配层共用这个读取器，但用途不同：空消息守卫先尝试纯文本摘要，
已有可靠文本即可判为非空；摘要为空才检查链。读取器没有把包装链与 raw 拼起来。
只有空的普通 list 才会在空消息守卫尝试 At/File 恢复；消息链布尔状态仍不可读时守卫按空/未知停止。
所以“getter 空链不读旧包装链”不等于“禁止所有原始槽位恢复”，两者是不同层的明确规则。

`extract_event_raw_message_content` 供 Forward 读取候选，接受 raw 本身的列表/字符串，或字典里
明确的 `message/content/chain/messages` 字段。缺少可识别来源或来源不可读时返回 None，
明确提供的空列表/空字符串原样保留；这个 None 用独立哨兵与
“调用方还没读取”区分，避免薄适配已读取缺失 raw 后，编排器为 Forward 再读一次。
At/File 恢复、时间和通知校验也有各自的受限 raw 读取，因此不能概括成“整条消息 raw 只读一次”。

`get_messages()` 返回的是 AstrBot 预处理后交给插件的组件链。它可能已经包含本地媒体路径或 STT
转换后的 Plain，并不等于未经处理的 OneBot 原始消息。所有解析只修改工作链副本；原组件、raw 和
`message_str` 保持原样。恢复出来的 At/File 字典仍由公共组件解析器处理，不新增第二套资料查询。

## At/File 丢槽恢复

`onebot_message_reconciler.py::recover_onebot_message_chain` 不调用平台 API。仅在已核验的 4.30.4 上允许补回缺失 At。4.30.5、未知或预发行版本出现原始 At 数量大于包装链的情况时，整条保留现有链。未丢失点名时仍可独立恢复缺少的文件元信息。

1. 必须是 `aiocqhttp` 普通 `post_type=message`，包装链与 raw.message 均为 list 形态，各不超过
   512 槽位。账号、群、发送者 ID 在两侧同时存在时不得冲突；读取异常立即保留传入链。
2. `common/parsers/onebot_adapter_slots.py` 复用 `normalize_segment`，在原始顺序上先分组再转换。
   `text` 仅合并连续同类段，去两端空白并跳过空结果。`plain` 每段生成一个文本槽。
   `markdown` 每段取 `data.get("markdown") or data.get("content", "")`，不合并、不去空白。
   空串对应一个 Plain，非字符串拒绝恢复。公开 Plain 类缺失时通用文本对象仍保留显式空串，
   缺失或不可读的 text、None 均不能作为空串匹配。
3. 适配器跳过的 `mface`、`inline_keyboard` 不占包装位置，仍隔开两侧的文本组。
   如果包装链实际保留了上述类型或原样 `markdown`，对应类型按原段匹配且要求字段一致。
   包装链必须是转换后槽位的有序子序列，只有目标有效的 At 或带引用信息的 File 可补回。
   其他未知段不能直接跳过。转换后原始槽位数不大于包装链长度时原样返回。
4. `_unique_alignment` 用动态规划统计全局匹配路径，状态只区分 0、1、至少 2 条。必须恰好
   一条路径才恢复；不是找到第一种可匹配位置就接受。表规模至多 513 × 513。
5. 已匹配槽位保留包装对象，未匹配槽位插入标准字典消息段，整体顺序服从 raw 的唯一对齐。
   无解、多解、超限或恢复异常都返回原链，后续正常解析继续。

文字要求一致；At 按目标 ID 匹配；Reply/Forward 按引用 ID 匹配。文件先比较两侧共有的
ID/file_id 与 URL 类引用，有明确冲突就拒绝；只有缺少共同可比引用时才考虑名称或文件字段。
同名只是候选关系，多种位置仍会被全局唯一性检查拒绝。其他同类型媒体允许包装层改变本地路径。

以 4.30.4 为例，raw 为“甲、At(1)、乙”，包装链为“甲、乙”，可原位补回 At(1)。若 raw 有两个相同 At，
而包装链只剩一个且没有其他位置锚点时，不猜测哪一个被保留。Record 被 STT 改成 Plain 或文字被
重写导致不匹配时同样不恢复。上游只移除文件，或旧版只移除点名，可能无法与适配器丢槽区分。
这是现有可观测数据的限制，需在真实插件组合中验证。

## 查询顺序、缓存与额度

显式传入的可调用 `call_action` 优先；没有显式入口时，公共解析层选择显式 bot 或 event.bot，
在这个 bot 上先查 `api.call_action`，再兼容直接 `call_action`。入口选择不发探测请求。
`call_action_safely` 只执行一次有 5 秒超时的调用，异常或超时返回 None；参数变体和业务响应
解析由上层获取函数负责，不在此层自动重发或切换入口。

对数字字符串 `"-123"`，`message_id_param_variants` 生成并去重后的实际顺序如下：

| action | 参数顺序 |
| --- | --- |
| `get_msg` | `message_id=-123` -> `message_id="-123"` -> `id="-123"` -> `id=-123` |
| `get_forward_msg` | `id="-123"` -> `message_id="-123"` -> `message_id=-123` -> `id=-123` |

非数字资源 ID 保留字符串形态，不强制转整数；ASCII 十进制可带正负号。空 ID 不查询。
成功取得可识别节点就停止尝试；失败、超时、明确失败响应或无法提取正文时，才按剩余额度尝试
下一参数。每次实际调用前先执行 `reserve_api_call`，失败和超时也消耗额度，不退还。

Forward 优先使用内联节点；允许补取且只有 ID 时，先走 `get_forward_msg` 的参数序列，再以
`get_msg` 的参数序列构造单节点备用。后者依然是平台公开 API，不是内部接口。取数层将可识别的
空列表与 None 区分，只有 None 才触发第二个 action；空节点的展示由上层解析器处理。

| 共享上下文字段 | 缓存键与含义 |
| --- | --- |
| `message_cache`（解析层查询缓存） | `(self_id, message_id)`；Reply 正文、元数据和顶层时间核实复用成功节点或失败 None。此内存缓存与 `full_history` 下的 SQLite 入站历史相互独立 |
| `forward_cache` | `(self_id, forward_id)`；保存整个 Forward 取数流程的节点列表或失败 None，包括 `get_msg` 备用结果 |
| `group_member_cache` | 有账号时 `(self_id, group_id, user_id)`；无账号时 `(group_id, user_id)` |
| `stranger_info_cache` | 有账号时 `(self_id, user_id)`；无账号时为单元素元组 `(user_id,)` |
| `group_info_cache` | 有账号时 `(self_id, group_id)`；无账号时为单元素元组 `(group_id,)` |
| `login_info_cache` | `(self_id,)`；无账号时为 `("",)`；登录资料成功或失败 None 均缓存 |
| `api_call_count` | 同一条解析链共用 30 次上限，正文、元数据和所有参数备用共同计数 |

成员、陌生人、群这三类资料缓存使用 `no_cache=True` 时，在基础键的账号/目标组成部分后追加 `"no_cache"`，
将刷新查询与普通查询隔离。资料成功或失败均缓存。Forward 的第二 action 结果保存在
`forward_cache`，并不自动写进 `message_cache`；两个缓存用途不同，不应宣称所有同 ID 的不同
业务查询都只会请求一次。递归活动路径集合也与缓存分离，防循环不应误挡同 ID 的兄弟节点。

`parse_context` 应每条消息新建并沿所有阶段传递，不能为每一层备用另建上下文绕过预算。
显式复用上下文属于调用方责任，会连同失败缓存和计数一起复用。缺少 self_id 时账号隔离能力降低，
不能声称仍严格隔离多账号。30 次是经本项目 action 封装观测到的调用上限；每次 5 秒超时不等于
整条解析最多 5 秒。其他平台/旧事件 `get_group()` 的 SDK 内部调用次数无法由此计数器精确观察。
AstrBot 适配器转换和上游预处理自行发出的请求也不在本插件预算内。

`current_sender_identity` 与 `self_environment_identity` 槽位使用同一份运行时上下文，不能自行
另开资料查询预算。`resolve_self_name` 的登录资料经 `fetch_login_info` 查询：可用 `self_id`
参与请求和缓存；明确失败的 status/retcode 或响应 user_id/self_id 与目标账号冲突时失败关闭。
已有明确名称优先，API 不可用时保留可兼容的事件 getter/raw 名称和最终未知名称出口。
显式目标账号与事件账号明确不同时，不使用该事件的 getter/raw 昵称，以免拼成其他账号名称。

## 群资料与消息时间

AstrBot 4.30.5 和 4.30.4 的 `event.role` 是框架权限：事件默认 `member`，唤醒阶段会按全局
`admins_id` 改成 `admin`。它不代表 QQ 群角色。当前发送者只使用明确 `data.group_role/data.sender.role`
或 `get_group_member_info` 返回的群角色；API 缺失、失败或额度耗尽时保持未知，不能从框架权限
猜测。旧元数据适配器也遵守 `include_group_role` 开关，关闭后不补回身份。

`identity_parser.py::resolve_group_info` 先保留显式 group_id，再独立读取 message_obj.group 的
名称/ID 和同步 getter；已有可靠字段不覆盖，只补缺项。名称属性失败仍可保留同对象 ID，反之亦然。
显式历史群 ID 若与可读的当前群 ID 冲突，不使用当前群名称和 getter 给历史群补名。

OneBot 且 action 可用时，缺失群名经 `fetch_group_info/get_group_info` 精确查询，共享账号路由、
缓存、响应 ID 校验和额度。查询失败或额度用尽就返回已知字段，不能转 `get_group()` 绕过预算并
额外拉完整成员列表。其他平台或没有 action 的旧事件继续保留 `get_group()`，附加 5 秒超时；
查询明确历史群时，返回群 ID 必须与目标一致，缺 ID 或错 ID 都不能作为该历史群资料。

当前消息时间与引用时间分开处理：

| 时间场景 | 读取规则与失败结果 |
| --- | --- |
| 显式调用输入 | 显式 timestamp 优先，其次显式 data 的时间候选；显式 message_obj 保留既有对象优先级 |
| 隐式 aiocqhttp 当前事件 | 在显式 timestamp/data 后只尝试 raw.time，再用显式 fallback；不把包装对象的接收时刻当发送时间 |
| 其他平台或显式 message_obj | 按对象时间字段、对象 raw、event 字段/时间方法、显式 fallback 的既有顺序读取 |
| 当前顶层 aiocqhttp 包装 Reply | 开启时间展示时忽略适配器赋予的接收时间，通过共享 `get_msg` 核实原消息时间 |
| 显式字典 Reply 或嵌套历史 Reply | 不套用上述顶层包装时间覆盖规则，保留各自内联/节点时间语义 |
| 关闭 Reply 时间展示 | 不因缺少时间单独查询；缺正文或其他必需元数据仍可能按原规则查询 |

顶层 Reply 查询失败、响应没有有效时间或额度耗尽时，保留已有内联正文，时间显示未知。
关闭 Reply 时间展示指公共 `parse_reply_segment(include_reply_timestamp=False)` 的显式调用，
或 Forward 内部的引用时间配置；当前顶层展开器没有独立的引用时间开关，默认继续显示和核实。
外层 `include_timestamp=False` 仅控制当前消息时间，不能用它承诺顶层 Reply 零时间查询。
显式时间候选必须能转为有效正整数才接受；全部来源失败最终为 0/未知时间，不使用当前时刻猜测。
当前显示按 AstrBot 运行环境的本地时区格式化，测试不等于已经校验部署机器的时区配置。

## 降级到最后会得到什么

备用处理不是重新启动整条解析链；每层处理当前失败范围，保留可读正文和后续槽位，避免重复
查询。统一封装的 OneBot action 查询及其变体备用共享同一消息的缓存、超时和 30 次额度。
群名使用精确 `get_group_info` 查询；失败/额度满后不借 `get_group()` 另拉成员列表。
其他平台或无法取得 action 的旧事件仍保留 `get_group()` 备用并加 5 秒超时，其 SDK 内部的
实际请求次数不能由 action 计数器精确观测。显式历史群 ID 不使用已知属于当前群的名称补齐。

| 故障范围 | 连续备用处理 | 最终结果 |
| --- | --- | --- |
| 消息 getter 失败 | 包装消息链 -> 纯文本方法 -> 公开文本字段 | 有内容继续解析；全部不可读为空，入口不标记为成功 |
| 单个组件归一化失败 | 恢复 dict 底层 `type/data` -> 重新解析可恢复段 -> 类型占位 | 保留该位置和后续文字；不把整个原始对象 repr 写入正文 |
| 具体组件 handler 失败 | 类型占位 -> 不依赖占位构造器的固定未知段 | 不重复调用同一 handler/API，后续槽位继续 |
| Reply/At/Poke/Forward 专用阶段失败 | 各自链级备用 -> 通用逐槽解析 -> 渲染器类型占位 | 已知类型保留图片/文件/引用/转发等占位；未知类型保留未知段 |
| 常规渲染也失败 | 独立逐槽最小文本读取 -> 固定未知段 | 可读正文按原顺序保留；坏槽位明确占位，不隐去 |
| 平台 API 失败/超时/额度耗尽 | 已有内联正文、可读 ID/名称 -> 未知名称/时间或内容占位 | 正文继续，信息不可得不会变成伪造的身份或时间 |
| Poke/成员加入的信任证据不足 | 仅保留组件事实或不生成事件说明 | 备用不能把未验证内容升级为真实系统通知 |
| 完整解析子管线仍抛异常 | `run_reply_pipeline` 构造停止结果 | `accepted=True`、`parsing_completed=False`、`ready_for_reply=False`，原因 `message_parsing_failed` |
| 日志或 extra 写入失败 | 独立捕获，保留函数真实返回值 | 观测失败不改变解析结果 |

空白合法文本仍为空；最后的未知占位只用于不可读或未处理槽位。最小降级无法恢复平台根本未提供的
原文，不把占位描述成完整理解。若整条解析仍未完成，下游不得调用回复阶段。

最后两层实现位于 `current_message_orchestrator.py::_render_chain_safely` 和
`_read_last_resort_text`：先整链渲染，整链失败后逐槽渲染；单槽也失败才用独立最小读取。
最小读取只接受字符串，或明确为 text/plain 的字典与对象；字典绕过覆写的 get，依次检查
`text/content/message/data` 文本载荷，对象读取 text 属性。无法识别为文本或读取抛错则使用
固定 `UNKNOWN_SEGMENT`，不调用同一个失败渲染器、归一化器、组件处理器或平台 API。

`_run_remaining_stage` 的异常备用会把剩余工作链逐槽文本化：正常可读文字继续保留，媒体等
非文本尽可能得到类型占位；占位本身不可构造才用固定未知段。前后文字顺序保留，但坏媒体在最末
备用中可能只剩“未知消息段”，不能保证还能保留 URL、文件名、用户名称或具体组件类型。

`ready_for_reply=True` 的条件是准入通过、解析完成、无停止原因且最终 parsed_text 非空；
类型占位或未知占位也可能满足非空条件。因此它表示“存在可交给后续阶段的解析文本”，不表示每个
槽位都成功富化。当前没有额外公开的完整度评分；不能从 ready 一项推断无降级，更不能当成已经回复。
若最外层仍异常则明确停止，不会无限增加备用或伪造成功。

## 保留范围与验证

`group_chat/pipeline/expand_*` 等旧分步入口仍是兼容面，使用同一批公共解析器；备用没有被删掉。
`common/parsers/forward_parser_legacy.py` 是迁移参考备份，当前生产代码没有调用它，不应把这份
历史实现算成运行中的额外保险。正式备用发生在当前公共解析器、各阶段和最后的逐槽降级中。

测试采用故障注入：主逻辑失败、一级备用失败、多层同时失败、API 超时/失败、缓存重复命中、
低额度、异常字段、公开入口与兼容入口选择，检查真实输出而非只检查“不抛异常”。
最新数量和执行环境见[当前交接](HANDOFF_MEMORY.md)。本地替身测试只能验证所覆盖的行为，
真实 AstrBot/OneBot 集成、LLM 调用与消息交付仍需另行验证。

## 回归定位与升级复核

| 需要维护的行为 | 首选回归文件 |
| --- | --- |
| 面板数值边界、旧配置类型与刷新、损坏名单和三入口暂停 | `tests/test_config_schema_limits.py`、`tests/test_config_fields.py`、`tests/test_config_access.py` |
| 历史默认值、非法策略暂停清理和警告、候选校验、忽略遗留的私聊开关及模块隔离 | `tests/test_history_config.py`、`tests/test_history_config_validation.py`、`tests/test_private_chat_config.py` |
| 默认回看块数、两侧独立、旧配置补值、显式刷新与告警脱敏 | `tests/test_default_history_blocks_config.py` |
| 单条内存消息、无回执表示、群聊采集结果转换与身份校验 | `tests/test_memory_message.py` |
| 接收依据、身份切换、提交后异常、首次绑定前后回执冲突及两档日志 | `tests/test_reception.py` |
| 1/1 重投缺块头、悬空投递索引、事务内错行及群私接口错交回执 | `tests/test_history_delivery.py`、`tests/test_history_evidence.py`、`tests/test_reception.py`、`tests/test_private_history.py` |
| 原块与实际保留范围、无正文只读复核、事务回滚与并发 | `tests/test_history_evidence.py` |
| 当前块与旧块、缺行与空块、裁剪、编号和目录顺序、内容替换及跨账号冲突 | `tests/test_memory_blocks.py` |
| 完整 UMO 验证、插件数据目录和跨平台文件名 | `tests/test_history_session.py`、`tests/test_cache_ledger_path.py` |
| 指令、黑名单、同事件解析复用与私聊显式写入接口 | `tests/test_group_chat_cache_wiring.py`、`tests/test_private_history.py` |
| 回执、取消后不重放、同事件换账号、观测篡改与免回读 | `tests/test_group_history_handoff.py` |
| 详细开关切换、日志脱敏、异常链、告警聚合与恢复 | `tests/test_logging_modes.py` |
| 会话与群号核对、去重、零清理、跨上限后恢复 | `tests/test_group_history_origin.py`、`tests/test_history_delivery.py` |
| 取消、并发、版本切换、重载、读写锁竞争 | `tests/test_history_lifecycle.py`、`tests/test_history_busy.py` |
| 事务、精确裁剪、计数与归属冲突、免正文检查和按索引翻页 | `tests/test_cache_message_ledger.py`、`tests/test_history_integrity.py`、`tests/test_cache_message_repository.py` |
| 小块位置、编号稳定性和写入失败隔离 | `tests/test_cache_message_collector.py`、`tests/test_cache_message_ids.py`、`tests/test_message_cache_capture.py` |
| 任意安装名、隔离包加载、仅注册群聊回调和入口解析 | `tests/test_plugin_imports.py` |
| 公开组件缺失、导出不是类型、完全无 AstrBot 时的对象/字典备用 | `tests/test_public_component_api.py` |
| getter/包装链/文本字段连续失败、内部标记隔离、最后文本读取 | `tests/test_event_read_fallbacks.py` |
| 标准参数优先、负 ID、兼容变体、Forward 第二 action、共享额度和超时取消 | `tests/test_platform_api_contracts.py` |
| 精确群名查询、缓存、禁止绕过额度、历史群隔离、旧 getter 超时 | `tests/test_identity_api_fallback.py` |
| 框架权限与实际群角色隔离、资料失败/额度耗尽、旧前缀开关 | `tests/test_sender_role_compatibility.py` |
| 身份槽位共享额度/缓存、登录资料账号路由、响应失败与账号冲突 | `tests/test_identity_slot_budget.py` |
| Forward 资源 ID 配对、丢槽与冲突、无 ID 有限兼容、原位输出 | `tests/test_forward_pipeline.py` |
| At/File 原位恢复、来源不变、同名歧义、文本/STT 差异、超限坏容器 | `tests/test_onebot_message_reconciliation.py` |
| Markdown、plain、表情和键盘、空链、显式保留原类型及原始段数上限 | `tests/test_onebot_adapter_slot_compatibility.py` |
| raw 时间、顶层 Reply 校时、失败缓存、时间开关和显式来源 | `tests/test_message_timestamps.py` |
| handler/恢复/占位多层同时失败、类型占位与后续文字 | `tests/test_message_chain_redundancy.py` |
| 阶段失败、渲染失败、三种入口顺序及低额度一致性 | `tests/test_current_message_orchestration.py` |
| 消息 ID 跨群作用域、真实返回值、日志/extra 失败、最终停止条件 | `tests/test_message_pipeline_result.py` |
| 扁平回复输入打包、未 ready 拒绝、getter 降级、回复派发与异常隔离 | `tests/test_group_chat_reply_input.py` |
| 历史小块容量的 schema/模型/读取器同步、默认值与越界夹紧 | `tests/test_message_group_config.py` |
| 独立内存工具 `MessageGrouper` 的整组交付、顺序、半组丢弃和实例隔离。历史写入与未来决策窗口均不以它的凑满行为为准 | `tests/test_message_grouper.py` |

升级时先读取官方指南与目标版本公开导出，再复核参考适配器是否改变了包装/raw 的来源关系，
特别是 At/File、Reply 时间和 STT 行为；随后执行上述专项及全套测试。历史 .3/.5 对照结论只覆盖
已比较的组件定义、事件类、aiocqhttp 适配器和预处理四文件，不等于所有底层文件都相同。
升级验证还需真实协议端覆盖纯 At/File、失败查询、引用/转发、Poke/加入通知、其他上游插件删除
组件和多账号路由。离线测试不能代替这些平台观测。

## 群聊被动回复兼容设计

**2026-12-28 已复验群聊串行文字版。** 对照 4.30.5、4.30.4，用[隔离链路](tests/astrbot_compat_smoke.py)与[权限试验](tests/astrbot_compat_tools.py)验证。未连接真实群和付费模型。
Chat Plus 决定本地评分、AI1 建议、AI2 发言、工具循环与独立历史。平台提供模型、人格、工具登记、原事件传播、结果装饰和发送。

| 环节 | 4.30.5 和 4.30.4 接入点与证据 | 失败处理 |
|---|---|---|
| 模型与原生消息 | [模型适配](common/platform/llm_client.py) 传独立 `contexts`、稳定系统前缀与 `ToolSet`。工具 ID 逐个对应，原生思考字段只随当前完整请求组流转 | 错误、调用缺项或不配对时不广播自由文本 |
| 账号和人格 | [角色读取](common/platform/persona_reader.py) 按当前 UMO 和实际平台名调用 `resolve_selected_persona`，指定名称走 `get_persona_v3_by_id` | 显式指定失败、角色中途改变或无法确认时不续用旧身份 |
| 工具 | [目录](common/platform/tool_catalog.py) 与 [执行](common/tools/external.py) 复核来源、会话、人格、允许名单、结构、权限包装和插件作用域 | 拒绝来源不明、委派、发送、后台和未验证能力，AI1 永不继承 |
| 模型响应钩子 | [响应桥](common/platform/response_bridge.py) 只派发最终文字，`send_to_user=False`。平台可改写或终止 | 未开始派发时可退回标准结果。开始后无论是否有明确回执都不重复派发 |
| 实际发送 | [标准交付](common/platform/message_sender.py) 将 `LLM_RESULT` 交给原始处理器，禁用本条转图，发送后核实结果对象 | 未确认、切换账号或结果被替换不重试 |
| 两类平台记录 | [记录同步](common/platform/conversation_adapter.py) 核实对话归属后追加一问一答。内置群记录经钩子处理，未委托时检查 `_current_platform_message_history_id` 和最新用户行 | 缺证据只跳过对应同步。平台发送前的内置记录不保证等于装饰后的公开文字 |

补充的两个内部导入均限实测 4.30.5 和 4.30.4。公开 SDK 暂无独立派发平台响应和切换工具所属插件调用作用域的等价入口。
`MainAgentHooks.on_llm_response` 用于兼容标准最终响应，`plugin_scope` 用于维持调用插件身份。其他版本跳过相应桥或不给出该外部工具。
若平台提供等价公开能力，再单项替换并回归。没有全局更换平台处理器，也未触发默认 Agent 来模拟钩子。

### 本轮输入与历史查询的边界

**当前按单条执行。** 多消息窗口、主动补查工具和持久热缓存是后续目标。已有入口见[会话历史与回复入口](#会话历史与回复入口)。

- 01.1 已交接单条解析结果、写入状态和可选回执。回执只标识该次历史记录，不能作为访问授权、回复资格或平台引用。后续多条收集继续遵守[同事件核验边界](#会话历史与回复入口)，不得从 extra 重建可信业务状态。
- 计划从采集端按来源类型、平台实例、完整 UMO 和机器人账号管理有界缓存，群聊另核对群号。历史入库独立于回复准入、缓存容量和模型判断。原块副本与待处理消息可复用只读正文，缓存不能持有原始事件或延长平台事件寿命。正常命中且版本、保留范围可靠时不重复查正文。
- 本地放行后，按本轮最早涉及的可信原块向前取最近 N 块。本轮跨第 7、8 块时，N=2 取第 5、6 块。N=0 仍允许同块背景。严格按本轮截止点、可见范围和原地址去重。同文不同投递仍保留。缺块恢复失败保留缺口，分界不可信时只保留已核实的本轮内容。
- 仅关联可见范围内已确认的 AI 发言。范围外的历史须由 AI1 或 AI2 另行发起只读补查，各自验证权限、账号、用途和预算，不占 N 的名额。不得用一方的补查扩大另一方的权限。
- 单次投递、已确认出站和同文重复发言分别核对。业务不得依据群号或模型传入的字符串连接历史库，不得通过查询工具改动历史。具体接线、文件结构和预算见[分步计划](docs/IMPLEMENTATION_PLAN.md)，实施前逐项讨论。

### 每项功能的查证顺序

**先确定版本。** 定位当前参考树 `Reference materials/AstrBot-4.30.5/`，核对目标安装的版本、Python、依赖和实际导出。
先读 `docs/zh/dev/star/plugin-new.md`（旧 `plugin.md` 已迁移）、同目录下的 `guides/simple.md`、`guides/plugin-config.md` 及对应功能指南。
[官方开发入口](https://docs.astrbot.app/dev/star/plugin-new.html) 可能随最新版改变，复核时记录版本、路径和符号。

**按功能查公开契约。** 下表指南路径相对 `docs/zh/dev/star/guides/`。源码路径相对 `astrbot/core/`，仅供对照执行顺序和故障边界。
可调用的插件侧入口还要核对 `astrbot/api/` 的实际导出。源码符号的存在本身不代表 SDK 承诺。

| 改动 | 先读指南 | 4.30.5 源码定位 |
| --- | --- | --- |
| 接收、会话、回复权 | [listen-message-event.md](https://docs.astrbot.app/dev/star/guides/listen-message-event.html)、`ai/conversations.md` | `event_bus.py`、`platform/astr_message_event.py`、`pipeline/process_stage/stage.py`、`pipeline/scheduler.py` |
| 注入、服务与历史 | [plugin-services.md](https://docs.astrbot.app/dev/star/guides/plugin-services.html)、`storage.md` | `agent_input.py`、`provider/entities.py`、`astr_agent_runtime/main_agent/builder.py`、`pipeline/context_utils.py` |
| 模型和循环 | [ai/models.md](https://docs.astrbot.app/dev/star/guides/ai/models.html)、[ai/agent.md](https://docs.astrbot.app/dev/star/guides/ai/agent.html) | `star/context.py`、`agent_service.py`、`astr_agent_runtime/hooks.py` |
| 工具来源与权限 | [ai/tools.md](https://docs.astrbot.app/dev/star/guides/ai/tools.html) | `provider/func_tool_manager.py`、`agent/runtime.py`、`astr_agent_runtime/main_agent/persona.py`、`astr_agent_runtime/tool_executor.py` |
| 交付及回执 | [send-message.md](https://docs.astrbot.app/dev/star/guides/send-message.html) | `pipeline/result_decorate/stage.py`、`pipeline/respond/stage.py`、`platform/sources/aiocqhttp/aiocqhttp_message_event.py` |

**内部接口最后考虑。** 遇到公开能力缺口，先列缺失语义、公开替代、受影响版本和能保留的最低行为。
确需使用内部能力时，优先选择跨版本调用点和签名稳定、契约明确的最小接口。按能力隔离在独立适配模块中，写明探测条件、移除条件、故障注入和升级复核依据。
当前 `tests/test_plugin_imports.py` 精确约束两个版本适配模块和符号。其余生产代码不得直接导入 `astrbot.core.*`。
新增例外须单独评审兼容设计和测试边界，禁止用动态导入规避检查、全局改写处理器或跳过权限。

**分别记录发布证据。** 按 Linux、Windows、macOS 的源码运行环境分别登记，另列官方 Windows 桌面版。
参考目录、个人盘符、当前目录和系统 Python 都不能作为运行时依赖。元数据中的 `>=4.30.4,<5` 不证明已经覆盖全部版本与渠道。
具体检查项及日志分级见[工程规范](docs/ENGINEERING.md)。

### 接管事件与选择中心

`call_handler` 与 `PipelineScheduler._process_stages` 允许在公开处理器 `yield` 后执行平台装饰、发送和后续钩子。`platform_dispatch` 在出口结束时发出信号，不取消宿主任务。即便整轮超时，未结束的出口仍会阻止同会话下一轮启动，排队超时只留档。已提交但出口结束时没有回执，立即按未知状态收尾，不重试。

4.30.5 和 4.30.4 的 `process_stage/stage.py` 在处理器返回后检查 `not event.call_llm`。已接管原事件在低优先级出口前后复核这个开关。即使回调迟到、重复进入或响应钩子取消本次交付，也要保持默认模型关闭。不会删除或替换其他插件设置的 `provider_request`，显式请求需由相应插件管理。

**本地首测候选已接线。** 见[隔离试验和放行条件](docs/RELEASE_2_0_TEST.md#first-test)。单次只给一条消息候选号 1，原始事件留在活跃回调内，其他消息各自入库并按账号和完整 UMO 排队。早期 1.0 等待耗尽后可能放行第二轮，[V1.2.4](HANDOFF_MEMORY.md#chat-plus-maintenance) 已改为仍忙时退回缓存并跳过生成。2.0 采用公平锁，队满或超时只留档，绝不超车。发送后结算或失败收尾才释放下一位。

以下是多候选、主动补查和分段时的扩展约束，尚未开放这些功能。

- 当前已存储的指令和已被其他处理器回应的消息仍受回复守卫限制。一次窗口的触发消息、AI1 建议中心、AI2 选定的平台中心、
  每段实际回复目标各有独立标识。AI1 可补查历史后提出建议，最终决定权归 AI2。AI2 可等待或结束而不选中心。准备参与时，先通过工具从本轮合格的活跃事件中选定一个真实中心。
  历史地址、平台原生消息 ID 和本轮模型可选编号由程序映射，模型不得指定账号、任意 UMO 或提权。
- 平台适配层短时持有原事件，业务层只持有只读消息和本轮引用。依据 `event_bus.py::dispatch` 与
  `pipeline/scheduler.py::_process_stages`，多条消息可分别进入独立任务，同一活跃处理器可分次交付结果。
  原事件超时、撤销、被消费或已返回时，先重新核验其余候选。无合法中心时停止本轮发言，保留未处理输入。
  禁止按历史 ID 重造原回调。释放未选中的事件，不持历史写锁等待模型、插件或网络。
- 对确需接管的每一条已唤醒事件，在其回调返回前处理默认模型调用权，包括非中心事件和 AI2 最终沉默的情形。
  `should_call_llm(True)` 仅抑制默认调用，不能取消另一插件已显式提交的请求。未接管的事件保持原传播语义。
  无法确认接管时，停止本插件竞争发言并报告原因。不得用 `stop_event()` 代替默认模型开关。
- 新消息先排队，按已查看、已纳入、已处理分别登记。目标撤回、已解决、其他插件先回复、权限或人格变化时，发送前暂停并重判。
  无关消息不触发无限重启。AI2 可以另选实际引用对象，已完成外部注入后不要因每段换目标而重跑中心处理。
  需要另一真实用户的权限时，给其保留独立待处理机会，不能沿用旧中心的权限。

### 第三方请求注入与能力缺口

**4.30.5 和 4.30.4 的关键限制。** `event.request_llm(...)` 仅构造 `ProviderRequest`。把它返回或 `yield` 给框架会进入显式 Agent 分支，此分支在默认模型开关检查之前。
原生链先执行 `on_waiting_llm_request` 等入场逻辑，在 `build_main_agent` 内准备人格、知识库、工具和图片，再执行
`on_llm_request`，最后才创建运行器。模型调用前仍可能产生图片描述或检索费用。
最低优先级装饰器无法保证最后执行，普通钩子异常可能被记录后继续执行，停止传播会影响后续处理器。
`context.agent.run_turn(send_to_user=False)` 仍执行 Agent 并保存历史，外部插件也能显式发送。

截至此次复核，未在公开 SDK 中找到“仅运行全部请求钩子、保留原事件、保证无原生推理”的完整入口。当前不接入第三方请求提示注入。后续计划如下。

1. **优先合作接口。** 对提供服务契约的插件，用 `context.service.require(...)` 按需请求，限制等待时间。
   插件重载后旧句柄失效，重新取句柄只用于后续安全请求。一个来源选择一种注入方式，避免同一回合同时经服务和钩子重复召回或计数。
2. **传统钩子单列验证。** 以真实中心、短原文和本轮允许的信息构造临时请求。保留焦点、窗口版本、调用标识和处理状态。
   只对实际启用且获准的处理器执行一次，包含只记账、无返回文本的处理器。核对顺序、插件身份、停止信号、异常和副作用。
   4.30.5 和 4.30.4 内部 `call_event_hook` 的 `context_observer` 包围整组钩子，不能据此宣称已获每个插件独立增量。
   无法可靠复现所需契约时标记该项不可用，独立验证后再开放。严禁为了拿提示词先启动默认 Agent 再尝试截断。
3. **按字段取最终有效增量。** 在调用前冻结可变字段的值。比较 `system_prompt`、`prompt`、`contexts`、
   `extra_user_content_parts`、图片与音频列表、`func_tool`，检查允许的模型选择变化和明确约定的事件字段。
   用中心消息的短原文做外部检索，完整窗口由 Chat Plus 自行拼装。基底唯一时识别前置、后置或两侧补充。
   对列表核对角色、位置、原地编辑和最终删除。保留工具移除、禁用和临时标志，不把已删除内容拼回。
   全量改写、空基底、重复基底或来源不明时只接收可靠识别且允许使用的部分，不把整份平台提示词或未知私聊记忆带入。
4. **约束与回退。** 记忆、好感度、关系和工具提示分别标记来源、关联对象、用途和有效期。动态信息限定本轮，
   不升级为系统权限指令，不把工具结果、临时内容或原始 `event.extra` 整包写入历史。
   `_no_save` 不能保证原文不落库。外部记忆没有可靠来源且要求严格隔离时，舍弃该项并报告。
   可选协作服务缺失时退到获准的本地信息，再退到本条事实。关闭内置记忆时不可偷偷重新启用。
   明确拒绝、必要权限检查缺失或结果不确定时停止受影响动作，不重放已发生的写入或计费调用。

### 自有 Agent 与工具执行

2026-12-28 用 [模型协议脚本](tests/astrbot_compat_model.py) 对照 `AstrBotConfigManager`、`PersonaManager`、`MessageConfig` 与 `ProviderOpenAIOfficial`。事件快照里保留旧人格时，只读解析任务仍能获取新会话覆盖，结束后原快照未变。工具声明通过宿主的 OpenAI、Anthropic 和 Google 格式转换。OpenAI 兼容负载保留首位系统消息、两个原生工具与各自的附加字段、可选思考字段。这里只验证本地序列化。`Context.llm_generate` 可接收 `max_tokens`，但两个版本的 `_prepare_chat_payload` 未把它写入请求。适配器还可能自带重试，实际账单须另核实。

4.30.5 和 4.30.4 的 `SourceSelectionGroup.items` 是必填字段，只有显式 `null` 代表整组。遗漏、成员非法或空列表都不授予查询资格。外部能力还需要管理员在插件侧明确列名。

- 通过会话绑定和统一配置选 Provider。对照 `context.get_current_chat_provider_id(umo=...)` 和
  `context.llm_generate(chat_provider_id=..., tools=...)`。后者在 4.30.5 和 4.30.4 调用 `Provider.text_chat` 并返回响应，
  不自动执行工具、运行整套默认钩子或发布消息。`tool_loop_agent` 会接管工具循环，不能作为自管循环的等价替代。
- Chat Plus 自主管理历史。按 UMO 选择模型服务，明确传入自行组织的 `contexts`，不混入 AstrBot 默认模型对话，仅在发送后按配置追加公开问答。当前正文已在 `contexts` 中时不再用 `prompt` 追加一次。4.30.5 和 4.30.4 的 `star/context.py::llm_generate` 本身不取默认对话。内置 `agent.run_turn` 会沿用会话历史，`send_to_user=False` 只控制自动交付，不能实现历史隔离。若插件或服务商另行附加无法核实的历史，停用该路径。
  不向模型暴露服务商凭据。未知计费结果先登记，不自动并行改投多个服务商。
- AI1 只有 `adjust_weight` 与 `set_advice`，支持多轮修订，分别取最后合法值。AI2 只有一个自带的 `send_text` 工具，可按配置接入核实过的已注册查询工具。两者均无主动查旧历史工具。
  [工作上下文](common/agents/working_context.py) 以完整请求与所有工具返回为一组。无人格摘要只压缩早期操作，保留 0 组时仍有受保护的原话、角色规则和程序状态。
  使用 `astrbot.api` 公开的 `FunctionTool`、`ToolSet` 和 `astrbot.api.agents` 公开的上下文类型核对签名。
  自有工具放在本轮集合中，不全局注册，不修改原始工具对象。重名、来源冲突时保留本地控制工具并禁用冲突项。
- `context.get_llm_tool_manager().get_registered_tools()` 在本版本返回带权限检查的插件及 MCP 候选。
  还要复核工具激活状态、会话启用插件、人格选择、管理员限制、真实发起人及请求后的删减。
  平台原生工具另有构建路径。禁止直接取裸 `func_list` 或 handler 绕开包装。
  例如管理员甲被选作中心，普通成员乙请求管理操作，应按乙的真实权限校验，无法确认时拒绝该操作。
- 优先接入经验证的只返回结果型工具，保留工具说明、配套提醒和限制。媒体、直接发信、后台任务和 Agent 转交单独适配，
  无法约束对外行为时不暴露。原生 `FunctionToolExecutor` 某些分支会自行发送或启动后台任务。
  `on_using_llm_tool`、`on_llm_tool_respond`、`on_llm_response`、Agent 开始与结束、消息装饰与发送后回调是不同能力。
  逐项标明由谁触发、触发次数及是否写历史，避免把内部分析或每次工具返回伪装成最终回复。
- 校验 `LLMResponse.tools_call_name`、`tools_call_args`、`tools_call_ids` 的对应关系、参数类型和用途。
  按调用 ID 回填成功、拒绝、失败或未执行结果。每步串行执行有副作用的动作，遇到结束指令不继续执行同批发送。
  设总时长、调用轮数、查询量、模型费用和发送次数上限。缺少工具能力、非法参数、重复调用或预算耗尽时，允许有限纠正或结束，
  禁止把模型裸文本当成备用发言。取消时释放事件和任务，保留未决操作以便核对。

### 公开发言与回执

当前只发一条文字，不自动插入新消息，不尝试跨会话或分段。以下扩展约束也供后续验收使用。

1. 仅允许通过发送工具校验的公开字段进入交付。核验回合、账号、当前 UMO、实际引用对象、权限和新增消息。
   读取其他会话不改变发送目的地。禁止把模型正文、推理、调试说明、工具回执或错误信息自动透传。
2. 对需要平台装饰和发送后插件的路径，优先验证由活跃中心回调分次交付标准结果。
   检查 `on_decorating_result`、内容检查是否依赖结果类型、自动 @ 和引用是否误指中心用户，
   并验证 `enable_reasoning` 与 `_llm_reasoning_content` 不会让内部内容进入公开结果。
   `event.send()` 与 `context.send_message(umo, chain)` 不自动复现整个结果管线，不能当成无损回退。
3. 每段先登记独立动作标识，分开记录生成、提交、平台调用成功、明确失败和结果未知。保留经核实的实际公开内容、目标、时间和可得原生 ID。
   `after_message_sent` 可能在一次结果中至少一段发送成功时触发，不能作为每段全成功的证明。
   aiocqhttp 的 `event.send()` 不保证返回原生 ID，`context.send_message` 的布尔值表示是否匹配平台。
   不把这些结果标成对方已读。部分成功只登记可核实段，超时或未知先核对，不整批重发。
4. 用户后续回复归属优先依赖可核实的引用，时间接近只能提供弱证据。发送失败、平台拒绝和未知状态不训练为用户负反馈。
   所有降级记录阶段、能力损失、原因、备用路径及结果。普通日志保留简要状态，详细日志可关联回合和动作，均不输出正文、原始请求、令牌或内部推理。

### 被动回复兼容验收

本地 4.30.5 和 4.30.4 已验证基础流程、零默认 Agent、响应通知、标准发送出口、对话同步、同群强制排队及受限工具。下表还包括尚未实现的多候选、注入和分段等扩展用例，不能全部计为已通过。真实平台与发行渠道待另验。

| 场景 | 验收观察 |
| --- | --- |
| 同一窗口有多个唤醒、指令、其他插件已回应、中心超时 | 只选合法活事件。沉默路径无 Chat Plus 发信，已接管事件无额外默认推理，未接管事件维持传播 |
| 只在宿主对话历史放入唯一测试标记 | 核对 AI1、AI2、工具后续调用、插件增量及备用服务商的实际出站请求，均不能带入该标记，本轮正文只出现一次 |
| 前后缀同时注入、原地改列表、删除旧内容、仅计数、显式停止 | 单次执行，正确保留最终增量与移除项。停止后不继续生成，不重复计数 |
| 外部插件重载、私聊来源不明、授权撤销 | 旧句柄失效，停止读取或发送受影响内容，缓存与待发送动作同步失效 |
| 工具重名、权限变更、缺调用 ID、直接发送或后台工具 | 不借中心权限，不绕开统一出口，未执行结果可追踪，无重复副作用 |
| 分段发送、中途新增消息、装饰器清空、部分失败、回执缺失 | 目标无错挂，无推理外泄。逐段核对已提交和可确认的结果，未知段不盲重试 |
| 模型异常、钩子失败、配置刷新、取消、卸载 | 有界回退或停止本轮，下一条仍可处理。分列模型、检索、插件和发送调用成本及次数 |

## 媒体与工作区兼容设计

**2026-12-18 核对，以下均为后续接入依据。** 当前插件只把媒体元信息按槽位渲染成文本。下列源码位置相对只读的 `Reference materials/AstrBot-4.30.4/`。内部文件用于确认行为，不能直接从生产代码导入。先读随附的 `docs/zh/dev/star/guides/` 下的消息收发、存储、AI 模型与会话指南，以及 `docs/zh/use/astrbot-agent-sandbox.md`。线上指南跟随项目更新，目标版本仍以本地对照及实测为准。

### 附件取得与所有权

| 官方 4.30.4 核对位置 | 已观察到的行为 | Chat Plus 的兼容处理 |
|---|---|---|
| `astrbot/api/message_components.py`、`astrbot/core/message/components.py` | 公开组件可提供 `Image.convert_to_file_path()`、`Image.convert_to_base64()`、`Record.convert_to_file_path()`、`Video.convert_to_file_path()`。图片转码接口返回不带前缀的 Base64，构造器 `Image.fromBase64` 会加组件前缀 | 区分图片字节、裸载荷、组件前缀与模型 data URI。方法可能下载或创建文件，授权、预算和来源检查在调用前完成。禁止把组件临时结果当长期文件 |
| 同文件的 `File` | `await get_file()` 可能下载并更新组件的 `file_`，`allow_return_url=True` 可能返回 URL。属性 `file` 可能触发同步行为，异步上下文也可能告警返回空串 | 仅需元信息时不触发下载。实际获取用受控的独立描述或副本，不改变共享事件组件。对空、URL、本机文件分别验证。不能先让助手下载再补授权 |
| `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py` | 文件段可能有 URL，也可能经平台按文件标识查询，获取失败会缺段 | 沿用本项目唯一配对规则。恢复槽位不保证可下载。无确切来源时显示缺失，不能随意对 raw 链再发请求 |
| `astrbot/core/pipeline/preprocess_stage/stage.py`、`astrbot/core/platform/astr_message_event.py` | 图片预处理成功可把 `file/path/url` 改成本地路径。语音可转成 WAV、登记临时文件，还可能被 STT 改成 Plain。Reply 内也有媒体处理路径 | 尽快取得允许保存的副本。禁止抢夺上游清理权或依赖事件结束后的路径。转码件、转写与原件分别标注。被改写后无可靠对应关系时不补造音频 |

当前 `common/parsers/value_reader.py::safe_ref_text` 对 `base64://` 保留长度，裸编码和 data URI 可能仍显示前段或完整短串，已用合成例子核对。不得反向从现有历史正文恢复或自动访问路径。未来按有序结构获取资源，并对模型输入、日志和诊断输出分别脱敏。

### 多模态组装

- [官方模型指南](https://docs.astrbot.app/dev/star/guides/ai/models.html)及 `astrbot/core/star/context.py::llm_generate` 提供 `contexts`、`prompt`、`image_urls`、`audio_urls` 等入口。该调用把参数交给当前 Provider。普通文字和按类型收集的附件列表本身缺少原始插入点。
- `astrbot/api/agents.py` 公开 `Message`、`UserMessageSegment`、`TextPart`、`ImageURLPart` 和 `AudioURLPart`。优先验证从有序片段构造一条用户消息，通过 `contexts` 维持位置。已包含当前内容时不再经 `prompt` 或 `image_urls` 重复提交。类型可用不保证服务商保留混排、允许工具结果携带图片或支持无额外 prompt。逐家检查实际请求、大小限制和图片数。
- `astrbot/core/provider/entities.py` 的 `ProviderRequest` 在组装用户内容时会依次处理文本、附加块、图片及音频，图片引用可转为 data URI。`astrbot/core/astr_agent_runtime/main_agent/request.py` 还会规范化和去重图片列表。该能力不能证明插件的入站 SQLite 已保存全量图片，也不能保证同图在两个槽位出现两次。
- `astrbot/core/agent_media.py::caption_request_images` 可把图述加入附加文本块，并在 finally 中清空该请求的图片列表。`main_agent/providers.py::select_image_provider` 会为剩余图片考虑备用模型。自管循环须独立保留原件和每个槽位对应关系，按角色重建输入，不能假定直接调用会复现主 Agent 的图述、备用和费用控制。
- 用“文字 A、图 1、文字 B、图 2、文字 C、同一图 1 再次出现”验证最终请求。另测只有图片、图述返回次序颠倒、平台已转写、纯文本服务商、上下文超限、工具回传不支持图像。失去混排能力时保留原位编号与说明，按号单独读取。未经明确允许不把编码全文或外部 URL 当纯文本发送。

### 工作区与沙盒

官方 [Agent 沙盒环境](https://docs.astrbot.app/use/astrbot-agent-sandbox.html) 介绍本机及第三方驱动。在 4.30.4 中，`docs/zh/use/computer.md` 已指向新指南。分别核对下列边界。

1. **本机。** AstrBot 的使用电脑能力可以关闭。其工作区权限可能还包含临时目录、技能目录等，不能直接等同于 Chat Plus 只允许一个会话目录的要求。本插件的文件工具要再收窄范围。执行代码和联网各自授权。Windows 依赖本地准备，Linux 核对 bubblewrap，macOS 核对 Seatbelt，均以实际启动探测为准。缺隔离时保留受限读写或只读，不开放无限制命令。
2. **独立后端。** 核对实际驱动和权限。以 Shipyard Neo 为例，容器会话、沙盒生存期、空闲时间和 Cargo 工作卷持久性各自独立。重建后要重新确认卷与文件。Docker 中的本地路径是容器所见路径，不可直接当协议端或外部沙盒的路径。不得把其他会话目录、宿主根和全部接收区挂给模型。
3. **接入缺口。** `astrbot/core/astr_agent_runtime/computer/computer_client.py::get_booter` 是内部实现，受 runtime 和会话配置影响。此次未在 `astrbot.api` 核实到可直接等价取得该后端、同时保证权限与生命周期的统一公开插件入口。优先验证正式服务或受控工具契约，失败则列为该后端未支持。不得直接调用内部 booter、绕过关闭设置或偷偷回落到宿主机。

### 原件与成果再发送

按 [官方发送指南](https://docs.astrbot.app/dev/star/guides/send-message.html) 验证 `event.chain_result`、`Comp.Image.fromFileSystem`、`Comp.File`、`Comp.Record` 和 `Comp.Video`。先确认实际协议端能否取到文件、格式是否受支持、是否允许混排、上传后何时可释放暂存。语音先按指南验证 WAV。共享服务短链、外部公开 URL、额外转码和改发其他类型均需明确许可。

4.30.4 的 `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_message_event.py` 在序列化图片和语音时会转成带组件前缀的 Base64。链内含 File、Node 或 Nodes 时可能逐组件发送，纯空白文本还可能被跳过。不能用一次工具调用代表一次平台交付。用“文字、图片、文件、文字”混排做故障注入，核对实际顺序、拆分、空白、装饰、部分成功和附件生命周期。平台不能给出可确认的分项证据时保持未知，不重发整组。发送工具不能直接接受聊天文本中的文件路径。

## AstrBot 4.30.4 历史核对结果（2026-12-15）

以下记录对应历史分库前的版本。当前三个群聊回调见上文，最新验证数量见 `HANDOFF_MEMORY.md`。

本次生产改动集中在公共层的原始槽位转换、包装链对齐和通用组件空文本读取。
群聊空消息守卫与 `parse_current_message` 沿用同一恢复入口。未引入私有框架导入、版本开关或额外查询。

| 核查点 | 4.30.4 本地依据及结论 |
| --- | --- |
| 入口与事件 | `astrbot/api/`、`astrbot/core/star/register/star_handler.py`、`astrbot/core/star/star_handler.py` 保留公开导出、事件过滤和优先级降序。当时两个处理器按预扫描、群接收顺序注册。 |
| 配置与缓存 | `astrbot/core/config/astrbot_config.py` 生成的默认配置与插件一致。`astrbot/core/star/star_tools.py` 支持显式插件名，临时目录验证两条消息成块写入。 |
| OneBot | `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py` 仍可能在查询失败时丢弃 At/File。第 398–410 行定义了表情、键盘、Markdown 的转换，`plain` 经 `astrbot/core/message/components.py` 的组件表构造。 |
| 时间与通知 | 转换时刻仍写入包装时间及内联 Reply。保留 raw.time、顶层引用校时、Poke 身份校验及入群通知的空链特例。 |
| 默认模型 | `astrbot/core/platform/astr_message_event.py` 与 `astrbot/core/pipeline/process_stage/stage.py` 仍使用 `_has_send_oper`、`is_at_or_wake_command`、`call_llm`。前者为内部标记。 |

本地全量 339/339 通过。另在隔离环境中提取 4.30.4 的组件、事件、注册和转换代码，配合模拟
协议端比对 6,430 组短消息。对照仅比较类型、顺序和文本、@ 目标或文件名，不声称查询失败后
能恢复名称、URL 等额外资料。未启动完整 AstrBot 或连接真实 OneBot。

## AstrBot 4.29.3 核对结果（历史记录）

参考根目录为 `Reference materials/AstrBot-4.29.3`，版本已核对 `astrbot/__init__.py`
（__version__ = 4.29.3）与 `pyproject.toml`（version = 4.29.3）。重点证据文件：

- `astrbot/api/__init__.py`、`event/__init__.py`、`star/__init__.py`、`message_components.py`：
  公开导出继续存在；公开 logger 代理能按调用模块路由插件日志，无需另换日志入口。
- `astrbot/core/platform/astr_message_event.py`、`astrbot_message.py`：消息链 getter、会话 ID、
  raw、extras 与群资料字段仍支持现有读取方式；`get_group_id()` 保留兼容入口。
- `astrbot/core/star/star_manager.py` 与 pipeline 的 waking_check/process 阶段：配置注入、
  处理器优先级、框架权限与默认 LLM 分支仍符合上述边界。
- `astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py`：仍可能在转换失败后
  丢 At/File；无合法 ID 的 Forward 也可能被跳过；包装消息和 Reply 的时间不能直接当作
  原始发送时间。因此继续保留 At/File 恢复、raw.time 和 Reply 的 get_msg 校时。
- pipeline 的 preprocess 阶段及随附官方指南：插件拿到的是经过媒体路径转换/STT 的组件链；
  不应用原始 raw 覆盖正常预处理结果。4.28.1 起原图附件保留不等于所有临时媒体长期有效。

Forward 的 raw/source/current 候选现先按转发资源 ID 配对，再做有界信息量评分。无 ID 的
同序号兼容要求数量一致、已知 ID 不冲突且没有跨槽错位证据；source 已确认的 ID 可作为
current 缺 ID 时的 raw 配对锚。Node/Nodes 的历史消息 ID 不作转发资源 ID 使用。配对失败
只放弃不可靠增强，继续当前组件及既有 API/占位备用，不混入其他资源的内联正文。

此前在 4.28.2 复核期间修复了群身份权限混淆、身份槽位预算绕过与 Forward 序号错配三个既有缺口。
没有证据认定它们由 4.28.2 新引入。验证包含全套本地回归及少量真实源码方法的抽取执行
（事件 getter/extras、默认 LLM 分支、日志代理路由，依赖以最小替身补齐）。当前环境缺少
`deprecated` 等框架依赖，完整 AstrBot 导入未完成，也未启动服务或连接协议端；不据此声明
整套框架运行或真实平台端到端兼容。最新数量见交接文件“当前验证状态”。

### 2026-10-30 对 4.29.3 的增量核对

本轮以 `Reference materials/AstrBot-4.29.3` 逐条重跑上述接口点，结论是现有方案仍然适用，没有
必须迁移的公开接口变更。以下三条 4.29.x 新行为此前的文档没有记录，升级与提审时需要单独了解：

- 插件元数据开始强校验。`star_manager._load_plugin_metadata` 调用
  `_PluginUpdater.validate_plugin_metadata`，要求 `name/desc/version/author` 都存在且为非空
  字符串，不合格会抛异常并导致插件加载失败。本项目 `metadata.yaml` 四项齐全。
- 新增 `astrbot_version` 门禁。`_validate_astrbot_version_specifier` 用 PEP 440 解析声明范围，
  当前版本不满足时抛 `PluginVersionUnsupportedError`，插件不会被加载。本项目声明
  `>=4.16.0`，4.29.3 满足。
- 插件模块名必须是合法 Python 标识符。`_validate_importable_name` 拒绝含路径分隔符或 Python
  关键字的 metadata `name`。本项目 `astrbot_plugin_chat_plus_rebuild` 合法；目录名与 metadata
  `name` 不同不影响加载，因为 `main.py` 全部使用包内相对导入。

另确认两条既有假设在 4.29.3 仍然成立：`AstrMessageEvent` 基类本身没有 `bot` 属性，`event.bot`
由 `aiocqhttp_message_event` 在构造时写入（本项目正是 OneBot/aiocqhttp 场景，且读取处有
`getattr` 兜底）；`PreProcessStage` 会把图片的 `component.file/path/url` 一并改写为本地路径，
并对音频做 wav 转换与 STT，因此媒体字段拿到的是预处理后的引用，不应再当原始 URL 使用。

运行期复核边界：本环境 `import astrbot` 成功且版本确为 4.29.3，但 `import astrbot.api` 仍因缺少
第三方依赖失败，实际缺项为 `deprecated`、`sqlmodel`、`greenlet`、`apscheduler`、`loguru`、
`opentelemetry`（`pydantic` 已安装）。完整插件导入与实机联调仍未执行，本轮结论属于源码核对
加固有本地回归，不能写成端到端验证。
