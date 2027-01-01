# 项目结构说明

> 自 V1.2.4 起，Chat Plus 1.0 系列进入维护阶段。后续更新仅限于缺陷修复、安全维护和平台适配，不再新增功能。2.0 重构版接替 1.0 成为主线版本。

本文按插件源码、AstrBot 4.30.5 和 Desktop 4.30.5 的启动方式整理，私聊功能尚未完成。源码核对范围不包含实际账号收发、模型效果或桌面安装包运行验收。

[← 返回 README](../README.md) | [深度指南与常见问题](ARCHITECTURE.md) | [消息工作流程](MESSAGE_WORKFLOW.md) | [配置项参考](CONFIG_REFERENCE.md) | [桌面端兼容](DESKTOP_COMPATIBILITY.md)

---

## 目录结构总览

```
astrbot_plugin_group_chat_plus/
│
├── main.py                     # 插件主入口
├── metadata.yaml               # 插件元数据
├── _conf_schema.json           # AstrBot 配置项定义
├── requirements.txt            # Python 依赖
├── logo.png                    # 插件标识
├── README.md                   # 项目说明
├── CHANGELOG.md                # 更新日志
├── LICENSE                     # AGPL-3.0 许可证
│
├── docs/                       # 📖 文档目录
│   ├── ARCHITECTURE.md         # 架构与常见问题
│   ├── MESSAGE_WORKFLOW.md     # 消息工作流程详解
│   ├── CONFIG_REFERENCE.md     # 配置项完整参考
│   ├── DESKTOP_COMPATIBILITY.md # AstrBot 桌面端兼容说明
│   └── PROJECT_STRUCTURE.md    # 本文件
│
├── compat_api/                 # 🔌 兼容 API 适配层
│   ├── __init__.py
│   └── astrbot_api/            # AstrBot API 兼容入口
│       ├── __init__.py
│       ├── astrbot_api_main.py # AstrBot API 聚合导出
│       └── blocks/             # 原子化兼容分块
│           ├── __init__.py
│           ├── public_api.py   # 公开 API 与旧路径回退
│           └── internal_loaders.py # 内部增强 API 延迟加载
│
├── web/                        # 🖥️ Web 管理面板
│   ├── __init__.py             # 面板依赖和认证记录的异常类型
│   ├── dashboard_port.py       # 检查与 AstrBot 管理页的端口冲突
│   ├── server.py               # HTTP 服务器（路由/中间件/API）
│   ├── auth.py                 # 认证模块（密码、JWT、会话）
│   ├── two_factor.py            # 可选 TOTP 二次验证
│   ├── secure_storage.py        # 配置与认证状态文件写入
│   ├── security.py             # 安全管理器（防护/封禁/日志）
│   ├── templates/              # HTML 页面模板
│   │   ├── login.html          # 登录页
│   │   ├── panel.html          # 管理面板页
│   │   └── error.html          # 错误/拦截页
│   └── static/                 # 前端静态资源
│       ├── css/                # 样式文件
│       │   ├── main.css        # 主题系统（亮/暗色）
│       │   ├── login.css       # 登录页样式
│       │   ├── config-panel.css # 配置编辑器样式
│       │   ├── charts.css      # 图表样式
│       │   └── tech-tree.css   # 技术树样式
│       ├── img/logo.png         # 面板标识
│       └── js/                 # JavaScript 模块
│           ├── api.js          # HTTP 客户端与同源会话
│           ├── app.js          # 面板入口
│           ├── bg-animation.js  # 页面背景动画
│           ├── charts.js       # 统计图表
│           ├── config-editor.js # 配置可视化编辑器
│           ├── flow-data.js    # 消息流程可视化数据
│           ├── prompt-data.js  # 系统提示词模板数据
│           ├── session-mgr.js  # 会话管理
│           ├── tech-tree.js    # 技术树可视化
│           └── utils.js        # 通用工具函数
│
├── utils/                      # 🧩 群聊工具模块
│   ├── __init__.py             # 模块导出
│   ├── group_policy.py         # 群聊总开关及黑白名单
│   ├── session_scope.py        # 本地状态键、原始群号和原生消息身份
│   ├── smart_concurrent_manager.py # Smart 消息合批
│   ├── reply_order.py          # 同账号同会话的普通回复排队
│   ├── reply_delivery.py       # 发送结果与正文确认
│   ├── reply_output.py         # 清理模型误输出的协议标记
│   ├── history_record.py       # 历史记录身份、时间、并发保存与合并
│   ├── group_role_resolver.py  # 群成员角色
│   ├── identity_prompt.py      # 机器人账号和聊天环境提示
│   ├── persona_selection.py    # 会话人格和工具选择
│   ├── agent_integration.py    # 平台技能与子代理协作
│   ├── ai_fallback.py          # 直连模型的备用提供商
│   ├── proactive_session.py    # 主动对话事件和路由解析
│   ├── media_chain.py          # 本轮媒体视图
│   ├── onebot_media.py         # 按当前账号和会话补取 OneBot 附件
│   ├── share_card.py           # 分享卡片字段提取
│   ├── probability_manager.py  # 概率管理器
│   ├── decision_ai.py          # AI 决策（读空气）
│   ├── reply_handler.py        # AI 回复生成
│   ├── message_processor.py    # 消息元数据注入
│   ├── context_manager.py      # 上下文管理器
│   ├── image_handler.py        # 多媒体处理（图片/视频/语音/文件）
│   ├── image_description_cache.py # 图片描述缓存
│   ├── keyword_checker.py      # 关键词检测
│   ├── message_cleaner.py      # 历史消息清洗
│   ├── attention_manager.py    # 注意力机制
│   ├── mood_tracker.py         # 情绪追踪
│   ├── proactive_chat_manager.py # 主动对话
│   ├── humanize_mode.py        # 拟人模式
│   ├── emoji_detector.py       # 表情检测
│   ├── frequency_adjuster.py   # 频率调整
│   ├── typing_simulator.py     # 打字延迟模拟
│   ├── typo_generator.py       # 打字错误生成
│   ├── time_period_manager.py  # 时段概率管理
│   ├── forward_message_parser.py # 公共转发消息解析内核
│   ├── welcome_message_parser.py # 欢迎消息解析
│   ├── memory_injector.py      # 长期记忆注入
│   ├── tools_reminder.py       # 工具提示
│   ├── system_prompt_rewriter.py # system_prompt 兼容增强与保守回退
│   ├── platform_ltm_helper.py  # 平台图片说明提取
│   ├── cooldown_manager.py     # 注意力冷却
│   ├── message_cache_manager.py # 待处理消息缓存
│   ├── content_filter.py       # 内容过滤器
│   ├── ai_response_filter.py   # AI 回复验证
│   ├── ai_error_formatter.py   # AI 错误格式化（识别服务商故障/网络问题/HTML错误页）
│   ├── message_quality_scorer.py # 消息质量预判
│   ├── reply_density_manager.py # 回复密度限制
│   └── _session_guard.py       # 运行时标记与采样日志
│
└── private_chat/               # ⚠️ 私聊模块（未完成，默认关闭）
    ├── __init__.py
    ├── README-WARNING.md       # 私聊模块维护范围
    ├── private_chat_main.py    # 私聊主处理器
    └── private_chat_utils/     # 私聊工具模块
        ├── __init__.py
        └── ...                # 下文列出私聊工具文件
```

---

## 根目录文件

### main.py — 插件主入口

`ChatPlus` 继承 AstrBot 的 `Star`。平台通过元数据和入口注册插件，并在构造时传入上下文与配置。`initialize()` 按开关启动后台任务、注意力衰减和 Web 服务，`terminate()` 在停用或重载时回收资源。

| 入口 | 维护时要检查的行为 |
|---|---|
| `command_filter_handler()`、`on_group_message()` | 接受平台附加参数。群消息先按总开关与名单筛选，再登记来源 ID、到达顺序及平台实例信息。指令、已处理消息和不适用的触发按路径退出 |
| `_process_message()` | 协调内容解析、概率、等待窗口、Smart 合批、历史、决策和普通回复。相同账号和完整会话内按到达顺序等待，等待超时的输入转缓存，不越过前一轮生成回复 |
| `on_llm_request()` | 只处理本插件标记的请求。恢复完整上下文，处理人格、长期记忆、技能和工具提示，保留其他插件在短消息阶段加入的内容 |
| `on_agent_begin()` | 平台提供此钩子且本轮满足条件时，补充主会话的子代理能力 |
| `on_llm_response()`、`on_agent_done()` | 前者清理本插件非工具响应中的误输出标记。4.30.5 以主 Agent 结束钩子判定本轮结束，忽略子代理结束事件。缺少结束钩子的旧平台使用响应回调兼容分支 |
| `on_decorating_result()`、`after_message_sent()` | 输出过滤、查重并跟踪本轮发送。按发送结果累计正文，区分已生成和已发送。无最终文本等收尾路径只补存此前已确认的片段，平台发送调用成功仍不代表收件端已读 |
| `on_private_message()` | 私聊独立入口，受私聊开关控制，详见下文的维护范围说明 |
| `reload_chat_plus()` | 使用当前插件的元数据名请求平台重载，只影响 Chat Plus。Web 在返回响应后执行重载 |

### metadata.yaml — 插件元数据

插件标识为 `astrbot_plugin_group_chat_plus`。版本、作者和 AstrBot 声明范围以 [metadata.yaml](../metadata.yaml) 为准。平台按名称首次加载时还会核对插件目录名。实际兼容范围应结合部署版本验证。

### _conf_schema.json — 配置定义

AstrBot 根据配置定义提供默认值、字段类型、说明、选项和提示。插件运行时读取平台传入的配置。Web 编辑器使用服务端筛选后的定义与只读键集合，写入时由后端独立校验。

群聊入口和主动对话共用 `GroupPolicy`。`enable_group_chat` 总开关优先，`enabled_groups_mode` 默认 `whitelist`，也可选 `blacklist`。沿用 `enabled_groups` 中的原群号或完整消息来源，切换模式保留原列表。名单为空时两种模式均允许所有群，已有功能的独立名单只能进一步收窄范围。传统配置和插件 Web 都能编辑群聊名单。

### requirements.txt — 依赖

插件声明 `argon2-cffi` 和 `pyotp`。AstrBot 4.30.5 已声明 `aiohttp` 与 `pyotp`。桌面安装包使用内置 Python，插件依赖需安装在后端可用的环境中。见[依赖恢复](DESKTOP_COMPATIBILITY.md#迁移后如何恢复-web-依赖)。

---

## compat_api/ — 兼容 API 适配层

群聊和私聊共享部分 AstrBot 导入与旧版回退。兼容包涵盖常用类型和可选加载器。具体平台能力仍有专用调用点，例如 `utils/agent_integration.py`、`utils/proactive_session.py` 和 `main.py` 中的重载方法。

### 目录职责

| 文件 | 说明 |
|------|------|
| `compat_api/__init__.py` | 插件级兼容 API 包入口 |
| `compat_api/astrbot_api/__init__.py` | AstrBot API 兼容包入口，统一转出主聚合文件 |
| `compat_api/astrbot_api/astrbot_api_main.py` | 聚合导出文件，只负责拼接各个原子分块，不直接承载具体兼容逻辑 |
| `compat_api/astrbot_api/blocks/public_api.py` | AstrBot 公开 API 与旧路径回退导入。优先使用公开入口，必要时回退到旧版或内部路径，集中导出 `AstrMessageEvent`、`MessageChain`、`ProviderRequest`、`LLMResponse`、`Context`、`StarTools`、消息组件和 `logger` 等常用对象 |
| `compat_api/astrbot_api/blocks/internal_loaders.py` | AstrBot 内部增强 API 的可选延迟加载器。只放高风险内部能力，调用方必须接受返回 `None` 并执行降级逻辑，避免平台内部路径变动时影响插件基础加载 |

### 使用原则

- 常用事件、消息组件与 Provider 请求类型优先从平台公开 API 获取。`public_api.py` 保留旧导出路径，部分可选组件缺失时取值为 `None`。
- `internal_loaders.py` 延迟加载处理器注册表、事件钩子、OneBot 类、技能辅助函数和工具提示模板。调用方应分别处理能力缺失与空返回。平台内部接口随版本变化，旧版回退不代表逐版兼容性保证。
- `main.py` 优先调用 `Context.reload_star("astrbot_plugin_group_chat_plus")`。缺少公开入口时才尝试旧版 `context._star_manager.reload(name)`。两条路径均指定本插件，失败时由管理员检查平台插件日志。
- `get_platform_name()` 是适配器类型，`get_platform_id()` 才是实例 ID。消息发送保留平台原始 `unified_msg_origin` 和账号，不把本地缓存键交给平台投递。详见[消息工作流程](MESSAGE_WORKFLOW.md)。

---

## web/ — Web 管理面板

面板默认关闭。首次安装或未配置地址时使用 `127.0.0.1:1451`，已有显式监听配置保留。请通过 AstrBot 传统插件配置管理监听地址和登录保护。操作步骤见[首次访问和恢复密码](DESKTOP_COMPATIBILITY.md#首次访问和恢复密码)。

### dashboard_port.py — 管理页端口检查

`ChatPlus.initialize()` 在加载 Web 服务前调用 `dashboard_port_conflict()`。它按平台优先级读取环境变量和全局配置，比较管理页回环探测、监听地址和端口，不连接网络。若冲突，仅跳过插件面板，不重置密码。关闭平台管理页后不再预留该端口。详见[端口冲突处理](DESKTOP_COMPATIBILITY.md#端口冲突处理)。

### server.py — HTTP 服务器

`WebPanelServer` 基于 `aiohttp`，负责路由、中间件、静态资源和后台任务。`_setup_routes()` 集中注册端点。面板与 AstrBot 仪表盘分别监听、分别认证。

`_get_config_file_path()` 优先采用 `config.config_path`，在 4.30.5 下可回退至平台配置目录和实际插件目录名。`_prepare_visible_config()` 在查看和下载时移除二次验证密钥，使用 `main.py` 本次检测的启动标记。`desktop_mode` 只改变显示模式，不改标记或配置路径。

| 路由 | 处理范围 |
|---|---|
| `/`、`/error`、`/panel` | 登录、错误提示和受保护的管理页面。公共静态资源与面板专用资源分别挂载在 `/static/`、`/panel/static/` |
| `/api/auth/*` | `login`、`status`、`change-password`、`verify`、`heartbeat`、`logout`。临时密码阶段仅开放改密等必要操作，不授予管理权限 |
| `GET /api/config` | 返回筛选后的配置定义、实际值、`readonly_keys` 和 `desktop_info`。可查看二次验证启用状态，响应中不包含 TOTP 密钥 |
| `PUT /api/config`、`POST /api/config/reload` | 校验字段、类型、选项和只读限制。前者保存，后者可附带 `config` 对象并安排延迟重载。受保护项不会通过批量更新写入 |
| `GET /api/config/download` | 导出配置时删除 `web_panel_2fa_secret`。其他配置仍可能含私有信息，请勿公开上传 |
| `/api/data/*`、`/api/session/*` | 状态与统计、会话列表、历史读取和编辑、会话清理及图片缓存管理。编辑插件本地历史不会同步修改平台数据库 |
| `/api/commands/*` | 插件重置、单会话重置、图片缓存清理和操作状态。命令只支持重载本插件 |
| `/api/security/*` | 访问日志、封禁、备注和 IP 访问控制。`PUT /api/security/ip-config` 仅更新访问模式与名单 |
| `/api/files/*` | 仅在插件数据目录内管理允许访问的文件。服务端检查路径、链接和敏感文件名，排除 `web_data`、认证与日志文件等 |

- 中间件执行路径检查、IP 访问控制、登录与会话检查、写请求来源校验和限速。响应使用 CSP 随机数、禁止嵌入、内容类型保护和缓存限制。默认不信任转发头，回环连接也遵守这一设置。
- `_WEB_CONFIG_READONLY_KEYS` 在服务端限制面板开关、地址、端口、密码重置、二次验证、代理信任、IP 绑定、受保护 IP、心跳与登录失败限制等配置。私聊相关的只读键另由 `_PRIVATE_CHAT_READONLY_KEYS` 汇入。前端按同一只读集合锁定显示。
- 重载操作先返回响应，再调用 `reload_chat_plus()`。任务已安排和插件已加载成功是两个不同阶段，后者请结合 AstrBot 插件状态及日志确认。

### auth.py — 认证与会话

- `prepare_web_auth()` 在认证数据迁移和初始化前检查 Argon2 及二次验证配置。新密码使用 Argon2id，旧 PBKDF2-SHA256 记录在完整登录成功后升级。认证组件或密码记录异常时，登录和改密接口返回 503，不累计为密码错误。
- 首次初始化或重置会生成临时随机密码，保存到 `web_data/initial_password.txt`，日志仅提示位置。必须换成不同的新密码。成功改密后删除临时文件并撤销旧会话。
- 浏览器使用 HttpOnly、SameSite=Strict 的 `gcp_token` Cookie，HTTPS 下带 Secure。服务端检查 JWT、令牌版本、会话表和有效期，按设置校验 IP。旧认证文件中的签名密钥会迁至单独文件。
- 常规重载更新令牌版本并撤销旧会话。由 Web 发起的近期重载仅在标记有效且二次验证状态一致时保留会话。

### two_factor.py 与 secure_storage.py

- `TwoFactor` 从 AstrBot 插件配置读取 `web_panel_2fa_enabled`、`web_panel_2fa_secret`，默认关闭。启用后使用 32 个 Base32 字符的密钥，密码通过后再校验 6 位、30 秒周期的 TOTP。检查相邻时间步并记录已用时间步，另有限制动态码失败次数的窗口。密钥无效时停止启动面板。密码重置保留二次验证。
- `secure_storage.py` 提供 `atomic_write()`、`save_json()`。先在目标目录内写临时文件并刷盘，再替换正式文件。传入原始内容快照时，写入前检查文件是否已被其他操作修改。

### security.py — 访问控制与日志

- `SecurityManager` 管理 IP 名单、手动与自动封禁、失败计数和访问日志。保护 IP 与登录凭据分别检查。
- `BruteForceTracker` 根据配置跟踪登录失败和分级锁定。防爬虫与请求频率设置区分登录状态。自动刷新仍计入登录后的速率窗口，专用心跳仍需通过 IP 与令牌校验。
- 封禁和访问日志存放在插件数据目录的 `web_data/` 中。日志支持轮换、清理和按条件查询。

### templates/ — HTML 模板

| 文件 | 说明 |
|------|------|
| `login.html` | 公开登录页面，页面脚本配合 `api.js` 完成初始改密和可选的 TOTP 验证 |
| `panel.html` | 管理面板主页面，需 JWT 认证。加载各 JS 模块 |
| `error.html` | 按服务端提供的状态显示错误。封禁页只给出通用提示并轮询解封状态，不显示具体原因和时长 |

### static/css/ — 样式文件

| 文件 | 说明 |
|------|------|
| `main.css` | 主样式 + 主题系统。`:root` 定义暗色变量，`:root[data-theme="light"]` 定义亮色变量 |
| `login.css` | 登录页专用样式 |
| `config-panel.css` | 配置编辑器的复杂表单样式 |
| `charts.css` | 统计图表样式 |
| `tech-tree.css` | 技术树/功能关联图谱样式 |

### static/js/ — JavaScript 模块

| 文件 | 说明 |
|------|------|
| `api.js` | HTTP 客户端封装，同源请求携带会话 Cookie，统一处理错误和认证失效 |
| `app.js` | 管理视图、核心设置、文件、访问日志和 IP 封禁。核心设置区显示二次验证状态，登录密钥不会下发到这里 |
| `bg-animation.js` | 页面背景动画 |
| `charts.js` | 使用 Canvas 展示概览、注意力、概率、情绪和主动对话，支持手动刷新与 3 秒自动刷新 |
| `config-editor.js` | 配置可视化编辑器，根据 AstrBot 配置定义生成表单，按服务端只读集合控制编辑 |
| `flow-data.js` | 定义消息流程节点及对应配置键，包含群聊名单模式和名单内容 |
| `prompt-data.js` | 系统提示词模板的预置数据（读空气AI / 回复AI / 主动对话AI / 主动对话判断AI） |
| `session-mgr.js` | 会话管理界面（会话列表和详情页均支持 3 秒自动刷新和手动刷新，带 toast 反馈）。列表页进入详情时暂停轮询，返回时恢复。聊天记录使用增量更新保持滚动位置，编辑模式下暂停自动刷新 |
| `tech-tree.js` | 渲染流程图、配置搜索和提示词悬浮窗，支持缩放、拖动与移动端触摸，负责汇总修改并请求保存和重载 |
| `utils.js` | 通用工具函数（格式化、DOM 操作、Toast/Confirm/Prompt 弹窗，Prompt 支持 maxLength 字数限制与实时计数） |

---

## utils/ — 群聊工具模块

`main.py` 负责调度。目录内既有独立函数、实例，也有按会话管理状态的类。排查消息丢失或重复回复时，先确认来源和等待顺序，再核对生成、投递与落库。

### 群名单、会话身份与投递

| 文件 | 关键入口 | 说明 |
|---|---|---|
| `group_policy.py` | `GroupPolicy.from_config()`、`allows()` | 兼容整数群号和字符串群号，保留字符串的前导零。按原群号或完整消息来源匹配 |
| `session_scope.py` | `state_id()`、`raw_id()`、`source_id()` | 本地群状态按平台类型、实例、机器人和完整消息来源隔离。相同来源的原生 ID 用于判重，缺少 ID 时只为该事件分配标识，不用正文或时间近似合并 |
| `smart_concurrent_manager.py` | `SmartConcurrentManager` | 登记到达次序、绑定内容、认领 Smart 批次并标记已合并的消息 |
| `reply_order.py` | `ReplyOrder` | 跟踪同一会话的进入、轮到与退出。超时或取消的中间项退出时不能提前释放后续项 |
| `reply_output.py` | `clean_chain()`、`clean_text()` | 清理模型误写出的协议标记，保留真实消息组件和代码示例 |
| `reply_delivery.py` | `ReplyDelivery` | 关联本轮结果与发送调用。处理分段、语音和文字双发、转图或合并转发。部分失败时只合并可归属的成功文本片段 |
| `history_record.py` | `own_records()`、`serialize_save()`、`combine()` | 过滤历史归属、转换时间和记录结构、串行保存并按来源标识合并待处理缓存，保留正文相同但 ID 不同的记录 |
| `proactive_session.py` | `ProactiveSession` | 按实际入站来源检查实例、会话和插件启用范围。OneBot 还要核对账号及群号。原实例不可用时停止主动投递 |

### 核心决策模块

| 文件 | 关键入口 | 说明 |
|------|-----|------|
| `probability_manager.py` | `ProbabilityManager` | 管理动态概率计算，整合回复后提升、时段调整等因素 |
| `decision_ai.py` | `DecisionAI` | 构建读空气提示，按会话或独立配置选择判断人格，调用模型并解析是否回复 |
| `reply_handler.py` | `ReplyHandler` | 构建上下文，按会话选择工具。通过 `event.request_llm()` 传入当前短消息或占位文本，供其他插件检索。随后由 `on_llm_request()` 恢复本轮完整提示词 |
| `persona_selection.py` | `session_persona()`、`selected_tools()` | 根据完整会话来源和平台人格设置选择人格与工具，尊重显式关闭人格的配置 |
| `agent_integration.py` | `apply_request_capabilities()`、`bind_delegation()` | 为插件自管上下文的请求补齐可用技能与主会话的子代理协作，工具执行仍由平台管理 |
| `ai_fallback.py` | `call_ai_with_fallback()` | 仅处理直接调用模型的分支，按配置在超时、报错或空响应后尝试备用提供商 |
| `system_prompt_rewriter.py` | `SystemPromptRewriter` | 适配平台人格和长期记忆对系统提示词的包装。精确规则无法匹配时尝试轻量识别，仍不匹配则保守保留原始内容 |

### 消息处理模块

| 文件 | 关键入口 | 说明 |
|------|-----|------|
| `message_processor.py` | `MessageProcessor` | 识别结构化提及，给正文附加时间戳、发送者、戳一戳事件和全体提及等元数据。正文保留内联提及。临时的 `[戳一戳提示]` 由上下文拼接阶段另行追加 |
| `context_manager.py` | `ContextManager` | 管理历史读取、上下文格式化与保存。优先读取平台当前对话，缺少可用记录时再读取平台消息历史和已开启的自定义历史。三个读取分支均应用重置截止时间，之后合并待处理缓存。平台支持时按对话版本提交，避免覆盖更新 |
| `identity_prompt.py` | `IdentityPromptBuilder` | 为提示词提供平台账号和聊天环境信息，区分机器人账号与 AI 人格 |
| `group_role_resolver.py` | `GroupRoleResolver` | 查询并按时效缓存 OneBot 群成员角色，缺失时省略角色字段 |
| `media_chain.py` | `media_view()`、`format_reply()` | 构造本轮引用、卡片和已展开转发的媒体视图，保留原消息链 |
| `onebot_media.py` | `scoped_action()`、`recover_replies()` | 为当前 OneBot 账号补取引用附件，校验返回的消息与会话归属 |
| `share_card.py` | `render_share_card()` | 提取常见分享卡片中可读的标题、说明和链接等字段，限制原始数据进入提示词 |
| `message_cleaner.py` | `MessageCleaner` | 清理历史中的运行时提示与分隔线，提取提及、媒体、引用和戳一戳等消息组件。引用格式由 `media_chain.py` 统一处理，机器人自身标注 `(你)`，缺失内容显示 `(无法获取引用内容)`。空提及支持 `contains_ai` 和 `only_ai` 两种判定 |
| `image_handler.py` | `ImageHandler` | 处理图片转文字和多模态输入，提取视频、语音、文件和戳一戳组件的路径或占位标记，并在缓存前补齐媒体信息 |
| `image_description_cache.py` | `ImageDescriptionCache` | 按文件内容复用图片描述，协调同图并发转写和旧路径记录。主缓存文件为 `image_cache/descriptions.jsonl` |
| `forward_message_parser.py` | `ForwardMessageParser` | 群聊与私聊共用的公共转发解析内核，面向 QQ / OneBot 合并转发，支持在深度限制内展开嵌套转发，并将结果折叠为单条可读文本继续下传 |
| `welcome_message_parser.py` | `WelcomeMessageParser` | 检测新成员入群消息 |
| `keyword_checker.py` | `KeywordChecker` | 匹配触发关键词和黑名单关键词 |
| `emoji_detector.py` | `EmojiDetector` | 检测消息是否为纯表情/贴图 |
| `message_quality_scorer.py` | `MessageQualityScorer` | 判断消息质量（疑问句加权、水聊降权） |
| `content_filter.py` | `ContentFilterManager` | 由 `ContentFilterManager` 分别管理展示规则与保存规则，`ContentFilter` 实现具体过滤 |
| `ai_response_filter.py` | `AIResponseFilter` | 验证 AI 回复的有效性 |
| `ai_error_formatter.py` | `format_ai_error()` | 识别 HTTP 状态、HTML 网关错误页、上游模型空输出和网络异常，整理可读的错误摘要 |
| `platform_ltm_helper.py` | `PlatformLTMHelper` | 提取平台消息中的图片说明（caption） |

### 行为模拟模块

| 文件 | 关键入口 | 说明 |
|------|-----|------|
| `attention_manager.py` | `AttentionManager` | 多用户注意力追踪（0-1连续值），指数衰减，情绪检测，溢出效应 |
| `mood_tracker.py` | `MoodTracker` | 情绪状态追踪和检测 |
| `humanize_mode.py` | `HumanizeModeManager` | 拟人模式状态机（沉默→关注→参与），动态消息阈值 |
| `proactive_chat_manager.py` | `ProactiveChatManager` | 跟踪群聊沉默时间，结合名单和会话状态判断主动对话时机。主动对话预判断可单独选择人格。发送和保存分别过滤，官方会话与插件历史共用保存正文 |
| `typing_simulator.py` | `TypingSimulator` | 根据文本长度计算打字延迟 |
| `typo_generator.py` | `TypoGenerator` | 基于拼音相似性生成自然错别字 |
| `frequency_adjuster.py` | `FrequencyAdjuster` | 分析群聊消息频率，动态调整回复频率 |
| `time_period_manager.py` | `TimePeriodManager` | 按时段调整概率，支持平滑过渡（正弦曲线） |
| `cooldown_manager.py` | `CooldownManager` | 注意力冷却机制 |

### 辅助模块

| 文件 | 关键入口 | 说明 |
|------|-----|------|
| `reply_density_manager.py` | `ReplyDensityManager` | 滑动窗口统计回复频率，实现软/硬限制 |
| `message_cache_manager.py` | `MessageCacheManager` | 管理待处理消息池与转正。普通缓存副本按实际附件清理临时图片路径 |
| `memory_injector.py` | `MemoryInjector` | 集成长期记忆插件（LivingMemory / Legacy 模式） |
| `tools_reminder.py` | `ToolsReminder` | 根据本轮 `req.func_tool` 构建提示，支持按会话插件集和人格筛选。`skills_like` 仅展示名称和描述，`full` 可展示参数。提示文本不控制工具执行 |
| `_session_guard.py` | `guard_session()`、`sample_guard()` | 运行时标记与采样日志。实际消息排队由 `ReplyOrder` 等模块负责 |

---

## private_chat/ — 私聊模块

> **私聊功能尚未完成，默认关闭。** 请参阅[私聊模块说明](../private_chat/README-WARNING.md)。维护版保留原有入口和文件，不能据此认定私聊已达到群聊的可用程度。

### 概述

`main.py` 从 `private_chat/__init__.py` 导入 `PrivateChatMain`。私聊模块有独立的开关、配置和工具，插件 Web 将相关私聊配置列为只读。私聊转发解析文件通过相对导入复用群聊公共转发解析器，修复导入路径只保证模块可被加载。实际私聊回复、主动对话和多端收发尚需专门验证。

### 文件结构

```
private_chat/
├── __init__.py
├── README-WARNING.md                 # 使用边界
├── private_chat_main.py              # 私聊主处理器（PrivateChatMain 类）
└── private_chat_utils/               # 私聊版工具模块
    ├── __init__.py
    ├── private_chat_image_handler.py          # 图片处理
    ├── private_chat_image_description_cache.py # 兼容原导入路径，复用公共图片描述缓存
    ├── private_chat_message_processor.py       # 消息元数据注入
    ├── private_chat_context_manager.py         # 上下文管理（仅自定义存储）
    ├── private_chat_emoji_detector.py          # 表情检测
    ├── private_chat_forward_message_parser.py  # 转发消息解析（兼容导出，复用公共实现）
    ├── private_chat_keyword_checker.py         # 关键词检测
    ├── private_chat_memory_injector.py         # 记忆注入
    ├── private_chat_message_cleaner.py         # 消息清洗
    ├── private_chat_mood_tracker.py            # 情绪追踪
    ├── private_chat_proactive_chat_manager.py  # 主动对话
    ├── private_chat_reply_handler.py           # 回复生成
    ├── private_chat_session_guard.py           # 会话安全
    ├── private_chat_time_period_manager.py     # 时段管理
    ├── private_chat_tools_reminder.py          # 工具提示
    ├── private_chat_typing_simulator.py        # 打字模拟
    ├── private_chat_typo_generator.py          # 打字错误
    └── private_chat_content_filter.py          # 内容过滤
```

私聊目录保留独立的消息处理、上下文和主动对话工具。`private_chat_forward_message_parser.py` 作为兼容入口复用 `utils/forward_message_parser.py` 的实现。

---

## 数据文件（运行时生成）

AstrBot 的插件配置通常位于 `<root>/data/config/astrbot_plugin_group_chat_plus_config.json`。以下路径均相对于 `StarTools.get_data_dir()` 返回的插件数据目录，通常为 `<root>/data/plugin_data/astrbot_plugin_group_chat_plus/`。具体查找方式见[路径差异](DESKTOP_COMPATIBILITY.md#路径差异)。

| 相对路径 | 产生条件与用途 |
|---|---|
| `chat_history/<平台类型>/group/<本地会话键>.json` | 启用群聊自定义存储后产生。新键包含账号和会话范围标识。旧文件只有群号时无法可靠判断归属，不要手动合并多个账号的历史 |
| `history_cutoff.json` | 记录重置后的历史读取截止点。插件读取平台当前对话、平台消息历史和自定义历史时均按截止点筛选。插件重置不删除平台数据库中的原始记录 |
| `image_cache/descriptions.jsonl` | 图片描述缓存主文件，清理时兼顾旧路径 `image_description_cache.json` |
| `cooldown_data.json` | 旧版冷却文件。启动时尝试迁移到内存，迁移成功后清理旧文件 |
| `web_data/initial_password.txt` | 初次设置或重置后供管理员本机查看，改密成功后删除 |
| `web_data/auth.json` | Web 密码哈希、算法版本和改密状态等认证信息 |
| `web_data/jwt_secret.json`、`web_data/sessions.json` | 前者保存签名密钥、令牌版本和二次验证状态，后者保存服务端会话。TOTP 原始密钥保存在 AstrBot 插件配置中 |
| `web_data/bans.json`、`web_data/access_log.jsonl` | IP 封禁及访问日志。访问记录还可能有轮换文件 |

插件目录内的 `web/static/` 是随源码分发的前端资源。运行数据、配置备份、历史聊天、认证文件和旧版遗留的 `web_data/` 均不应放入发布包。

---

## 模块关系图

下图用于定位职责。处理分支随配置和平台钩子变化，详见[消息工作流程](MESSAGE_WORKFLOW.md)。

```text
main.py / ChatPlus
├── compat_api/                  常用 AstrBot 类型、旧版导入及可选能力
├── web/dashboard_port.py        管理页端口检查
├── web/server.py                Web 服务与管理操作
│   ├── auth.py → two_factor.py  会话、密码与可选动态码
│   ├── security.py              访问控制、限速与日志
│   ├── secure_storage.py        配置和认证状态写入
│   └── templates/ + static/     登录、管理、错误页面及资源
├── private_chat/                私聊入口和独立工具，默认关闭
└── utils/                       群聊处理和共享工具
```

```text
on_group_message()
  ├── group_policy + session_scope         群聊范围、账号、会话和原生消息身份
  ├── reply_order + smart_concurrent_manager  登记到达顺序和可合批消息
  └── _process_message()
      ├── message_processor + message_cleaner   触发信息、提及与文本
      ├── media_chain + onebot_media + forward_message_parser
      │   └── image_handler + image_description_cache
      ├── probability_manager + reply_density_manager
      │   └── time_period_manager + frequency_adjuster + humanize_mode
      ├── message_cache_manager + reply_order   处理缓存、等待和超时
      ├── context_manager + history_record     按会话读取、刷新和合并
      ├── decision_ai + attention_manager + mood_tracker
      └── reply_handler → event.request_llm()
          ├── on_llm_request / on_agent_begin  上下文、人格、技能与工具
          ├── on_llm_response / on_agent_done  响应清理与主 Agent 结束
          ├── on_decorating_result             过滤、查重、打字模拟与发送跟踪
          └── after_message_sent               确认已发片段，结合结束状态保存

主动对话后台任务
  └── proactive_chat_manager → group_policy + proactive_session
      └── 检查真实来源、原平台实例及账号，生成并投递后更新会话状态
```

---

[← 返回 README](../README.md) | [深度指南与常见问题](ARCHITECTURE.md) | [消息工作流程 →](MESSAGE_WORKFLOW.md) | [配置项参考 →](CONFIG_REFERENCE.md) | [桌面端兼容 →](DESKTOP_COMPATIBILITY.md)
