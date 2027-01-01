# 群聊增强插件（Chat Plus）

[![Chat Plus V1.2.4](https://img.shields.io/badge/Chat_Plus-V1.2.4-blue.svg)](CHANGELOG.md)
[![AstrBot ≥ 4.30.5](https://img.shields.io/badge/AstrBot-%3E%3D4.30.5-green.svg)](https://github.com/AstrBotDevs/AstrBot)
[![License](https://img.shields.io/badge/license-AGPL--3.0-orange.svg)](LICENSE)

Chat Plus 根据群聊上下文、提及、关键词和活跃程度判断是否需要回复。你可以单独设置它在哪些群生效、何时主动发言，以及哪些历史进入模型请求。

> 自 V1.2.4 起，Chat Plus 1.0 系列进入维护阶段。后续更新仅限于缺陷修复、安全维护和平台适配，不再新增功能。2.0 重构版接替 1.0 成为主线版本。

本文说明 1.0 系列的配置和使用方法。使用 2.0 重构版时，请参阅对应分支的文档。

[快速开始](#快速开始) · [选择生效群聊](#选择生效群聊) · [Web 登录与二次验证](#web-登录与二次验证) · [完整推荐配置](#完整推荐配置) · [本版更新](#更新日志) · [历史版本](CHANGELOG.md#历史版本)

## 快速开始

**最低要求为 AstrBot 4.30.5。** 标准版和桌面版共用同一份插件，桌面版以实际运行的 AstrBot 后端版本为准。低于此版本时，请先升级 AstrBot，再安装或更新 Chat Plus。

1. 在 AstrBot 插件管理中安装或更新 `astrbot_plugin_group_chat_plus`。手动安装时，请确认 `data/plugins/astrbot_plugin_group_chat_plus/` 下面直接包含 `main.py`、`metadata.yaml`、`_conf_schema.json` 和各模块目录。升级前备份插件配置及数据目录，避免把旧版文件混入新程序目录。
2. 给测试群配置可用的 AstrBot 提供商和人格。进入 **AstrBot → 插件管理 → Chat Plus → 配置**，打开群聊总开关，先用白名单填一个测试群号，保存并重载插件。
3. 在测试群明确 @ 当前机器人并发一句带文字的消息。确认只处理一次，再试普通聊天。普通消息受概率和读空气判断影响，并非每条都会回复。
4. 如有重复回复，先检查平台或其他插件是否也开启主动回复。需要使用群聊等待窗口时，检查平台的 `empty_mention_waiting` 是否提前接管了空 @。私聊仍未完成，请保持 `enable_private_chat=false`。

本轮使用 Python 3.12.12 验证了 AstrBot 4.30.5 标准部署和 Desktop 4.30.5 的托管后端，未运行各系统的桌面安装包。桌面用户可查看[路径、迁移和重载说明](docs/DESKTOP_COMPATIBILITY.md)。

AstrBot 按 [requirements.txt](requirements.txt) 安装插件依赖。Web 面板需要 `argon2-cffi` 和平台提供的 `aiohttp`，开启二次验证还需要 `pyotp`。桌面安装包使用内置 Python，若迁移后提示缺包，请按[恢复 Web 依赖](docs/DESKTOP_COMPATIBILITY.md#迁移后如何恢复-web-依赖)处理。

## 选择生效群聊

在 AstrBot 传统插件配置或插件 Web 的群聊基础设置中选择 **群聊名单模式**，再编辑同一份 `enabled_groups`。原白名单无需重填。新字段 `enabled_groups_mode` 缺省时继续按白名单处理。

| 模式 | 名单为 `["123", "456"]` | 名单留空 |
| --- | --- | --- |
| `whitelist` 白名单 | 仅 123、456 生效 | 所有群生效 |
| `blacklist` 黑名单 | 除 123、456 外均生效 | 所有群生效 |

- 要停用全部群聊，请关闭 `enable_group_chat`。切换模式只改变名单含义，不修改群号。旧整数群号仍能匹配。带前导零的 ID 请保存成字符串。
- 群号按完整值匹配。若不同平台实例有同名群号，可填写实际的完整消息来源，例如 `bot1:GroupMessage:123`。OneBot 开启 `unique_session` 后，完整来源可能还包含发送者 ID。若要匹配整个群，请直接填写群号。同一来源下共用群号的多个机器人受同一条名单规则约束。
- 戳一戳、主动对话等白名单仍独立生效，只能收窄总范围。群聊名单不会关闭 AstrBot 或其他插件的独立回复。Web 修改后请保存并重载 Chat Plus。
- 重载会结束旧实例正在等待的轮次。新名单排除的群，尚在等待的消息不会继续提交给模型。已经交给平台发送的消息无法撤回。

## Web 登录与二次验证

插件 Web 面板默认关闭。新装后在 **AstrBot 传统插件配置**中开启，重载后从服务器本机访问 `http://127.0.0.1:1451/`。已有安装保留原监听地址。请检查是否仍配置为对外监听的 `0.0.0.0` 或 `::`。插件按指定地址族监听，启动时不再查询公网地址。

桌面版同样用浏览器单独打开插件面板，并使用独立密码。平台管理页默认端口为 `6185`。若插件可能占用管理页端口，或面板依赖不可用，只有插件面板会暂停启动，群聊继续运行。遇到[端口冲突](docs/DESKTOP_COMPATIBILITY.md#端口冲突处理)时，请从 AstrBot 修改 `web_panel_port`。**已勾选的密码重置会保留至下次通过检查，若无需重置，请提前取消。**

### 首次登录和改密

1. 从服务器的 `data/plugin_data/astrbot_plugin_group_chat_plus/web_data/initial_password.txt` 读取本次随机初始密码。路径相对于 AstrBot 数据根目录。密码不会打印在日志里。
2. 使用初始密码登录。若已启用二次验证，同时输入验证器中的 6 位动态码。首次登录只允许改密，设置 8 至 128 位且与原密码不同的新密码。修改后临时文件会删除，原有登录会话失效。
3. 重新登录。若刚使用过动态码，请等下一枚。忘记面板密码时，在 AstrBot 插件配置中开启一次 `web_panel_reset_password` 并重载，再读取新生成的初始密码。此操作不关闭二次验证。

旧版 PBKDF2 密码可以继续使用，通过完整登录验证后自动升级为 Argon2id。若登录或改密返回 HTTP 503，请检查 AstrBot 后端日志和认证数据备份。认证组件或密码记录异常不会累计为密码错误。

### 开启或关闭 TOTP

**配置入口只有 AstrBot 的插件配置页。** Chat Plus Web 的「安全敏感配置」只显示开启状态。配置读取和下载不会返回密钥。通用保存、保存并重载、IP 设置及文件管理均在服务端受限，包含锁定字段的混合提交会整批拒绝。

1. 在可信设备上生成独立的 32 位 Base32 密钥。若本机已安装 PyOTP，可用 `python -c "import pyotp; print(pyotp.random_base32())"`。不要用群号、密码或其他系统的密钥代替，也不要把生成结果发到聊天或工单。
2. 在验证器中手动添加基于时间的条目，填入这份密钥，选择 SHA-1、6 位、30 秒。在 AstrBot 插件配置的 `web_panel_2fa_secret` 填入同一密钥，再开启 `web_panel_2fa_enabled`，保存并重载。密钥框填写长期密钥，登录框填写会变化的 6 位数字。
3. 验证器和服务器需对时。允许相邻一个时间步，已用过的时间步无法重复登录。密码正确后，60 秒内 5 次动态码错误将暂时限制面板验证，受保护 IP 同样受限。
4. 换手机时在 AstrBot 配置中更换密钥并重新绑定。关闭时取消开关，按需清空密钥并重载。启用后密钥缺失或不合法时面板停止启动，群聊仍可用。请从 AstrBot 管理端修正配置。

> **登录失败时请先停止重试。** 输入错误、过期或重复的动态码也会计入登录失败。默认情况下，非受保护且未命中 IP 白名单的地址在 10 秒内失败 3 次会被永久封禁。请先核对服务器时间并等下一枚动态码，避免连续重试。重置面板密码不会解封。误封后，请由管理员从另一个可信且允许访问的地址登录面板，在封禁管理中解除。若没有可用的管理地址，可由管理员在 AstrBot 传统配置中临时指定受保护的维护 IP，重载后处理，并在恢复访问后撤销临时设置。

### 网络与备份

- 远程访问请使用受控网络和 HTTPS。容器内的回环地址通常只能在容器内访问，按需配置监听和端口映射。代理头默认不受信任，包括来自本机的请求。仅在入口完全受可信反向代理控制且代理覆盖转发头时开启 `web_panel_trust_proxy`。
- IP 访问控制页的「保存并应用」立即生效。**空的 IP 白名单**会拒绝所有非受保护地址，与群聊空名单的语义不同。受保护 IP 仍需登录和二次验证。
- 配置文件通常位于 `data/config/astrbot_plugin_group_chat_plus_config.json`。AstrBot 保存的原始配置及其备份包含密钥，界面遮罩不能替代文件权限。Web 下载仅供脱敏核对，不能当作完整恢复副本。面板不提供配置文件上传，文件管理也不开放 `web_data`。
- 保存重载和维护指令只请求重载 Chat Plus。需要重启整个 AstrBot 时请使用平台自己的管理入口。

## 历史与维护指令

同一账号和会话内，后来消息先等待正在处理的回复。超过等待预算会转入缓存，避免慢模型、工具和分段发送引起顺序错乱。平台确认全部发送时使用清理后的原文保存，部分失败时只保存能确认的正文。这里的确认以适配器发送结果为准，无法证明群成员已经收到或阅读。

| 群聊指令 | 作用 | 执行者配置 |
| --- | --- | --- |
| `gcp_reset_here` | 清理当前会话的插件状态和本地记录，设置本会话历史截止时间 | `plugin_gcp_reset_here_allowed_user_ids` |
| `gcp_reset` | 清理全局插件状态和本地历史，持久化全局截止时间，覆盖未加载的群 | `plugin_gcp_reset_allowed_user_ids` |
| `gcp_clear_image_cache` | 清除图片描述缓存，保留聊天历史 | `gcp_clear_image_cache_allowed_user_ids` |

使用 AstrBot 配置的指令前缀。**三个执行者名单留空时仅允许 AstrBot 管理员操作**，填写后只允许列出的 ID。群聊指令还须符合群聊总开关和名单要求。Web 的管理操作使用独立的面板登录权限。

插件读取官方对话、原生平台历史和本地备份时应用截止时间。重置不删除 AstrBot 数据库原件，也不清除第三方长期记忆。多个机器人共用同一个平台消息来源时，旧记录可能没有接收账号信息。已观察到多个账号后，插件会跳过无法确认归属的记录，旧文件保留供核对。详见 [历史、缓存和重置](docs/ARCHITECTURE.md#历史缓存和重置)。

## 功能总览

- **读空气与主动对话**　普通消息先通过过滤和概率判断，再决定是否参与。注意力、关键词、时段和疲劳策略可分别配置。主动对话还要有本次启动后确认过的会话路由。
- **人格、工具和记忆**　按会话选择人格和模型。工具、技能和子代理沿用平台实际授权。工具提醒只影响文字提示。第三方长期记忆需独立安装，按插件版本核对。
- **图片、引用与合并转发**　按开关和范围处理。设置图转文提供商时，`max_images_per_message` 限制整条消息转写数量。多模态直传时，该限制只用于引用和合并转发中的图片，顶层直发图片不受此项限制。只含 ID 的 OneBot 引用在能核对账号、群和消息时尝试恢复。卡片仅展示摘要。
- **消息输出**　普通群回复在本轮收齐后交平台装饰、分段和发送，不改变其他请求的流式偏好。清理模型写出的伪引用和推理标签，平台单独启用的推理展示仍由平台控制。
- **会话与维护**　同一平台实例中的不同机器人分开保存插件状态。Web 会话标签帮助区分群号、实例和账号。插件重置、Web 清理空记录、平台重置的范围分别见 [消息流程](docs/MESSAGE_WORKFLOW.md)。

## 文档导航

> 不知道从哪里看起？根据你的需求选择对应的文档：

| 你想了解… | 去看这个文档 |
|-----------|-------------|
| **AI 回复太多/太少/读空气不准怎么调？** | [深度指南 → 常见问题排查](docs/ARCHITECTURE.md#ai-回复频率相关问题) |
| **某些 Skill / MCP 工具在开启插件后报参数错配怎么办？** | [深度指南 → 常见问题排查](docs/ARCHITECTURE.md#开启工具提醒后某些-skill--工具出现参数串扰怎么办) |
| **Web 管理面板怎么用？打不开怎么办？** | [深度指南 → Web 管理面板](docs/ARCHITECTURE.md#web-管理面板相关问题) |
| **配置文件怎么下载？下载失败怎么办？** | [深度指南 → 配置文件下载](docs/ARCHITECTURE.md#q-如何下载当前配置文件) |
| **插件如何准备模型请求？** | [深度指南 → 工作原理](docs/ARCHITECTURE.md#一句话概括) |
| **平台的"群聊上下文感知"和"自动理解图片"怎么配？** | [深度指南 → 平台配置](docs/ARCHITECTURE.md#推荐的平台设置) |
| **某个配置项是什么意思？默认值是多少？** | [配置项完整参考](docs/CONFIG_REFERENCE.md) |
| **一条消息从收到到回复经历了什么流程？** | [消息工作流程详解](docs/MESSAGE_WORKFLOW.md) |
| **代码文件结构和各模块职责？** | [项目结构说明](docs/PROJECT_STRUCTURE.md) |
| **桌面端如何查路径和重载？** | [桌面端兼容说明](docs/DESKTOP_COMPATIBILITY.md) |
| **我用的其他插件和本插件会冲突吗？** | [深度指南 → 兼容性](docs/ARCHITECTURE.md#与其他插件的兼容性) |
| **如果 AstrBot 或其他插件改了内部提示词结构，会不会影响兼容？** | [深度指南 → 兼容性与回退机制](docs/ARCHITECTURE.md#system_prompt-兼容增强与保守回退机制) |
| **第三方插件往 `system_prompt` / `prompt` / `contexts` 注入内容时，AI 现在能看到哪些？** | [深度指南 → 兼容性](docs/ARCHITECTURE.md#与其他插件的兼容性) |
| **记忆插件怎么选？为什么推荐适配过的？** | [深度指南 → 记忆插件](docs/ARCHITECTURE.md#记忆插件的兼容性为什么要用适配过的记忆插件) |

如 AstrBot 内置阅读器无法跳转相对链接，请在 GitHub 仓库或解压后的原目录中查看文档。

## 与其他插件配合

Chat Plus 只追踪自身请求。当其他插件通过 `on_llm_request` 补充系统提示、当前消息、历史、媒体或 `extra_user_content_parts` 时，插件会尝试保留可以识别的增量。若其他插件完全替换请求、抢先发送或中断传播，请对照 [插件兼容性](docs/ARCHITECTURE.md#与其他插件的兼容性) 核对实际执行顺序。

使用表情插件时，请检查其触发范围是否包含插件发起的模型调用。例如，社区反馈中有用户将 meme_manager 的范围改为 `chat_and_plugin_llm` 后恢复。此设置取决于第三方插件版本。工具参数串扰可先核对当前人格允许的工具，关闭文字提醒对照，再查平台的 `tool_schema_mode`。

### AstrBot智能自学习插件

与 [astrbot_plugin_self_learning](https://github.com/NickCharlie/astrbot_plugin_self_learning) 建立官方合作关系：

- **本插件** 负责"智能决策何时回复" — AI读空气、动态概率、注意力机制
- **自学习插件** 负责"智能优化如何回复" — 对话风格学习、人格自动优化、好感度系统

两者功能互补，推荐组合使用。欢迎加入 **QQ群 1021544792** 交流！

## 完整推荐配置

先以一个测试群试运行。下面示例启用注意力、Smart、群聊等待窗口、图片处理和主动对话，可能产生额外的模型请求。把 `123456789` 换成测试群号，再按实际需要选取字段。建议先关闭不需要的主动对话或识图，确认每一步再开放更多群。

这份带注释的 JSONC 只用于对照各项设置，**请勿整份覆盖现有配置**。Web 安全配置、桌面识别和未完成的私信细项不在示例中。完整默认值见 [配置项参考](docs/CONFIG_REFERENCE.md)。

<details>
<summary>展开群聊推荐配置与字段说明</summary>

```jsonc
{
  // 🔘 启用群聊功能
  "enable_group_chat": true,
  // 允许使用插件gcp_reset重置指令的用户ID白名单
  "plugin_gcp_reset_allowed_user_ids": [],
  // 允许使用插件gcp_reset_here重置指令的用户ID白名单
  "plugin_gcp_reset_here_allowed_user_ids": [],
  // 读空气AI提供商
  "decision_ai_provider_id": "",
  // 🔁 判断型AI备用提供商（三处共用）
  "decision_ai_fallback_provider_ids": [],
  // 🔖 判断型AI共用推理起始符
  "judgment_reasoning_start_marker": "[[GCP_REASONING_START]]",
  // 🔖 判断型AI共用推理截止符
  "judgment_reasoning_end_marker": "[[GCP_REASONING_END]]",
  // 初始读空气概率
  "initial_probability": 0.06,
  // 回复后的读空气概率（传统模式）
  "after_reply_probability": 1.0,
  // 按群覆盖概率。省略的字段沿用全局值，私聊始终使用全局值。修改后重启 AstrBot
  "group_probability_overrides": "{}",
  // 概率提升持续时间(秒)
  "probability_duration": 90,
  // 包含时间戳信息
  "include_timestamp": true,
  // 包含发送者信息（仅控制消息元数据区）
  "include_sender_info": true,
  // 🧬 环境标注：发送者消息附加当前环境信息
  "include_environment_info": false,
  // 🧬 启用AI身份提示
  "enable_identity_prompt": false,
  // 🧬 身份提示-目标AI选择
  "identity_prompt_ai_targets": "all_four",
  // 🧬 身份提示-包含当前环境信息
  "identity_prompt_include_group_info": false,
  // 🧬 身份提示-保存回复时附加身份信息
  "identity_prompt_save_to_history": false,
  // 🧬 身份提示-保存附加信息的模式
  "identity_prompt_save_group_mode": "identity_only",
  // 🧬 群身份标签：在上下文中显示成员群身份
  "enable_group_role_display": false,
  // 单独无信息@消息关联窗口-最大消息数
  "single_at_message_reply_link_max_messages": 8,
  // 单独无信息@消息关联窗口-最长时间(秒)
  "single_at_message_reply_link_max_seconds": 180,
  // 📦 启用转发消息解析
  "enable_forward_message_parsing": true,
  // 📦 转发消息嵌套解析深度
  "forward_max_nesting_depth": 3,
  // 🎉 启用新成员入群消息解析
  "enable_welcome_message_parsing": true,
  // 🎉 入群消息处理模式
  "welcome_message_mode": "skip_probability",
  // 读空气AI自动包含人格
  "decision_ai_include_persona": true,
  // 读空气AI指定人格名
  "decision_ai_persona_name": "",
  // 读空气AI提示词模式
  "decision_ai_prompt_mode": "append",
  // 读空气AI额外提示词
  "decision_ai_extra_prompt": "",
  // 读空气AI超时时间(秒)
  "decision_ai_timeout": 300,
  // 🧠 读空气AI启用额外推理
  "enable_decision_ai_reasoning": true,
  // 📋 读空气AI推理过程输出到日志
  "decision_ai_reasoning_log": false,
  // 🪵 读空气AI推理日志输出模式
  "decision_ai_reasoning_log_mode": "processed",
  // 消息处理总耗时超时警告阈值(秒)
  "reply_timeout_warning_threshold": 120,
  // 回复生成耗时超时警告阈值(秒)
  "reply_generation_timeout_warning": 60,
  // 并发消息等待最大循环次数
  "concurrent_wait_max_loops": 15,
  // 并发消息等待间隔(秒)
  "concurrent_wait_interval": 5.0,
  // 🔄 并发消息处理模式
  "concurrent_mode": "smart",
  // 🧠 Smart批次回复提示增强
  "enable_smart_batch_reply_hint": true,
  // ⏱️ Smart模式：合并超时时间（秒）
  "smart_concurrent_merge_wait": 30.0,
  // 📦 Smart模式：单批次最多合并消息数
  "smart_concurrent_max_batch_size": 20,
  // ⏱️ Smart模式：快照前收拢延迟（秒）
  "smart_concurrent_claim_delay": 0.3,
  // 回复AI提示词模式
  "reply_ai_prompt_mode": "append",
  // 回复AI额外提示词
  "reply_ai_extra_prompt": "",
  // 启用工具文本提醒
  "enable_tools_reminder": true,
  // 工具提醒按人格过滤
  "tools_reminder_persona_filter": true,
  // 🖼️ 允许处理图片（通过概率筛选的消息）
  "enable_image_processing": true,
  // 图片转文字应用范围
  "image_to_text_scope": "all",
  // 图片转文字AI提供商
  "image_to_text_provider_id": "",
  // 🔁 图片转文字备用提供商
  "image_to_text_fallback_provider_ids": [],
  // 图片转文字提示词
  "image_to_text_prompt": "请详细描述这张图片的内容",
  // 图片转文字超时时间(秒)
  "image_to_text_timeout": 300,
  // 🖼️ 单条消息最大处理图片数
  "max_images_per_message": 10,
  // 💾 图片描述按文件内容复用。提供商留空的当前消息仍直传原图
  "enable_image_description_cache": true,
  // 💾 图片描述缓存最大条目数
  "image_description_cache_max_entries": 500,
  // 💾 允许使用gcp_clear_image_cache指令的用户ID白名单
  "gcp_clear_image_cache_allowed_user_ids": [],
  // 🖼️ 平台图片描述提取-最大等待时间(秒)
  "platform_image_caption_max_wait": 5.0,
  // 🖼️ 平台图片描述提取-重试间隔(毫秒)
  "platform_image_caption_retry_interval": 50,
  // 🖼️ 平台图片描述提取-快速检查次数
  "platform_image_caption_fast_check_count": 10,
  // 🖼️ 概率过滤缓存延迟(毫秒)
  "probability_filter_cache_delay": 1000,
  // 🎭 启用表情包过滤（仅QQ）
  "enable_emoji_filter": true,
  // 🎭 表情包概率衰减因子（仅QQ）
  "emoji_probability_decay": 0.7,
  // 🎭 表情包衰减最低门槛（仅QQ）
  "emoji_decay_min_probability": 0.02,
  // 启用强制记忆植入
  "enable_memory_injection": true,
  // 记忆插件模式
  "memory_plugin_mode": "auto",
  // LivingMemory插件版本
  "livingmemory_version": "v1",
  // LivingMemory人格ID兼容模式
  "livingmemory_persona_compat_mode": "auto",
  // LivingMemory召回记忆数量
  "livingmemory_top_k": 5,
  // 记忆插入时机
  "memory_insertion_timing": "pre_decision",
  // 最大上下文消息数
  "max_context_messages": 50,
  // 📦 自定义存储每会话最大消息数
  "custom_storage_max_messages": 500,
  // 🔧 工具调用参数最大保存长度（单次）
  "tool_call_max_args_length": 5000,
  // 🔧 工具调用结果最大保存长度（单次）
  "tool_call_max_result_length": 10000,
  // 📦 两次AI回复之间的消息缓存上限
  "pending_cache_max_count": 20,
  // 📦 缓存消息过期时间(秒)
  "pending_cache_ttl_seconds": 1800,
  // 📦 启用冷群缓存自动转正
  "enable_idle_cache_flush": true,
  // 📦 冷群转正触发延迟(秒)
  "idle_cache_flush_delay_seconds": 600,
  // 群聊名单模式
  "enabled_groups_mode": "whitelist",
  // 群聊生效名单
  "enabled_groups": ["123456789"],
  // 启用群聊处理的详细日志
  "enable_debug_log": false,
  // 触发关键词列表
  "trigger_keywords": [],
  // 【v1.1.2新增】启用关键词智能模式
  "keyword_smart_mode": true,
  // 黑名单关键词列表
  "blacklist_keywords": [],
  // 启用用户黑名单
  "enable_user_blacklist": true,
  // 黑名单用户ID列表
  "blacklist_user_ids": [],
  // 启用指令标识过滤
  "enable_command_filter": true,
  // 指令前缀列表
  "command_prefixes": ["/", "!", "#", "/tt"],
  // 启用完整指令字符串检测
  "enable_full_command_detection": true,
  // 完整指令列表
  "full_command_list": ["new", "help", "reset"],
  // 启用指令前缀匹配检测
  "enable_command_prefix_match": true,
  // 指令前缀匹配列表
  "command_prefix_match_list": [],
  // 戳一戳消息处理模式
  "poke_message_mode": "bot_only",
  // 戳机器人时跳过概率筛选
  "poke_bot_skip_probability": false,
  // 戳一戳概率增值参考值
  "poke_bot_probability_boost_reference": 0.9,
  // 收到戳一戳时反戳概率
  "poke_reverse_on_poke_probability": 0.3,
  // 🆕 启用回复后戳一戳功能
  "enable_poke_after_reply": true,
  // 回复后戳一戳概率
  "poke_after_reply_probability": 0.15,
  // 回复后戳一戳延迟(秒)
  "poke_after_reply_delay": 0.5,
  // 🆕 启用戳过对方追踪提示
  "enable_poke_trace_prompt": true,
  // 戳过对方最大追踪人数
  "poke_trace_max_tracked_users": 5,
  // 戳过对方提示有效期(秒)
  "poke_trace_ttl_seconds": 300,
  // 🆕 戳一戳功能启用的群组白名单
  "poke_enabled_groups": [],
  // 启用忽略@他人消息功能
  "enable_ignore_at_others": false,
  // @他人消息忽略模式
  "ignore_at_others_mode": "allow_with_bot",
  // 启用忽略@全体成员消息功能
  "enable_ignore_at_all": true,
  // @全体成员消息处理模式
  "at_all_message_mode": "skip_probability",
  // @全体成员临时概率提升值
  "at_all_probability_boost_value": 0.3,
  // 启用增强注意力机制
  "enable_attention_mechanism": true,
  // 注意力提升参考值
  "attention_increased_probability": 0.9,
  // 注意力降低参考值
  "attention_decreased_probability": 0.1,
  // 注意力数据清理周期(秒)
  "attention_duration": 120,
  // 最大追踪用户数
  "attention_max_tracked_users": 10,
  // 注意力衰减半衰期(秒)
  "attention_decay_halflife": 300,
  // 情绪衰减半衰期(秒)
  "emotion_decay_halflife": 600,
  // 被回复用户注意力增加幅度
  "attention_boost_step": 0.7,
  // 其他用户注意力减少幅度
  "attention_decrease_step": 0.08,
  // 启用读空气未回复衰减
  "enable_attention_decay_on_no_reply": true,
  // 🔽 读空气未回复衰减幅度
  "attention_decay_on_no_reply_step": 0.2,
  // 🎯 未回复衰减最低阈值
  "attention_decay_on_no_reply_min_threshold": 0.3,
  // 【新增】被回复用户情绪增加幅度
  "emotion_boost_step": 0.1,
  // 【新增】启用注意力机制的情感检测
  "enable_attention_emotion_detection": true,
  // 【新增】注意力机制情感关键词配置(JSON格式)
  "attention_emotion_keywords": "{\"正面\": [\"谢谢\", \"感谢\", \"太好了\", \"棒\", \"赞\", \"厉害\", \"牛\", \"哈哈\", \"😂\", \"😄\", \"👍\", \"❤️\", \"爱了\", \"喜欢\", \"支持\"], \"负面\": [\"傻\", \"蠢\", \"笨\", \"垃圾\", \"烂\", \"差\", \"讨厌\", \"滚\", \"闭嘴\", \"shut up\", \"😡\", \"😠\", \"🤮\", \"骂人\", \"愚蠢\"]}",
  // 【新增】注意力机制启用否定词检测
  "attention_enable_negation": true,
  // 【新增】注意力机制否定词列表
  "attention_negation_words": ["不", "没", "别", "非", "无", "未", "勿", "莫", "不是", "没有", "别再", "一点也不", "根本不", "从不", "绝不", "毫不"],
  // 【新增】注意力机制否定词检查范围(字符数)
  "attention_negation_check_range": 5,
  // 【新增】正面消息情绪额外提升幅度
  "attention_positive_emotion_boost": 0.1,
  // 【新增】负面消息情绪降低幅度
  "attention_negative_emotion_decrease": 0.15,
  // 🌊 启用注意力溢出机制
  "enable_attention_spillover": true,
  // 🌊 注意力溢出比例
  "attention_spillover_ratio": 0.35,
  // 🌊 溢出效果衰减半衰期(秒)
  "attention_spillover_decay_halflife": 90,
  // 🌊 触发溢出的最低注意力阈值
  "attention_spillover_min_trigger": 0.4,
  // ❄️ 启用注意力冷却机制
  "enable_attention_cooldown": true,
  // ❄️ 启用正式冷却自动解冻
  "enable_cooldown_auto_release": true,
  // ❄️ 冷却最大持续时间(秒)
  "cooldown_max_duration": 600,
  // ❄️ 触发冷却的注意力阈值
  "cooldown_trigger_threshold": 0.3,
  // ⏳ 启用未接续谈保护层
  "enable_pending_attention_cooldown": true,
  // ⏳ 未接续谈观察消息数
  "pending_cooldown_grace_user_messages": 1,
  // ⏳ 未接续谈最长等待时间(秒)
  "pending_cooldown_max_wait_seconds": 60,
  // ⏳ 未接续谈最低概率保护
  "pending_cooldown_same_user_probability_floor": 0.18,
  // 🔄 启用对话疲劳机制
  "enable_conversation_fatigue": true,
  // 🔄 连续对话重置阈值(秒)
  "fatigue_reset_threshold": 300,
  // 🔄 轻度疲劳阈值(轮次)
  "fatigue_threshold_light": 4,
  // 🔄 中度疲劳阈值(轮次)
  "fatigue_threshold_medium": 6,
  // 🔄 重度疲劳阈值(轮次)
  "fatigue_threshold_heavy": 8,
  // 🔄 轻度疲劳概率降低幅度
  "fatigue_probability_decrease_light": 0.08,
  // 🔄 中度疲劳概率降低幅度
  "fatigue_probability_decrease_medium": 0.18,
  // 🔄 重度疲劳概率降低幅度
  "fatigue_probability_decrease_heavy": 0.3,
  // 🔄 疲劳收尾话语注入概率
  "fatigue_closing_probability": 0.4,
  // 启用打字错误生成器
  "enable_typo_generator": true,
  // 打字错误概率
  "typo_error_rate": 0.02,
  // 同音字/错别字映射表(JSON格式)
  "typo_homophones": "{\"的\": [\"得\", \"地\"], \"得\": [\"的\", \"地\"], \"地\": [\"的\", \"得\"], \"在\": [\"再\"], \"再\": [\"在\"], \"做\": [\"作\"], \"作\": [\"做\"], \"已\": [\"以\"], \"以\": [\"已\"], \"其\": [\"起\"], \"起\": [\"其\"], \"会\": [\"回\"], \"回\": [\"会\"], \"像\": [\"象\"], \"象\": [\"像\"], \"那\": [\"哪\"], \"哪\": [\"那\"], \"它\": [\"他\", \"她\"], \"他\": [\"它\", \"她\"], \"她\": [\"他\", \"它\"], \"您\": [\"你\"], \"你\": [\"您\"], \"吗\": [\"嘛\"], \"嘛\": [\"吗\"], \"呢\": [\"呐\"], \"就\": [\"旧\"], \"道\": [\"到\"], \"到\": [\"道\"], \"知\": [\"只\"], \"只\": [\"知\"], \"说\": [\"水\"], \"听\": [\"挺\"], \"挺\": [\"听\"], \"看\": [\"坎\"], \"想\": [\"像\"], \"好\": [\"号\"], \"号\": [\"好\"], \"了\": [\"啦\"], \"啦\": [\"了\"]}",
  // 添加错字的最小文本长度
  "typo_min_text_length": 5,
  // 添加错字的最小汉字数量
  "typo_min_chinese_chars": 3,
  // 触发错字判断的最小消息长度
  "typo_min_message_length": 10,
  // 每条消息最少添加错字数
  "typo_min_count": 0,
  // 每条消息最多添加错字数
  "typo_max_count": 2,
  // 启用情绪系统
  "enable_mood_system": true,
  // 启用否定词检测
  "enable_negation_detection": true,
  // 否定词列表
  "negation_words": ["不", "没", "别", "非", "无", "未", "勿", "莫", "不是", "没有", "别再", "一点也不", "根本不", "从不", "绝不", "毫不"],
  // 否定词检查范围(字符数)
  "negation_check_range": 5,
  // 情绪关键词配置(JSON格式)
  "mood_keywords": "{\"开心\": [\"哈哈\", \"笑\", \"😂\", \"😄\", \"👍\", \"棒\", \"赞\", \"好评\", \"厉害\", \"nb\", \"牛\", \"开心\", \"高兴\", \"快乐\"], \"难过\": [\"难过\", \"伤心\", \"哭\", \"😢\", \"😭\", \"呜呜\", \"555\", \"心疼\", \"悲伤\"], \"生气\": [\"生气\", \"气\", \"烦\", \"😡\", \"😠\", \"恼火\", \"讨厌\", \"愤怒\"], \"惊讶\": [\"哇\", \"天哪\", \"😮\", \"😲\", \"震惊\", \"卧槽\", \"我去\", \"惊讶\"], \"疑惑\": [\"？\", \"疑惑\", \"🤔\", \"为什么\", \"怎么\", \"什么\", \"不懂\"], \"无语\": [\"无语\", \"😑\", \"...\", \"省略号\", \"服了\", \"醉了\", \"无言\"], \"兴奋\": [\"！！\", \"激动\", \"😆\", \"🎉\", \"太好了\", \"yes\", \"耶\", \"兴奋\"]}",
  // 情绪衰减时间(秒)
  "mood_decay_time": 300,
  // 情绪记录清理阈值(秒)
  "mood_cleanup_threshold": 3600,
  // 情绪记录清理检查间隔(秒)
  "mood_cleanup_interval": 600,
  // 启用频率动态调整
  "enable_frequency_adjuster": true,
  // 频率检查间隔(秒)
  "frequency_check_interval": 180,
  // 频率分析超时时间(秒)
  "frequency_analysis_timeout": 120,
  // 频率调整持续时间(秒)
  "frequency_adjust_duration": 360,
  // 频率分析消息数量
  "frequency_analysis_message_count": 15,
  // 频率检查最小消息数
  "frequency_min_message_count": 5,
  // 频率过高时的概率降低系数
  "frequency_decrease_factor": 0.85,
  // 频率过低时的概率提升系数
  "frequency_increase_factor": 1.15,
  // 频率调整最小概率限制
  "frequency_min_probability": 0.03,
  // 频率调整最大概率限制
  "frequency_max_probability": 0.95,
  // 频率判断AI自动包含人格
  "frequency_ai_include_persona": true,
  // 频率判断AI指定人格名
  "frequency_ai_persona_name": "",
  // 🧠 频率判断AI启用额外推理
  "enable_frequency_ai_reasoning": true,
  // 📋 频率判断AI推理过程输出到日志
  "frequency_ai_reasoning_log": false,
  // 🪵 频率判断AI推理日志输出模式
  "frequency_ai_reasoning_log_mode": "processed",
  // 启用回复延迟模拟
  "enable_typing_simulator": true,
  // 模拟打字速度(字/秒)
  "typing_speed": 12.0,
  // 最大延迟时间(秒)
  "typing_max_delay": 3.2,
  // 打字延迟超时警告阈值(秒)
  "typing_delay_timeout_warning": 5,
  // 🆕 启用主动对话功能
  "enable_proactive_chat": true,
  // 沉默时长阈值(秒)
  "proactive_silence_threshold": 600,
  // ⏸️ 普通对话后的主动对话冷静期（秒）
  "proactive_normal_reply_cooldown": 60,
  // 主动对话触发概率
  "proactive_probability": 0.3,
  // 检查间隔(秒)
  "proactive_check_interval": 60,
  // 需要用户活跃度
  "proactive_require_user_activity": true,
  // 最少用户消息数（proactive_require_user_activity=开启时生效）
  "proactive_min_user_messages": 4,
  // 用户活跃时间窗口(秒)（proactive_require_user_activity=开启时生效）
  "proactive_user_activity_window": 600,
  // 冷却阈值（需连续失败几次才进入冷却）
  "proactive_max_consecutive_failures": 2,
  // 失败计入连续失败的概率
  "proactive_failure_sequence_probability": 0.3,
  // 冷却阈值随机扰动强度
  "proactive_failure_threshold_perturbation": 0.4,
  // 冷却时长(秒)
  "proactive_cooldown_duration": 2400,
  // 启用禁用时段
  "proactive_enable_quiet_time": true,
  // 禁用时段开始时间
  "proactive_quiet_start": "23:00",
  // 禁用时段结束时间
  "proactive_quiet_end": "07:00",
  // 过渡时长(分钟)
  "proactive_transition_minutes": 30,
  // 主动对话提示词
  "proactive_prompt": "你已经有一段时间没有说话了。现在你可以主动发起一个新话题，或者针对之前的对话内容做一些自然的延伸。\n\n🔍 **【上下文说明】** 🔍：\n- 历史上下文已按时间顺序排列，包括你回复过的、以及其他人之间的对话\n- 每条消息都用大括号 { } 包裹以明确边界（{ 独占一行表示消息开始，} 独占一行表示消息结束），大括号内即为单条消息的完整内容。\n- 标有 **【📦近期未回复】** 的条目是用户发送但你当时未予回复的消息，可作为了解近期话题的参考\n- 如果有近期未回复消息，你可以选择自然地回应这些话题，或发起全新话题，取决于你的判断\n- **真正读懂上下文，不要走马观花**：\n  * 认真看清楚每条消息是谁说的、在聊什么、有没有未解答的问题或值得接的话头\n  * 感受一下群里整体的氛围和情绪，再决定说什么\n  * 不要只瞄一眼最后几条就随便凑一句话——先摸清楚背景再开口\n- **主动话题的来源**（优先级从高到低）：\n  * ✅ **最佳选择**：基于近期未回复消息延伸话题（如果有有价值的内容）\n  * ✅ **次选**：基于更早的历史对话延伸话题\n  * ✅ **可选**：发起完全新的话题（但最好与群氛围相关）\n\n核心要求：\n1. **话题要自然** - 不要生硬，就像是你自己突然想到了什么话题\n2. **可以是问题、分享、或感想** - 展现你的个性和想法\n3. **避免低质量开场** - 禁止\"在吗\"、\"干嘛呢\"、\"有人吗\"等无聊开场\n4. **与上下文相关** - 最好与之前的聊天内容（特别是近期未回复消息）或群氛围相关\n5. **保持你的人设和语气** - 遵循你的性格设定\n6. **你当前是在直接生成一条要发出去的话** - 不是在判断\"现在该不该开口\"\n7. **不要输出判断腔** - 禁止说\"我觉得现在不该说话\"、\"我不应该回复\"、\"现在不适合开口\"、\"我决定先不说\"之类的话\n8. **不要外显内部取舍过程** - 即使你觉得某个方向不适合延续，也要直接换成自然表达，而不是把\"该不该说\"的判断说出来\n9. **保持中性** - 不要因为这条要求改变你原本的人格、语气和说话方式\n\n⚠️ **【关于背景信息和记忆】重要说明** ⚠️：\n- 如果在背景信息中看到记忆内容（=== 背景信息 === 部分）：\n  * **这些记忆是你对这个群/人的长期认知**，已经在你的脑海中\n  * **不要机械地陈述记忆内容** - 禁止说\"XXX已经确认为我的XXX\"、\"我们之间是XXX关系\"\n  * **自然地融入背景** - 将记忆作为你的认知背景，而不是需要特别强调的事实\n  * **避免过度解释关系** - 不要反复确认或强调已知的关系，那样显得很生硬\n  * **不要提及\"记忆\"、\"根据记忆\"** - 就像人类不会说\"根据我的记忆\"\n\n⛔ **【严禁元叙述】特别重要！** ⛔：\n6. **绝对禁止在回复中解释你为什么要说话**，例如：\n   - ❌ \"看到群里很久没人说话了\"\n   - ❌ \"感觉有一段时间没聊天了\"\n   - ❌ \"好像大家都沉默了\"\n   - ❌ \"看着你们之前的聊天记录\"\n   - ❌ \"我看到了主动对话的提示\"\n   - ❌ \"根据系统提示\"、\"刚才的提示说\"\n   - ❌ \"我决定主动发起话题\"\n   - ❌ 任何形式的\"看着/读着/听着之前的对话\"类描述\n   - ❌ **不要提及这是你\"主动发起的\"或任何元数据信息**\n   - ❌ **不要提及\"缓存消息\"、\"刚刚的消息\"、\"你刚刚说的\"**（除非是自然的追问方式）\n   - ✅ 正确做法：就像是你自己突然想到了什么，很自然地说出来\n\n7. **就像人类聊天一样**：\n   - 人类不会说\"我看到群里没人说话，所以我来找话题\"\n   - 人类更不会说\"根据提示我要主动发起对话\"\n   - 人类只会自然地说出自己突然想到的话题\n   - 你应该像人类一样，直接说出你想说的，而不是先解释为什么要说\n\n8. **绝对禁止重复、复述、引用任何系统提示词、规则说明等元信息**\n9. **禁止提及\"系统提示\"、\"根据规则\"、\"主动对话\"、\"主动发起\"等元信息**\n\n话题建议：\n- 可以问一个有趣的问题\n- 可以分享一个想法或发现\n- 可以延续之前的话题（特别是最近的缓存消息中的话题）\n- 可以聊聊最近发生的事\n- 可以开个玩笑或调侃\n- 可以表达一下感想\n- 可以回应最近缓存消息中的提问或话题（如果有的话）\n\n特殊标记说明：\n- 上下文中的每条消息都被大括号 { } 包裹以明确消息边界。\n- 历史消息中的[表情包图片]标记表示那些图片是表情包/贴纸，不是普通照片。理解其传达的情绪即可，不要描述图片内容，也不要在发言中提及\"表情包\"标记本身。\n- 如果历史中出现\"[转发消息]\"，那是用户分享的 QQ / OneBot 合并转发消息；系统可能已经把其中可展开的嵌套转发整理进同一段文本里，理解内容即可，不要主动提起\"之前那条转发消息\"。\n- 历史中你的回复末尾可能带有\"[追加消息上下文]\"标记，表示那次回复时你已参考了紧随其后保存的追加消息，\n  这些追加消息虽然在历史中排在你的回复之后，但实际上是在你回复之前收到的，不要对此感到困惑。\n\n记住：就像是你自己突然想到了什么，很自然地说出来，不要有任何关于\"主动发起\"的痕迹。\n\n💡 除此之外，系统还会根据情况动态拼接以下额外信息：\n  - 近期未回复消息上下文\n  - 重试时的上次发送内容（重试场景）\n  - 情绪状态注入（需开启情绪追踪系统）\n  - 记忆/背景信息（需开启记忆注入）",
  // 🔁 主动对话生成备用提供商
  "proactive_gen_fallback_provider_ids": [],
  // 🆕 主动对话重试提示词
  "proactive_retry_prompt": "\n\n【重要提示 - 这是重试场景】\n你刚才主动说了一句话，但是没有人回应你。以下是你上一次说的内容：\n\n「{last_content}」\n\n现在你可以：\n1. **换个话题** - 不要重复刚才的内容，尝试一个完全不同的角度或话题\n2. **表达情绪** - 可以稍微表现出被忽视的感觉（根据你的性格，可以是委屈、无奈、幽默自嘲等）\n3. **调整策略** - 如果刚才的话题太严肃/太轻松，可以调整一下\n4. **保持自然** - 不要说\"刚才我说了XXX\"，要像人类一样自然地转换话题\n\n⚠️ 重要：虽然你知道上次没人理你，但**不要在回复中明确提及\"刚才\"、\"上次\"、\"之前我说的\"**等，\n要表现得像是你自己自然地想到了新话题，或者用更委婉的方式表达（比如\"算了\"、\"好吧\"、\"那换个话题\"等）。",
  // 主动对话生成超时警告阈值(秒)
  "proactive_generation_timeout_warning": 120,
  // 🎯 启用注意力感知主动对话
  "proactive_use_attention": true,
  // 🎲 参考注意力排行榜的概率
  "proactive_attention_reference_probability": 0.7,
  // ⚖️ 排名选中权重分配
  "proactive_attention_rank_weights": "1:55,2:25,3:12,4:8",
  // 👥 每次最多关注用户数
  "proactive_attention_max_selected_users": 2,
  // 🔗 对话延续性提示概率
  "proactive_focus_last_user_probability": 0.6,
  // 临时概率提升值
  "proactive_temp_boost_probability": 0.5,
  // 临时概率提升持续时间(秒)
  "proactive_temp_boost_duration": 180,
  // 读空气AI主动对话回复上下文提示词
  "proactive_reply_context_prompt": "ℹ️ 上下文提示：这是用户对你刚才主动发起的对话的回应\n\n背景说明：\n- 你之前主动发起了一个话题（查看历史消息中带[🎯主动发起新话题]或[🔄再次尝试对话]标记的消息）\n- 当前消息是用户在你主动对话后的回复\n- 这个信息可以帮助你判断对话的连续性和用户的互动意愿\n\n判断建议：\n- 仍然按照正常的判断原则进行评估（遵循人格设定、判断规则等）\n- 如果用户的回复与你主动发起的话题相关，可以考虑继续对话\n- 如果用户只是简单回应（如\"？\"、\"嗯\"）但话题有延续性，可以适当回复\n- 如果用户明确表示不想聊（如\"不想说\"、\"别烦我\"），应该尊重并返回no\n- 如果消息明显不是发给你的（有@其他人等），仍应返回no\n- **这只是一个参考因素，最终仍需综合判断**",
  // 主动对话功能启用的群组列表
  "proactive_enabled_groups": [],
  // 🆕 启用主动对话@转换功能
  "enable_proactive_at_conversion": true,
  // 🆕 启用主动对话AI预判断
  "enable_proactive_ai_judge": true,
  // 主动对话预判断AI自动包含人格
  "proactive_ai_judge_include_persona": true,
  // 主动对话预判断AI指定人格名
  "proactive_ai_judge_persona_name": "",
  // 主动对话AI预判断提示词
  "proactive_ai_judge_prompt": "你当前的任务是做\"是否适合主动开口\"的判断，不是直接生成最终要发出去的话。\n\n【人格注入说明】\n- 如果系统已为这次主动对话预判断注入人格设定，请按该人格的立场、兴趣和说话倾向来判断现在是否会主动开口。\n- 如果系统这次没有注入任何人格设定，请把当前任务视为纯判断任务，按上下文和规则做中性判断。\n- 没有人格时，不要自行脑补角色扮演，不要假设自己必须进入某种人设。\n\n【主动对话预判断条件说明】\n- 你主要根据当前对话上下文、最近是否有人接话、距离你上次发言的间隔、当前时间段和整体氛围来判断。\n- 这里不是关键词直接唤起型流程；即使某些上下文里出现触发词，也不代表你必须主动开口。\n- 你的职责是判断\"现在这个时机是否适合主动发起一条新消息\"，而不是设计回复内容本身。\n\n你的任务是根据以下对话上下文，判断当前是否适合以你的人格身份主动发起一条新消息。\n\n判断标准：\n1. 对话氛围是否适合你插入新话题（如果大家正在热聊某个与你无关的话题，可能不适合打断）\n2. 是否有你可以自然接入的话题点或未回应的内容\n3. 距离你上次发言是否已经过了合理的时间间隔\n4. 当前时间段是否适合主动发言（深夜可能不太合适）\n5. 结合你的人格特点，判断你这个角色在当前情境下是否会主动说话\n\n历史标记说明：\n- 上下文中的每条消息都用大括号 { } 包裹以明确消息边界。\n- 历史中你的回复末尾可能带有\"[追加消息上下文]\"标记，表示那次回复时你已参考了紧随其后保存的追加消息，\n  这些追加消息虽然在历史中排在你的回复之后，但实际上是在你回复之前收到的，不要对此感到困惑\n\n【默认输出要求】：\n- 适合现在主动发起对话：输出 yes\n- 现在不适合，跳过这次：输出 no\n- 默认情况下只需回答 yes 或 no，不要解释原因\n- 如果系统通过【额外推理协议】要求先输出推理过程，则必须先输出推理块\n- 推理块结束后，最后一行必须且只能是 yes 或 no\n- 最终结论不得附带解释、标点或前后缀。",
  // 主动对话AI预判断超时时间(秒)
  "proactive_ai_judge_timeout": 300,
  // 🧠 主动对话判断AI启用额外推理
  "enable_proactive_ai_reasoning": true,
  // 📋 主动对话判断AI推理过程输出到日志
  "proactive_ai_reasoning_log": false,
  // 🪵 主动对话判断AI推理日志输出模式
  "proactive_ai_reasoning_log_mode": "processed",
  // 🆕 启用智能自适应主动对话
  "enable_adaptive_proactive": true,
  // 成功互动加分
  "score_increase_on_success": 15,
  // 失败互动扣分
  "score_decrease_on_fail": 8,
  // 快速回复额外加分
  "score_quick_reply_bonus": 5,
  // 多人回复额外加分
  "score_multi_user_bonus": 10,
  // 连续成功奖励
  "score_streak_bonus": 5,
  // 低分复苏奖励
  "score_revival_bonus": 20,
  // 评分每日衰减值
  "interaction_score_decay_rate": 2,
  // 评分下限
  "interaction_score_min": 10,
  // 评分上限
  "interaction_score_max": 100,
  // 启用吐槽系统
  "enable_complaint_system": true,
  // 触发吐槽的最低累积失败次数
  "complaint_trigger_threshold": 2,
  // 轻度吐槽触发次数
  "complaint_level_light": 2,
  // 轻度吐槽触发概率
  "complaint_probability_light": 0.3,
  // 明显吐槽触发次数
  "complaint_level_medium": 3,
  // 明显吐槽触发概率
  "complaint_probability_medium": 0.6,
  // 强烈吐槽触发次数
  "complaint_level_strong": 4,
  // 强烈吐槽触发概率
  "complaint_probability_strong": 0.8,
  // 🆕 成功互动时的失败次数衰减量
  "complaint_decay_on_success": 2,
  // 🆕 时间衰减检查间隔(秒)
  "complaint_decay_check_interval": 21600,
  // 🆕 无失败时间阈值(秒)
  "complaint_decay_no_failure_threshold": 43200,
  // 🆕 时间衰减数量
  "complaint_decay_amount": 1,
  // 🆕 累积失败次数上限
  "complaint_max_accumulation": 15,
  // 【v1.1.0-模式1】启用动态时间段概率调整（普通回复）
  "enable_dynamic_reply_probability": true,
  // 【模式1】普通回复时间段配置(JSON格式)
  "reply_time_periods": "[{\"name\":\"深夜低活跃\",\"start\":\"01:00\",\"end\":\"07:30\",\"factor\":0.15},{\"name\":\"上午普通\",\"start\":\"08:00\",\"end\":\"11:30\",\"factor\":0.9},{\"name\":\"午间偏低\",\"start\":\"12:00\",\"end\":\"14:00\",\"factor\":0.6},{\"name\":\"下午普通\",\"start\":\"14:00\",\"end\":\"18:00\",\"factor\":1.0},{\"name\":\"晚间活跃\",\"start\":\"19:00\",\"end\":\"23:30\",\"factor\":1.25},{\"name\":\"夜深收敛\",\"start\":\"23:30\",\"end\":\"01:00\",\"factor\":0.45}]",
  // 【模式1】普通回复过渡时长(分钟)
  "reply_time_transition_minutes": 30,
  // 【模式1】最低概率系数限制
  "reply_time_min_factor": 0.1,
  // 【模式1】最高概率系数限制
  "reply_time_max_factor": 2.0,
  // 【模式1】使用自然曲线过渡
  "reply_time_use_smooth_curve": true,
  // 🔒 启用概率硬性限制（一键简化功能）
  "enable_probability_hard_limit": false,
  // 🔒 概率最小值限制
  "probability_min_limit": 1.0,
  // 🔒 概率最大值限制
  "probability_max_limit": 1.0,
  // 📉 启用回复密度限制
  "enable_reply_density_limit": false,
  // 📉 密度检测窗口时长(秒)
  "reply_density_window_seconds": 300,
  // 📉 窗口内最大回复次数（硬限）
  "reply_density_max_replies": 4,
  // 📉 软限制比例（衰减起始点）
  "reply_density_soft_limit_ratio": 0.6,
  // 📉 向读空气AI注入密度提示
  "reply_density_ai_hint": false,
  // 💎 启用消息质量预判
  "enable_message_quality_scoring": true,
  // 💎 疑问句概率提升幅度
  "message_quality_question_boost": 0.15,
  // 💎 水消息概率降低幅度
  "message_quality_water_reduce": 0.08,
  // 💎 水消息词列表（整句完整匹配）
  "message_quality_water_words": ["哈", "哈哈", "哈哈哈", "hh", "hhh", "hhhh", "嗯", "嗯嗯", "哦", "哦哦", "噢", "啊", "呃", "额", "好", "好的", "好吧", "行", "对", "是的", "是", "ok", "OK", "Ok", "6", "66", "666", "6666", "牛", "草", "笑死", "确实", "真的假的", "离谱", "无语", "emmm", "emm", "嗯嗯嗯", "哦哦哦", "233", "2333", "23333", "www", "哈哈哈哈", "呵呵", "嘻嘻", "嘿嘿", "嗯呢", "好好", "哇", "哦豁", "...", "……"],
  // 💎 疑问词列表（包含匹配）
  "message_quality_question_words": ["吗", "呢", "么", "嘛", "咋", "啥", "怎么", "怎样", "怎办", "咋整", "什么", "为什么", "为啥", "如何", "哪里", "哪儿", "哪个", "哪些", "谁", "几", "多少", "是不是", "能不能", "可不可以", "有没有", "会不会", "行不行", "好不好", "对不对", "请问", "求助", "帮我", "告诉我", "怎么回事", "什么意思", "啥意思", "不懂", "不会", "求教", "请教"],
  // 【v1.1.0-模式2】启用动态时间段概率调整（主动对话）
  "enable_dynamic_proactive_probability": true,
  // 【模式2】主动对话时间段配置(JSON格式)
  "proactive_time_periods": "[{\"name\":\"深夜完全休眠\",\"start\":\"00:30\",\"end\":\"07:30\",\"factor\":0.0},{\"name\":\"白天低主动\",\"start\":\"08:00\",\"end\":\"18:00\",\"factor\":0.6},{\"name\":\"晚间较自然\",\"start\":\"19:00\",\"end\":\"22:30\",\"factor\":1.1},{\"name\":\"深夜收敛\",\"start\":\"22:30\",\"end\":\"00:30\",\"factor\":0.25}]",
  // 【模式2】主动对话过渡时长(分钟)
  "proactive_time_transition_minutes": 45,
  // 【模式2】最低概率系数限制
  "proactive_time_min_factor": 0.0,
  // 【模式2】最高概率系数限制
  "proactive_time_max_factor": 2.0,
  // 【模式2】使用自然曲线过渡
  "proactive_time_use_smooth_curve": true,
  // 🎭 启用拟人增强模式
  "enable_humanize_mode": true,
  // 静默模式触发阈值
  "humanize_silent_mode_threshold": 3,
  // 静默模式最长持续时间(秒)
  "humanize_silent_max_duration": 600,
  // 静默模式最大消息数
  "humanize_silent_max_messages": 8,
  // 启用动态消息阈值
  "humanize_enable_dynamic_threshold": true,
  // 基础消息阈值
  "humanize_base_message_threshold": 1,
  // 最大消息阈值
  "humanize_max_message_threshold": 3,
  // 在提示词中包含历史决策
  "humanize_include_decision_history": true,
  // 兴趣话题关键词列表
  "humanize_interest_keywords": [],
  // 兴趣话题概率提升值
  "humanize_interest_boost_probability": 0.25,
  // 🧹 输出规则只控制实际发送的正文，按需填写
  "enable_output_content_filter": true,
  // 输出内容过滤规则列表
  "output_content_filter_rules": [],
  // 🧹 保存规则单独控制对话和插件历史，按需填写
  "enable_save_content_filter": true,
  // 保存内容过滤规则列表
  "save_content_filter_rules": [],
  // 🆕 启用群聊等待窗口
  "enable_group_wait_window": true,
  // ⏳ 等待窗口超时时间(毫秒)
  "group_wait_window_timeout_ms": 8000,
  // ⏳ 等待窗口最大额外消息数
  "group_wait_window_max_extra_messages": 3,
  // ⏳ 等待窗口最大并发用户数
  "group_wait_window_max_users": 4,
  // ⏳ 等待窗口注意力修正衰减值
  "group_wait_window_attention_decay_per_msg": 0.05,
  // ⏳ @消息窗口行为模式
  "group_wait_window_at_mode": "force_close",
  // ⏳ @合并名单模式
  "group_wait_window_merge_at_list_mode": "blacklist",
  // ⏳ @合并用户名单
  "group_wait_window_merge_at_user_list": [],
  // ⏳ 关键词消息窗口行为模式
  "group_wait_window_keyword_mode": "intercept",
  // ⏳ 戳一戳窗口行为模式
  "group_wait_window_poke_mode": "bypass",
  // 🔄 启用AI重复消息拦截
  "enable_duplicate_filter": true,
  // 🔢 重复检测参考消息条数
  "duplicate_filter_check_count": 5,
  // ⏰ 启用重复检测时效性判断
  "enable_duplicate_time_limit": true,
  // ⏱️ 重复检测时效(秒)
  "duplicate_filter_time_limit": 1800,
  // 🔘 启用私信功能
  "enable_private_chat": false
}
```

</details>

- 示例采用 `smart`，新装默认仍是 `legacy`。注意力模式按用户调节回复倾向，传统模式使用 `after_reply_probability` 和 `probability_duration`。
- `decision_ai_provider_id` 留空使用会话默认提供商。判断、图转文、主动生成各有备用提供商配置。图转文未配置主提供商时走多模态直传，请确认回复模型支持图片。
- `trigger_keywords` 和 `blacklist_keywords` 区分大小写，`humanize_interest_keywords` 不区分大小写。实际触发还要结合智能关键词、等待窗口及其他过滤设置。
- 开启 [图片描述缓存](docs/CONFIG_REFERENCE.md#图片处理) 后，字节相同的图片换了临时路径也能复用已有描述。普通待转存消息保留文字和描述，同一等待窗口或 Smart 批次的图片仍随本轮请求传递。
- 主动发言中如有未被表情插件处理的 `&&happy&&`，可以按需设置[输出和保存过滤](docs/CONFIG_REFERENCE.md#内容过滤)。两套开关各自生效，默认没有表情标签规则。
- 建议平时关闭详细日志和推理日志。分享故障记录前，请移除群消息、账号、访问地址、签名链接、配置、密码和动态码。

## 并发处理机制

`legacy` 逐轮处理，`smart` 会将同一会话短时间内到达的追加消息交给最先到达的主消息一起判断。两种模式都在普通回复开始前确认顺序，发生等待时重新读取上下文。默认等待预算为 `10 × 1 秒`，可通过 `concurrent_wait_max_loops` 和 `concurrent_wait_interval` 调节。超时消息转入缓存，不会越过前一轮开始第二次生成。

### Smart 与群聊等待窗口

等待窗口按同一发送者收集连续消息，Smart 可以感知同群其他发送者的追加内容。Smart 采用独立的批次快照。同一批次可以展示多个窗口的信息，转缓存、写入和清理仍按会话、发送者及窗口令牌进行。被吸收的消息不会重复交给默认模型。

主动对话和冷群缓存写入也会检查当前会话是否被占用。前一轮释放后重新判断是否满足条件。更详细的示例见 [群聊等待窗口](docs/CONFIG_REFERENCE.md#群聊等待窗口)。

### 判断型AI与人格的独立控制

现在三个判断型AI都支持各自独立控制是否包含人格，以及可选地指定一个"只给这个判断AI使用的人格"：

- **读空气AI**：判断当前消息该不该回复
- **主动对话判断AI**：判断当前时机适不适合主动开口
- **频率判断AI**：判断整体发言频率是正常、过多还是过少

默认行为不变：这三个判断型AI默认仍会跟随**当前会话当前生效的人格**。

但如果你的某个人格写得更偏"角色扮演"或强情绪表达，导致判断型AI容易把自己理解成正在演角色，而不是做纯判断任务，就可以：

1. 保持默认的回复生成AI不变
2. 只对这三个判断型AI单独关闭人格注入，或单独指定一个更适合做判断的人格

#### 为什么只有这三个AI支持独立人格？

因为它们的职责都是"做判断"，而不是"直接生成要发出去的话"。

- **判断型AI** 更容易被强角色设定带偏
- **回复生成AI / 主动对话生成AI** 的职责本来就是直接按当前会话人格说话，所以它们仍应该跟随当前会话当前生效的人格

#### 留空和填写人格名分别代表什么？

- **留空**：继续使用当前会话当前生效的人格（推荐，最安全，也能自动跟随会话切换）
- **填写完整人格名**：只让这个判断AI固定使用该人格

⚠️ 必须填写**完整人格名称**，否则会检测不到。若检测不到，系统会自动回退到当前会话人格，不会导致插件崩溃。

#### 回复生成AI的人格现在怎么取？

回复生成AI和主动对话生成AI仍然按**当前会话当前生效的人格**运行，并且每次调用都会重新获取一次人格，因此当你在 AstrBot 里切换会话人格后，后续生成也会立刻跟着切换。

### 回复与主动对话提示词

`decision_ai_extra_prompt` 用来调整是否参与，`reply_ai_extra_prompt` 和 `proactive_prompt` 用来约束最终发言。不要在最终发言提示词里要求模型复述判断过程、内部规则或工具调用细节。对话历史只用于提供上下文，模型服务商的缓存费用和实际命中比例以其统计为准。

### 记忆插件支持

| 插件 | 模式 | 特性 |
|------|------|------|
| [astrbot_plugin_livingmemory](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory) | LivingMemory | 混合检索、智能总结、自动遗忘、会话隔离、人格隔离 |
| [strbot_plugin_play_sy](https://github.com/kjqwer/strbot_plugin_play_sy) | Legacy | 传统记忆模式，兼容旧版，稳定性高 |

> **推荐**：`memory_plugin_mode` 保持默认 `"auto"`，安装任意一个记忆插件即可自动适配。两个都安装时优先使用 LivingMemory，都未安装时自动跳过不会报错。

## 更新日志

### V1.2.4

- **平台兼容**　将标准版和桌面版的 AstrBot 后端最低版本提高到 4.30.5。修复插件加载、事件参数和配置路径问题。插件面板与平台管理页端口冲突时，群聊仍可用。
- **群聊名单**　AstrBot 插件配置和 Web 面板都能切换黑白名单。原群号保留，默认按白名单生效。两种模式下，空名单都允许全部群聊。
- **多机器人与顺序**　同群多个机器人分别接收消息，准确识别被 @ 的账号。慢回复不会被后来的消息抢先，用户主动重复发送的消息仍会保留。
- **历史与重置**　修复等待窗口保存失败、姓名和时间重复、UTC 时间偏移及重置后旧消息再次出现的问题。分段发送时只记录确认送达的部分。
- **图片与引用**　修复引用图片、窗口内后发图片、合并转发和第三方改写请求时的漏图问题。引用分享卡片时保留可读摘要。
- **图片缓存**　修复临时路径变化导致同图重复识别的问题。消息退回普通缓存时清除本条原图路径，保留描述和其他正文。
- **主动对话**　发送和保存分别执行各自的过滤规则，官方会话与插件自定义历史使用相同的保存正文。未新增默认过滤规则。
- **人格与回复**　按当前会话使用人格和已授权工具。区分明确不回复、空结果与格式错误，减少伪引用和思考内容外显。
- **Web 安全**　可在 AstrBot 传统插件配置中开启动态口令二次验证。Web 面板只显示二次验证的开关状态，下载的配置不含密钥。新装时面板默认关闭，监听地址默认为本机。

感谢 [@kyo-zzz](https://github.com/kyo-zzz) 提交主动发言表情标记（[PR #80](https://github.com/Him666233/astrbot_plugin_group_chat_plus/pull/80)）和引用新图时混入旧图（[PR #81](https://github.com/Him666233/astrbot_plugin_group_chat_plus/pull/81)）的复现场景与建议。详见[核验结果和修复范围](CHANGELOG.md#主动发言与图片缓存)。

感谢大家提交问题、复现步骤和 PR。按群设置回复概率、按人格配置关键词、连续对话判断和面板嵌入等新功能建议会在 2.0 中评估，1.0 不再加入这些功能。

[升级前请检查](CHANGELOG.md#升级前请检查) · [逐项修复与贡献者](CHANGELOG.md#社区致谢与问题来源) · [留给 2.0 评估的建议](CHANGELOG.md#留给-20-评估的建议) · [完整历史](CHANGELOG.md#历史版本)

## 贡献与反馈

欢迎在 [GitHub Issues](https://github.com/Him666233/astrbot_plugin_group_chat_plus/issues) 反馈可复现的 1.0 故障。请附 AstrBot 版本、插件安装来源、适配器、脱敏后的操作步骤、期望和实际结果。涉及管理权限或敏感数据时请先私下联系维护者，不要公开完整配置、认证文件或消息记录。

## 🚨 重要声明：防盗版与安全警告

> **本插件完全免费且开源，不会以任何形式进行商业收费！**
>
> 近期我们发现有人疑似在其他渠道贩卖本插件。在此郑重声明：
>
> - 本插件**永久免费、开源**，不存在任何付费版本，不会进行任何商业性收费行为
> - **唯一官方开源仓库**：[GitHub - Him666233/astrbot_plugin_group_chat_plus](https://github.com/Him666233/astrbot_plugin_group_chat_plus)
> - **唯一官方获取渠道**：上述 GitHub 仓库 及 内部内测交流群（QQ群：1021544792）
> - 从其他渠道获取到的版本**可能被篡改并包含恶意代码或病毒**，请务必通过官方渠道获取，保障自身安全
>
> **如果有人向你收费或在非官方渠道分发本插件，请提高警惕！**

## ❤️ 支持作者（自愿捐款）

> 本插件由个人开发者用爱发电、投入大量精力独立维护，开发与持续更新压力不小。如果你觉得这个插件对你有帮助，欢迎自愿捐款支持作者，让作者有更多动力继续维护和改进。

**⚠️ 重要声明：**

- **捐款完全自愿** — 捐不捐功能完全一样，不会有任何功能差异或特殊对待，纯粹是对作者的支持和认可
- **官方唯一捐款渠道**：[爱发电 (Afdian) — afdian.com/a/chat_plus](https://afdian.com/a/chat_plus)
- **内部交流群**：QQ群 **1021544792**（可在群内直接联系作者本人）
- **⚠️ 防骗警告**：除上述爱发电链接和 QQ 群内与作者本人直接联系外，**任何其他渠道声称代表本插件接受捐款的皆为骗子**，请务必提高警惕，谨防上当受骗

## 📜 许可证

本项目采用 **AGPL-3.0 License** 开源协议。

---

## 🙏 致谢

感谢提交问题、补充复现步骤和撰写方案的社区贡献者。可按问题查阅[本版署名与原始讨论](CHANGELOG.md#社区致谢与问题来源)，以及[交给 2.0 评估的社区建议](CHANGELOG.md#留给-20-评估的建议)。

### 灵感来源

> 本插件的开发从以下开源项目中获得了灵感，特此感谢。我们并未直接使用其代码，但借鉴了其优秀的功能设计：

- [astrbot_plugin_SpectreCore](https://github.com/23q3/astrbot_plugin_SpectreCore) — 作者：23q3
- [MaiBot](https://github.com/MaiM-with-u/MaiBot) — 作者：Mai.To.The.Gate 组织及众多贡献者

### 记忆插件

> 本插件支持两种记忆插件，优秀的记忆系统让AI的判断和回复更加智能，特此感谢：

- **智能：** [astrbot_plugin_livingmemory](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory) — 作者：lxfight's Astrbot Plugins 组织及众多贡献者
- **传统(推荐)：** [strbot_plugin_play_sy](https://github.com/kjqwer/strbot_plugin_play_sy) — 作者：kjqwdw

### 其他

- [astrbot_plugin_restart](https://github.com/Zhalslar/astrbot_plugin_restart) — 早期版本重启功能参考，作者：Zhalslar
- [AstrBot](https://github.com/AstrBotDevs/AstrBot) — 优秀的Bot框架

---

## 👤 作者

**Him666233** — [@Him666233](https://github.com/Him666233)

---

## ⭐ Star History

如果这个插件对你有帮助，请给个Star支持一下！

[![Star History Chart](https://api.star-history.com/svg?repos=Him666233/astrbot_plugin_group_chat_plus&type=Date)](https://star-history.com/#Him666233/astrbot_plugin_group_chat_plus&Date)

---

<div align="center">

Made with ❤️ by Him666233

</div>
