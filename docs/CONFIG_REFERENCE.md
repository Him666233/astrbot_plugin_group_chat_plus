# 配置项完整参考

> 自 V1.2.4 起，Chat Plus 1.0 系列进入维护阶段。后续更新仅限于缺陷修复、安全维护和平台适配，不再新增功能。2.0 重构版接替 1.0 成为主线版本。

下表对应 [AstrBot 插件配置表](../_conf_schema.json) 中的 **355 个设置**，另有 11 个分区标题。默认值用于新装，升级沿用已有配置。长提示词和词表链接至原始定义，避免复制时改变换行、引号和转义。

[← 返回 README](../README.md) | [深度指南与常见问题](ARCHITECTURE.md) | [消息工作流程](MESSAGE_WORKFLOW.md) | [项目结构](PROJECT_STRUCTURE.md) | [桌面端兼容](DESKTOP_COMPATIBILITY.md)

## 目录

- [基础设置](#基础设置)
- [Web 管理面板](#web-管理面板)
- [桌面端兼容](#桌面端兼容)
- [概率与决策系统](#概率与决策系统)
- [消息格式与上下文](#消息格式与上下文)
- [身份提示](#身份提示)
- [消息缓存](#消息缓存)
- [图片处理](#图片处理)
- [关键词系统](#关键词系统)
- [用户黑名单](#用户黑名单)
- [指令过滤](#指令过滤)
- [@消息处理](#消息处理)
- [戳一戳系统](#戳一戳系统)
- [转发消息解析](#转发消息解析)
- [欢迎消息解析](#欢迎消息解析)
- [群聊等待窗口](#群聊等待窗口)
- [表情过滤](#表情过滤)
- [消息质量预判](#消息质量预判)
- [回复密度限制](#回复密度限制)
- [注意力机制](#注意力机制)
- [对话疲劳](#对话疲劳)
- [动态时段概率](#动态时段概率)
- [拟人模式](#拟人模式)
- [主动对话](#主动对话)
- [自适应互动评分](#自适应互动评分)
- [主动对话时段概率](#主动对话时段概率)
- [吐槽系统](#吐槽系统)
- [情绪系统](#情绪系统)
- [频率调整器](#频率调整器)
- [打字模拟](#打字模拟)
- [打字错误生成](#打字错误生成)
- [重复过滤](#重复过滤)
- [记忆系统](#记忆系统)
- [工具提示](#工具提示)
- [内容过滤](#内容过滤)
- [回复生成](#回复生成)
- [历史管理指令](#历史管理指令)
- [私聊功能（未完成）](#私聊功能未完成)

## 基础设置

总开关关闭时，Chat Plus 不参与群聊。名单只限制本插件，AstrBot 内置回复与其他插件各自按其设置运行。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_group_chat` | bool | `true` | 控制群聊增强、读空气和主动对话。关闭后这些功能不运行。开启后，先按下方群聊名单模式和名单筛选，再检查各功能自己的限制。管理指令另有权限控制。 |
| `enabled_groups_mode` | string | `"whitelist"` | whitelist（白名单）只启用名单中的群，blacklist（黑名单）排除名单中的群。两种模式的空名单都允许所有群。沿用原有群号，切换模式不会清空名单。群聊总开关优先。 |
| `enabled_groups` | list | `[]` | 每项填写一个完整群号或 AstrBot 完整消息来源（如 bot1:GroupMessage:12345）。按上方群聊名单模式匹配，留空则对所有群生效。各功能的名单只会进一步限制范围。按发送者分隔会话时，完整来源可能只对应一名成员。要匹配整个群，请填群号。 |
| `enable_debug_log` | bool | `false` | 开启后输出详细调试日志，用于排查问题；当 `on_llm_request` 的 system_prompt 重写进入兼容增强或保守回退路径时，也会通过该日志帮助判断当前是精确命中、轻量兼容识别，还是低置信度保守模式 |

| 群聊名单模式 | 空名单 | 名单为 `["123", "456"]` |
| --- | --- | --- |
| `whitelist` 白名单（默认） | 全部群聊 | 只允许 123、456 |
| `blacklist` 黑名单 | 全部群聊 | 排除 123、456 |

原有 `enabled_groups` 无需改名或重填，切换模式不会清空条目。群号按完整字符串匹配，兼容旧整数。若只想限制某个实例，可填该群实际的完整消息来源，例如 `bot1:GroupMessage:123`。戳一戳、主动对话各自的名单只会继续缩小范围。

## Web 管理面板

面板默认关闭。新装启用后，先在本机打开 `http://127.0.0.1:1451/`。需要局域网、反向代理或容器端口映射时，先确认监听地址、网络边界和加密传输。升级沿用旧的显式地址，请检查是否仍在监听所有接口。详见 [登录与恢复](../README.md#web-登录与二次验证)。

### 基础配置

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_web_panel` | bool | `false` | 启动独立的浏览器面板。首次使用需读取临时密码并改密。启动前检查管理页端口、Argon2 和已启用的二次验证。检查未通过时群聊仍可工作。见[依赖恢复](DESKTOP_COMPATIBILITY.md#迁移后如何恢复-web-依赖)。 |
| `web_panel_port` | int | `1451` | 在 AstrBot 插件配置中选择空闲端口并重载。请与管理页的实际端口分开，管理页默认使用 `6185`。详见[端口冲突处理](DESKTOP_COMPATIBILITY.md#端口冲突处理)。 |
| `web_panel_host` | string | `"127.0.0.1"` | 新装默认 127.0.0.1，仅本机可连接。已有监听地址继续使用。0.0.0.0 监听所有 IPv4 接口，:: 监听 IPv6，不会主动额外开启另一地址族。容器按需修改监听及端口映射。远程管理请使用受控网络与 HTTPS 反向代理，不要直接开放管理端口。 |

首次启动和重置密码后，随机密码写入 `data/plugin_data/astrbot_plugin_group_chat_plus/web_data/initial_password.txt`。先登录并改成 8 至 128 位、与原密码不同的密码。完成后临时文件删除，需重新登录。不要公开配置、备份或该目录内容。

### 安全配置

下表项目仅由 AstrBot 传统插件配置管理。插件 Web 可查看开关等状态，永远不显示、下载或写入二次验证密钥。通用保存、保存并重载与 IP 专用接口都在服务端限制可写字段，混合提交只读字段会整批拒绝。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `web_panel_2fa_enabled` | bool | `false` | 启用前先在下方设置密钥并添加到验证器。登录需要密码及 6 位动态码，每 30 秒更新。密钥缺失或格式错误时面板将停止启动。仅可在 AstrBot 插件配置页修改，重载生效。重置密码不会关闭二次验证。 |
| `web_panel_2fa_secret` | string | `""` | 在可信本机用 pyotp.random_base32() 生成独立的 32 位 Base32 密钥（A–Z、2–7），将同一密钥加入验证器。 |
| `web_panel_reset_password` | bool | `false` | 开启一次并重载。执行重置后生成新的初始密码并关闭此项，原登录会话失效，二次验证保持原设置。若管理页端口冲突或面板依赖不可用，重置将留到下次通过检查。无需重置时请提前取消。 |
| `web_panel_trust_proxy` | bool | `false` | 只有在全部请求都由可信反向代理转发、且代理覆盖来路与协议头时才开启。默认忽略转发头，包括从本机到达的请求。 |
| `web_panel_ip_bind_check` | bool | `true` | 会话绑定登录 IP。地址变化或代理配置不正确可能要求重新登录。 |
| `web_panel_heartbeat_visible_interval_seconds` | int | `300` | 前台页面可见时的心跳检测间隔（秒）。用于尽快发现令牌过期、密码修改、服务端重启等状态变化。**仅允许在 AstrBot 传统配置界面修改，Web 端只读显示。** |
| `web_panel_heartbeat_hidden_interval_seconds` | int | `1200` | 后台标签页的心跳检测间隔（秒），默认 20 分钟。用于降低后台页面资源占用和误触发高频请求。**仅允许在 AstrBot 传统配置界面修改，Web 端只读显示。** |
| `web_panel_heartbeat_retry_base_seconds` | int | `15` | 心跳失败后进入缓冲重试期时的基准间隔（秒）。前端会基于该值做退避重试，而不是单次失败就立即判定断联。**仅允许在 AstrBot 传统配置界面修改，Web 端只读显示。** |
| `web_panel_heartbeat_retry_max_seconds` | int | `120` | 心跳失败重试的最大间隔（秒）。连续失败时会逐步拉长重试间隔，但不会超过此上限。**仅允许在 AstrBot 传统配置界面修改，Web 端只读显示。** |

在 AstrBot 插件配置填入独立的 32 位 Base32 密钥，手动导入验证器，开启二次验证并重载。使用 6 位、30 秒周期的 TOTP，允许相邻一个时间步，已成功使用的时间步不能再用。开启但密钥无效会阻止面板启动，群聊继续运行。更换设备或需要关闭时回到 AstrBot 插件配置修改并重载。密码重置不解除二次验证。

### IP 访问控制

IP 模式和名单可以在插件 Web 的「IP 访问控制」里保存并立即应用。受保护 IP 只能在 AstrBot 传统配置中维护。空白名单的行为与群聊名单不同。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `web_panel_ip_mode` | string | `"disabled"` | disabled 不按名单过滤。whitelist 仅允许名单中的 IP，空白名单拒绝非受保护 IP。blacklist 拒绝名单中的 IP。名单先于封禁检查，受保护 IP、命中的白名单 IP 跳过封禁检查。所有管理操作仍需登录，启用二次验证时登录还需动态码。 |
| `web_panel_ip_list` | list | `[]` | 每项填写单个 IPv4 或 IPv6 地址，不支持域名、网段或 CIDR。启用白名单前先核对日志里当前客户端地址，空白名单可能导致无法登录。可在 AstrBot 插件配置中恢复访问。Web 的 IP 访问控制页保存后即时生效。 |
| `web_panel_protected_ips` | list | `[]` | 每项填写单个受信任的客户端 IP。受保护地址跳过 IP 名单、封禁、防爬及按 IP 的登录失败限制，仍需登录、首次改密和已启用的二次验证，也受动态码失败频率限制。仅可在 AstrBot 插件配置中修改。 |

### 防爬虫与已登录请求保护

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `web_panel_anti_spider` | bool | `false` | 识别异常请求和匿名高频访问，同时启用已登录会话的频率限制。默认关闭。 |
| `web_panel_anti_spider_rate_limit` | int | `60` | **匿名/公开结果请求**（无令牌、令牌过期或无效，以及 `/error`、`/robots.txt` 的非阻断记账）每分钟请求数阈值，超过则可能触发临时封禁 |
| `web_panel_anti_spider_ban_duration` | int | `300` | 自动封禁持续时间（秒） |
| `web_panel_authenticated_rate_limit` | int | `240` | 只有开启防爬虫后，普通客户端的已登录请求才按会话和 IP 单独计数（次/分钟）。受保护 IP 与命中 IP 白名单的地址免计。自动刷新计入，专用认证心跳免计。登录失败锁定与动态码限制独立生效。 |

### 暴力破解防护

按 IP 的登录失败防护仅能在 AstrBot 配置中调整。输入错误、过期或重复的动态码也会计入登录失败。默认情况下，非受保护且未命中 IP 白名单的地址在 10 秒内失败 3 次会被永久封禁。请先核对服务器时间并等下一枚动态码，避免连续重试。重置面板密码不解除 IP 封禁。另有一层动态码错误限制，在密码正确后生效。60 秒内累计 5 次动态码失败时，需等失败记录过期后再试。此限制在同一面板内共享，切换 IP 或使用受保护 IP 都不能跳过。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `web_panel_brute_force_window` | int | `3600` | 失败计数重置窗口（秒）。指定时间内无新失败记录时自动清零该 IP 失败计数，防止偶尔输错的用户长期累积。设为 0=永不过期。**仅限传统配置界面修改。** |
| `web_panel_brute_force_rate_window` | int | `10` | 频率检测窗口（秒）。在此窗口内失败达到 `rate_count` 次，直接封禁该 IP。设为 0 关闭频率检测。**仅限传统配置界面修改。** |
| `web_panel_brute_force_rate_count` | int | `3` | 频率检测触发次数。在 `rate_window` 秒内失败达到此值触发 IP 封禁。建议 2-5。**仅限传统配置界面修改。** |
| `web_panel_brute_force_tiers` | text | `"[[5,30],[10,60],[15,300],[20,600],[30,1800],[50,3600]]"` | JSON 格式的字符串，每组为失败次数和锁定秒数。仅可在 AstrBot 修改。 |
| `web_panel_brute_force_ban_duration` | int | `0` | 频率异常或达最大阶梯后继续尝试的封禁时长（秒）。0=永久封禁（写入 bans.json）。**仅限传统配置界面修改。** |

### 日志管理

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `web_panel_log_auto_clean` | bool | `false` | 自动清理过期访问日志 |
| `web_panel_log_retention_days` | int | `7` | 日志保留天数 |
| `web_panel_log_clean_interval_hours` | int | `24` | 清理检查间隔（小时） |

## 桌面端兼容

标准版与桌面版共用群聊逻辑。自动模式读取实际启动标记，不再根据数据目录名、Web 资源目录或 Python 隔离设置猜测。插件命令与 Web 重载都只操作 Chat Plus，不访问平台管理员登录接口。详见[桌面端兼容](DESKTOP_COMPATIBILITY.md)。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `desktop_mode` | string | `"auto"` | `auto` 先检查 `ASTRBOT_DESKTOP_CLIENT=1`，再检查 `ASTRBOT_DESKTOP_MANAGED=1`。均未命中时按标准版显示。`force_desktop` 和 `force_standard` 可手动指定显示模式。重载后生效，数据目录、端口保护、认证和重载方式保持不变。 |
| `desktop_detected_env` | string | `""` | 🔒 本次启动命中的 `env:ASTRBOT_DESKTOP_CLIENT=1`、`env:ASTRBOT_DESKTOP_MANAGED=1` 或 `none`。强制模式也保留实际检测结果。Web 查看和导出均使用当前值。 |

## 概率与决策系统

概率决定是否进入判断。判断模型的明确拒绝、空响应、格式不符合要求分别记录。模型直接输出一段聊天正文不会被当作同意回复。

### 基础概率

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `initial_probability` | float | `0.02` | 基础回复概率。每条消息有 2% 的概率通过第一层筛选。值越高，AI越活跃 |
| `after_reply_probability` | float | `0.8` | 传统模式下的回复后提升概率。仅在关闭 `enable_attention_mechanism` 时生效；AI刚成功回复后，会对整个群聊会话临时使用该概率，促进连续对话。该提升不区分用户，新的成功回复会刷新持续时间。若开启注意力机制，则这一项不会参与当前会话计算，而是由注意力机制按用户接管 |
| `probability_duration` | int | `120` | 传统模式下回复后提升的持续时间（秒）。这是按整个群聊会话生效的时间窗口，不是按单个用户计算；若配置异常，系统会自动矫正为安全值 |
| `group_probability_overrides` | text | `{}` | 按群覆盖基础概率和回复后连聊概率的 JSON 字符串。键为群号，值可写 `initial_probability`、`after_reply_probability`，省略的字段回退全局值。仅群聊匹配，私聊不匹配。`{}` 表示全部使用全局概率。修改后需重启生效 |

### 概率硬限制

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_probability_hard_limit` | bool | `false` | 强制将最终概率限制在 [min, max] 范围内。它是最终后置限制层，对传统模式、注意力模式以及其他概率增减结果都会生效 |
| `probability_min_limit` | float | `0.05` | 概率下限，确保即使多重衰减也不会低于此值 |
| `probability_max_limit` | float | `0.8` | 概率上限，防止叠加后概率过高 |

### 决策AI配置

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `decision_ai_provider_id` | string | `""` | 执行"读空气"判断的AI提供商ID。留空使用 AstrBot 默认提供商。同时也是主动对话判断AI和频率判断AI的提供商 |
| `decision_ai_fallback_provider_ids` | list | `[]` | 🔁 **备用AI提供商列表（三处共用）**。读空气AI(#1)、主动对话预判断AI(#3)、频率判断AI(#5)三处共享此列表。调用失败（超时/报错/返回空响应）时按列表顺序自动切换到下一个备用提供商重试，每个提供商单独计时（超时见 `decision_ai_timeout` 等各自配置）。留空=不启用备用机制 |
| `decision_ai_include_persona` | bool | `true` | 是否为读空气AI自动注入判断专用人格。开启时默认跟随当前会话当前生效的人格；关闭时按中性判断任务执行，不额外注入人格 |
| `decision_ai_persona_name` | string | `""` | 仅在 `decision_ai_include_persona=true` 时生效。留空=使用当前会话当前生效的人格（推荐）；填写完整人格名=强制让读空气AI按该人格判断。若找不到则自动回退到当前会话人格 |
| `decision_ai_prompt_mode` | string | `"append"` | 决策提示词模式。`append`：在内置提示词后追加自定义内容；`override`：完全用自定义内容替换内置提示词。Smart 批次提示增强开启后，决策阶段会额外注入批次感知提示，告知读空气AI当前消息为判断主对象 |
| `decision_ai_extra_prompt` | text | `""` | 自定义决策提示词。可用于微调 AI 的判断标准。开启额外推理时，最终仍必须收敛到 yes/no。Smart 批次提示增强的决策提示独立注入，不会混淆此处的自定义内容 |
| `decision_ai_timeout` | int | `30` | 决策AI调用超时（秒）。超时后视为"不回复"。若遇到 `upstream_empty_output` / `empty output` 一类上游空响应，日志会优先标记为“上游模型返回空输出”，避免与普通限流混淆 |
| `enable_decision_ai_reasoning` | bool | `false` | 开启读空气AI额外推理模式。开启后AI必须先输出推理块，再在最后一行单独输出 yes/no；最终结论不得附带解释、前后缀或标点。推理块自动剥离不影响判定。解析失败默认不回复 |
| `decision_ai_reasoning_log` | bool | `false` | 开启后将读空气AI的推理相关内容输出到 AstrBot 日志，方便调试 |
| `decision_ai_reasoning_log_mode` | string | `"processed"` | 读空气AI推理日志输出模式。`processed` = 输出解析后的额外推理块；`raw` = 输出模型原始完整文本 |
| `judgment_reasoning_start_marker` | string | `"[[GCP_REASONING_START]]"` | 三个判断型AI（读空气、主动对话判断、频率判断）共用的推理起始符。此项在三处 Web 入口中会同步显示与同步生效 |
| `judgment_reasoning_end_marker` | string | `"[[GCP_REASONING_END]]"` | 三个判断型AI共用的推理截止符。此项在三处 Web 入口中会同步显示与同步生效 |

### 超时与并发

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `reply_timeout_warning_threshold` | int | `120` | 回复超过此时间（秒）发出警告日志 |
| `reply_generation_timeout_warning` | int | `60` | 回复生成超过此时间（秒）发出警告 |
| `concurrent_wait_max_loops` | int | `10` | 同一机器人和会话内，普通消息按到达顺序等待前一轮，legacy 和 smart 均生效。等待预算为本项乘以等待间隔。超时后当前消息进入缓存，不会越过正在发送的上一轮直接生成新回复。此参数也用于主动对话及冷群转正的占用检查。 |
| `concurrent_wait_interval` | float | `1.0` | 等待间隔，单位为秒。默认 1 秒，配合默认 10 次得到 10 秒的普通排队预算。上一轮完成后可提前继续，有等待时会刷新上下文。长时间打字、工具或分段发送可适当增加预算。 |
| `concurrent_mode` | string | `"legacy"` | `legacy` 默认逐条排队。`smart` 按实际到达顺序选主消息并合并追加消息。两种模式都在同一机器人和完整会话内等待前一轮结束，超时回到缓存。 |
| `enable_smart_batch_reply_hint` | bool | `true` | 仅在 `concurrent_mode=smart` 时生效。开启后，决策阶段和回复阶段分别动态提示 AI：决策阶段提示当前消息是判断主对象（追加消息仅作背景参考）；回复阶段提示当前触发对象仍是主要回复对象，但可以像真人一样自然顺带回应批次中的其他消息，不值得回的也可忽略。这些提示只存在于运行时，保存历史前会自动过滤 |
| `smart_concurrent_merge_wait` | float | `30.0` | Smart 模式下批次待合并超时时间（秒）。消息在待合并池中超过此时间未被吸收，将被自动清理并转为独立处理 |
| `smart_concurrent_max_batch_size` | int | `20` | Smart 模式单批次最多吸收的消息数。达到此数后停止吸收，剩余消息留在待合并池由下一批次处理。与合并超时时间同时生效，两者任一先触发即停止合并。建议范围 1-50 |
| `smart_concurrent_claim_delay` | float | `0.3` | Smart 模式快照前收拢延迟（秒）。anchor 在调用 claim_batch（一次性快照）前等待的极短时间，用于给几乎同时到达的消息挂载 payload 的机会。0=不等待，建议 0.1-0.5。不是收集窗口（不会持续收消息） |

普通回复排队时，前一轮结束后会刷新上下文。工具、打字延迟和平台分段投递均可能延长本轮。Smart 合批保存被吸收消息的独立快照，跨窗口展示不会改变消息归属。

## 消息格式与上下文

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `include_timestamp` | bool | `true` | 为每条消息添加时间戳（在冒号 `:` 之前的系统元数据区），格式：`[2026-03-13 周四 14:30:00]`。帮助AI理解时间关系 |
| `include_sender_info` | bool | `true` | **仅控制「冒号前系统元数据区」**：为每条消息在冒号 `:` 之前添加当前消息发送者的 `Name(ID:12345)` 信息，同时控制 `[系统提示]` 触发方式说明的注入。<br><br>**⚠️ 不受此开关控制、始终输出的发送者信息**：<br>① 引用消息内部的被引用者身份（`[引用 >>> Name(ID:xxx): ...]`）<br>② @消息标签中的被@者解析（`[At:ID\|昵称]`）<br>③ 戳一戳事件文本（`[戳一戳事件]…Name(ID:xxx)…`）<br>④ 戳一戳提示文本（`[戳一戳提示]…Name(ID:xxx)…`）<br><br>以上四类发送者信息在消息内容区硬编码，关闭本开关无法隐藏。 |
| `include_environment_info` | bool | `false` | **环境标注**：开启后在发送者元数据区附加当前聊天环境的名称和ID（格式：`张三(ID:123) [环境: 技术群(ID:456)]: 消息内容`）。需先开启 `include_sender_info`。<br><br>⚠️ **平台限制**：群名解析仅保证 QQ(aiocqhttp) 平台可用；其他平台群名将显示 `[未知群名]`。这是对发送者消息元数据的单次扩展注入，不是独立标签。 |
| `max_context_messages` | int | `-1` | 限制给模型的历史条数。0 表示不取历史，正数限制条数，-1 表示采用 500 条保护上限。日志中的候选记录数不等于最终条数。 |
| `single_at_message_reply_link_max_messages` | int | `8` | 单独的、不包含任何信息的 @ 消息可继续参考最近上下文的最大消息数窗口。系统会与时间窗口同时检查，两者都满足才保留这层关联。`0` = 关闭这一维限制，仅保留时间窗口。 |
| `single_at_message_reply_link_max_seconds` | int | `180` | 单独的、不包含任何信息的 @ 消息可继续参考最近上下文的最长时间窗口（秒）。系统会与消息数窗口同时检查，两者都满足才保留这层关联。`0` = 关闭这一维限制，仅保留消息数窗口。 |

**环境标注效果示例**：
```
[2026-06-04 周四 14:30:00] 张三(ID:12345) [环境: 技术交流群(ID:987)]: 你好啊
```

**单独的、不包含任何信息的 @ 消息上下文强化（默认启用，窗口阈值可配置）**

当用户发送的是“只 @ AI、没有文字、图片、关键词等其他有效内容”的消息时：
- 系统会先完成前置过滤和读空气筛选
- 这里的“只 @ AI”是严格语义：允许重复多个 `@AI`，但不能混入 `@别人` 或 `@全体成员`
- 只有在最终决定回复后，才会在回复阶段动态追加一段中性的上下文提醒
- 会参考最近缓存消息摘要，以及“最近一次明确回复对象”是否与当前发送这条消息的人相同
- same-user 提醒与近期摘要都会同时受“时间窗口 + 消息数窗口”双限制约束，不是二选一
- 即使命中同一人，也只会提醒 AI 优先参考最近上下文，不会强制要求它续上文
- 如果不是同一个人，或任一窗口超限，则自动降级为更中性的自由判断提醒

另有一条更宽松的内部语义专用于”候选冷却/重新叫出 AI”判断：只要空消息里包含了 `@AI`，即使同时还 `@别人` 或 `@全体成员`，也会被视为”把 AI 叫了出来”，用于决定是否重新给予最低增长与解除候选冷却。

## 身份提示

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_identity_prompt` | bool | `false` | **总开关**。开启后在系统提示词中注入 AI 当前的身份信息（名称和 ID）。提示使用 `[系统信息-自身身份]` 标记，仅注入一次、不保存到历史 |
| `identity_prompt_ai_targets` | string | `"all_four"` | **目标 AI 选择**。可选值：`decision_only`（仅读空气决策AI）、`reply_only`（仅回复生成AI）、`proactive_judge_only`（仅主动对话预判断AI）、`proactive_gen_only`（仅主动对话生成AI）、`decision_and_reply`（读空气+回复）、`decision_and_proactive`（读空气+主动对话）、`reply_and_proactive`（回复+主动对话）、`all_four`（全部四种AI，推荐） |
| `identity_prompt_include_group_info` | bool | `false` | **包含当前环境信息**。开启后额外注入当前环境（群聊等）的名称和ID。使用中性词汇「当前环境」描述，AI 会结合人格设定自行理解。<br><br>⚠️ **平台限制**：群名解析仅保证 QQ(aiocqhttp) 平台可用；Slack/Mattermost 次之；其他平台群名将被占位符 `[未知群名]` 替代，不影响功能。 |
| `identity_prompt_save_to_history` | bool | `false` | **保存回复时附加身份信息**。开启后，在保存 AI 的回复到对话历史时，会在回复内容最前面附加当前账号的名称和 ID 标识（如 `[账号: MyBot \| ID: 123456789]`）。这会让 AI 在回看历史时知道这条消息是哪个账号发出的。<br><br>需先开启「启用AI身份提示」总开关。适用于：普通回复、主动对话、回复后戳一戳、反戳一戳等所有 AI 消息的保存场景。 |
| `identity_prompt_save_group_mode` | string | `"identity_only"` | **保存附加信息的模式**。可选值：`identity_only`（仅附加账号名称和ID）、`with_group`（同时附加当前环境的名称和ID）。<br><br>⚠️ **平台限制**：环境信息（群名/群ID）的解析仅保证 QQ(aiocqhttp) 平台可用，其他平台群名将被占位符 `[未知群名]` 替代。需先开启「保存回复时附加身份信息」。 |
| `enable_group_role_display` | bool | `false` | **群身份标签显示**。开启后，在以下位置添加消息发送者或AI自身的群身份标签（群主/管理员/群成员）：<br><br>① **发送者元数据区**（格式：`张三(ID:12345)[群主]`）— 需同时开启 `include_sender_info`<br>② **AI身份提示块**（追加一行「当前环境中你的身份: 群主」）— 需同时开启 `enable_identity_prompt`<br>③ **@消息解析标签**（格式：`[At:ID\|昵称\|群主]`）— 与@解析并行生效<br>④ **保存回复前缀**（追加 `\| 身份: 群主`）— 需同时开启 `enable_identity_prompt` 和 `identity_prompt_save_to_history`<br><br>⚠️ **平台限制**：仅支持QQ平台(aiocqhttp)通过 `get_group_member_info` API 获取角色信息。其他平台或 API 调用失败时自动跳过，不影响已有功能。角色信息自动缓存5分钟以减少API调用。 |

**提示词注入格式示例**（开启 `enable_group_role_display` 后）：
```
[系统信息-自身身份]
当前环境中你使用的账号名称: MyBot
当前环境中你使用的账号ID: 123456789
当前环境中你的身份: 管理员
—— 以上为平台账号层面的标识信息。如果你当前拥有人格设定（persona），请以人格中定义的身份和名字为准；如果你没有人格设定，则将上述信息作为你在当前环境中的身份参考即可。

[系统信息-当前环境]（仅当开启「包含当前环境信息」时）
当前聊天环境的名称: 技术交流群
当前聊天环境的ID: 987654321
—— 以上为你当前所处环境的基本参考信息。如果你当前拥有人格设定（persona），请结合人格来理解此环境；如果你没有人格设定，则将上述信息作为当前对话场景的参考即可。
```

> **注意**：此提示词使用 `[系统信息-自身身份]` 和 `[系统信息-当前环境]` 标记，会被消息清理器在保存历史时自动过滤，不会污染对话历史。

**保存历史时附加身份信息的效果示例**：

开启「保存回复时附加身份信息」后，AI 回复在保存到对话历史时会变成：

```
[账号: MyBot | ID: 123456789]
大家好，今天天气真不错！

[账号: MyBot | ID: 123456789 | 环境: 技术交流群 (ID: 987654321)]
（开启「with_group」模式时的效果）

[账号: MyBot | ID: 123456789 | 身份: 管理员]
（开启「enable_group_role_display」后 identity_only 模式的效果）

[账号: MyBot | ID: 123456789 | 身份: 管理员 | 环境: 技术交流群 (ID: 987654321)]
（同时开启 role_display + with_group 模式的效果）
```

这样当 AI 回看历史时，能清楚知道每条回复是哪个账号发出的，以及（可选）是在哪个环境中发出的。

## 消息缓存

同一群的两个机器人拥有不同的本地记录、队列和窗口。先读相同完整会话的可用对话，再按平台设置补入原生群消息或回退本地记录。旧记录无法确认接收账号时会保守跳过。保留不同消息 ID 对应的有意重复内容。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `custom_storage_max_messages` | int | `500` | 自定义消息存储的最大条数。`0` = 禁用，`-1` = 不限制（系统硬上限10000条）。用于保存完整的群聊上下文 |
| `tool_call_max_args_length` | int | `5000` | 🔧 **工具调用参数最大保存长度（单次）**。保存工具调用记录到对话历史时，针对单个工具调用的参数部分的最大字符数限制。`0` = 完全省略参数（使用占位符 `(参数已省略)`）；正数 = 截断到该字符数并添加 `...`；`-1` = 完全不限制（真正无上限）。作用于每个独立的工具调用，非所有工具调用的总和。默认5000字符能覆盖大多数场景。某些工具会在参数中包含完整回复内容，提升此限制可避免重要信息被截断。设置为-1时无系统硬上限，极端情况下可能占用大量内存，请根据实际工具使用场景谨慎评估 |
| `tool_call_max_result_length` | int | `10000` | 🔧 **工具调用结果最大保存长度（单次）**。保存工具调用记录到对话历史时，针对单个工具调用的返回结果部分的最大字符数限制。`0` = 完全省略结果（使用占位符 `(结果已省略)`）；正数 = 截断到该字符数并添加 `...`；`-1` = 完全不限制（真正无上限）。作用于每个独立的工具调用，非所有工具调用的总和。默认10000字符（工具结果通常比参数更长）。工具返回结果包含AI后续回复所需信息，过度截断会影响对话质量。设置为-1时无系统硬上限，极端情况下（如工具返回巨大文件内容、完整数据库导出等）可能占用大量内存甚至引发内存不足，请根据实际工具返回内容谨慎评估 |
| `pending_cache_max_count` | int | `10` | 待处理消息池的最大条数。未通过概率筛选的消息暂存于此，下次回复时作为上下文合并 |
| `pending_cache_ttl_seconds` | int | `1800` | 待处理消息的过期时间（秒），超过后在下一条消息到来时自动清理 |
| `enable_idle_cache_flush` | bool | `false` | **冷群缓存自动转正**。开启后，当群聊静默超过 `idle_cache_flush_delay_seconds` 秒没有任何新消息时，自动将待处理池中的缓存消息转正写入自定义存储和 `platform_message_history` 表（可在 Web Chat UI 中查看），避免因过期被丢弃导致的上下文断裂。执行前会等待普通回复、主动对话、Smart pending 和已有会话 owner 释放；成功占用后普通新消息会等待，保存失败或占用冲突时只跳过本轮，不清缓存。冷群转正会同时处理普通缓存和遗留的窗口缓冲消息，并且缓存转正写入 `platform_message_history` 时会用稳定 checkpoint 跳过同一缓存消息的重复写入。每收到一条新消息都会重置计时器（滑动窗口）。**建议将 `idle_cache_flush_delay_seconds` 设置为小于等于 `pending_cache_ttl_seconds` 的值**，否则缓存会在触发转正前就因过期而被清除。 |
| `idle_cache_flush_delay_seconds` | int | `600` | 冷群转正触发延迟（秒）。群聊静默多久后触发一次自动转正。与 `pending_cache_ttl_seconds` 相互独立：此项控制转正时机，过期时间控制缓存丢弃时机。范围 60-7200 秒。需开启 `enable_idle_cache_flush` 后生效。实际保存还会受通用并发等待参数影响，若会话持续忙碌则保留缓存等待下一轮。 |

## 图片处理

图片是否可用取决于开关、处理范围、提供商能力和上游返回的原始内容。引用链只有 ID 时，在能确定 OneBot 账号和群的情况下尝试恢复，每条消息最多查询 3 个不同 ID，共用不超过 5 秒。图片转文字会产生额外模型请求。

开启图片处理且命中范围后，提供商留空会直传原图。配置提供商并开启描述缓存时，插件先查已有描述，未命中再识图。查看[图片处理范围与回落](MESSAGE_WORKFLOW.md#图片处理范围与回落)了解转写失败、未回复和等待窗口的区别。

缓存按图片文件的完整字节计算摘要。相同内容换了地址或临时文件名可以复用。重新压缩、裁剪或转码后的字节不同，可能再次识别。缓存命中省去的是插件的识图请求，平台仍可能下载图片或独立生成描述。群聊共用该文件，清理会影响所有使用它的会话。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_image_processing` | bool | `false` | 启用图片处理功能。关闭时原始图片会被直接剥离；过滤后严格等于空字符串 `""` 的消息会被丢弃，纯空白字符串仍按有内容保留 |
| `image_to_text_scope` | string | `"mention_only"` | 图片处理范围：`all`（所有消息中的图片）、`mention_only`（@或关键词触发时）、`at_only`（仅@消息）、`keyword_only`（仅关键词触发时） |
| `image_to_text_provider_id` | string | `""` | 图片转文字的AI提供商ID。填写后走图片转文字；留空时走多模态直传，内联 `[图片: /path/to/image.png]` 标记（与视频/语音/文件格式一致）并通过 `image_urls` 传递原始图片数据给多模态 AI；单张图片路径提取失败时对应位置降级为 `[图片（识别失败）]` |
| `image_to_text_fallback_provider_ids` | list | `[]` | 🔁 **图片转文字备用提供商列表**。当主提供商 `image_to_text_provider_id` 非空且调用失败（超时/报错/返回空响应）时，按列表顺序自动切换到下一个备用提供商重试，每个提供商单独计时。注意：若 `image_to_text_provider_id` 为空则走多模态直传，即使配置了备用列表也不会激活 |
| `image_to_text_prompt` | text | `"请详细描述这张图片的内容"` | 发送给图片AI的提示语 |
| `image_to_text_timeout` | int | `60` | 图片处理API调用超时（秒）。图片转文字仍走独立的 `provider.text_chat()` 直连链路，不经过回复 Hook |
| `max_images_per_message` | int | `10` | 图转文时，限制单条消息中合计处理的图片数。多模态直传时，此项仅限制引用和合并转发中的图片总数，原本直接发送的顶层图片不受此项限制。默认 10 张。 |
| `enable_image_description_cache` | bool | `false` | 按图片内容复用已有描述，包括能与直发图逐一对应的平台描述。当前消息选择原图直传时不替换为缓存文字 |
| `image_description_cache_max_entries` | int | `500` | 实际范围 10 至 10000，超过上限后保留最新的约 80%。文件为 `image_cache/descriptions.jsonl`，清理时也处理旧版残留的 `image_description_cache.json` |
| `platform_image_caption_max_wait` | float | `2.0` | 等待平台图片说明的最大时间（秒） |
| `platform_image_caption_retry_interval` | int | `50` | 平台图片说明重试间隔 |
| `platform_image_caption_fast_check_count` | int | `5` | 快速检查次数 |
| `probability_filter_cache_delay` | int | `500` | 概率过滤缓存延迟（毫秒） |

## 关键词系统

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `trigger_keywords` | list | `[]` | 触发关键词列表。消息中包含这些词时**跳过概率筛选**，直接进入AI决策。建议填写AI角色的名字和别名 |
| `keyword_smart_mode` | bool | `false` | 智能模式。开启后，即使命中关键词也保留AI决策判断（而非直接回复），减少无意义触发 |
| `blacklist_keywords` | list | `[]` | 黑名单关键词。消息包含这些词时**直接丢弃**，不做任何处理 |

### 关键词匹配规则

**触发关键词和黑名单关键词使用相同的匹配引擎，规则如下：**

| 特性 | 说明 |
|------|------|
| **大小写** | **敏感**。关键词 `"Hello"` 不会匹配 `"hello"`，请按实际消息中的大小写填写 |
| **匹配方式** | **子串匹配**（`in` 运算符）。关键词 `"at"` 会匹配 `"attention"`、`"battle"` 等包含该子串的任意词。如需精确匹配，请使用更独特的关键词 |
| **匹配范围** | **消息链中的用户消息文本**。只匹配消息链中用户发送的消息内容（不含时间戳、发送者信息、`[系统提示]` 等后续注入的元数据）。注意：如果启用了转发消息解析，解析后的转发内容文本也作为消息文本的一部分参与匹配，转发内容中的关键词同样会触发响应 |
| **重复匹配** | **首次命中即停止**。遍历关键词列表，检测到任意一个关键词匹配即立即返回 `True`，不会继续检查剩余关键词，也不会对匹配到的关键词计数 |
| **空关键词** | 自动跳过空字符串关键词，不会报错 |

**不同关键词类型的匹配差异：**

| 关键词类型 | 大小写 | 匹配方式 | 计数方式 |
|-----------|--------|---------|---------|
| `trigger_keywords` | 敏感 | 子串匹配 | 首次命中即停止 |
| `blacklist_keywords` | 敏感 | 子串匹配 | 首次命中即停止 |
| `humanize_interest_keywords` | **不敏感** | 子串匹配（`.lower()`） | 首次命中即停止 |
| `attention_emotion_keywords` | 敏感 | 子串匹配（`.find()`） | 累加计数（每次出现都计分） |
| `mood_keywords` | 敏感 | 子串匹配（`.find()`） | 累加计数（每次出现都计分） |

## 用户黑名单

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_user_blacklist` | bool | `false` | 启用用户黑名单 |
| `blacklist_user_ids` | list | `[]` | 被屏蔽的用户ID列表，这些用户的消息将被完全忽略 |

## 指令过滤

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_command_filter` | bool | `true` | 自动跳过指令消息（如 `/help`、`!reset`），避免与其他插件冲突 |
| `command_prefixes` | list | `["/", "!", "#"]` | 指令前缀列表。以这些字符开头的消息被视为指令 |
| `enable_full_command_detection` | bool | `false` | 精确匹配模式。消息完全等于列表中的命令时才被过滤 |
| `full_command_list` | list | `["new", "help", "reset"]` | 精确匹配的命令列表 |
| `enable_command_prefix_match` | bool | `false` | 前缀匹配模式。消息以列表中的字符串开头时被过滤 |
| `command_prefix_match_list` | list | `[]` | 前缀匹配列表 |

前缀判断跳过纯空白文本段。完整命令匹配和带参前缀匹配按各自开关生效。过滤只让 Chat Plus 让出处理权，平台仍可处理命令。

## @消息处理

结构化提及优先，多个机器人按完整账号 ID 识别。消息链缺少提及组件时可参考原始 OneBot 片段。只在没有明确提及目标时回退到文本边界判断。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_ignore_at_others` | bool | `false` | 忽略@其他用户的消息，避免插入他人的对话；此配置不影响@全体成员。关闭时，无论消息里是单个@他人、多个@他人、重复@同一人，还是 `@AI + @他人` 混合场景，都不会因为这项功能而被跳过。 |
| `ignore_at_others_mode` | string | `"strict"` | 过滤模式：`strict` 或 `allow_with_bot`；此配置不影响@全体成员。当前实现语义为：`strict` = 只要消息里存在@他人，且**没有同时@AI**，就跳过；`allow_with_bot` = 存在@他人但也同时@AI时允许继续处理。多人@、重复@同一人时按完整提及结构统一判断，不只看第一个@对象。 |
| `enable_ignore_at_all` | bool | `false` | 忽略@全体成员消息，避免群公告触发AI。开启后消息会被直接跳过——不缓存、不保存到历史、不触发本插件AI处理；同时会消费当前事件的 AstrBot 默认 LLM 兜底，避免平台在插件已忽略后又强制回复，但不主动阻断其他插件 handler |
| `at_all_message_mode` | string | `"skip_probability"` | `@全体成员` 专用处理模式：`normal`（按普通消息处理）、`skip_probability`（跳过概率筛选，保留读空气AI）、`skip_all`（跳过概率筛选和读空气AI，直接回复）、`probability_boost`（仅为当前这条@全体成员消息临时提升概率）。@全体解析说明会随消息元数据保留；窗口缓冲和 Smart follower 转正时也会通过结构化 @ 信息兜底注入说明。若消息最终只进入概率过滤缓存、决策不回复缓存或等待窗口缓存，插件会消费当前事件的默认 LLM 兜底，避免缓存后被平台再次处理 |
| `at_all_probability_boost_value` | float | `0.3` | 仅在 `at_all_message_mode="probability_boost"` 时生效。为当前这一条@全体成员消息临时增加的概率值，不影响后续消息 |

## 戳一戳系统

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `poke_message_mode` | string | `"bot_only"` | 戳一戳响应模式：`ignore`（完全忽略）、`bot_only`（仅响应戳机器人）、`all`（响应所有戳一戳）。**只有当前模式允许本插件实际处理的真实 poke**，才会自动生成两层标注：`[戳一戳事件]`（持久化，注入到消息格式中冒号前的系统元数据区，随消息保存到历史）与 `[戳一戳提示]`（运行时，追加在上下文分隔符之外，仅当前轮 AI 可见，保存时由过滤规则自动移除）。平台侧只提供 Poke 组件且正文为空时，会使用 `[ComponentType.Poke]` 作为内容占位；被该模式提前忽略的 poke 不会进入这一步 |
| `poke_bot_skip_probability` | bool | `true` | 戳机器人时跳过概率检查，直接进入AI决策 |
| `poke_bot_probability_boost_reference` | float | `0.3` | 戳一戳概率提升参考值 |
| `poke_reverse_on_poke_probability` | float | `0.0` | 被戳后立即反戳的概率（0 = 不反戳）。若反戳动作真实成功，会先以用户视角保存发起者的戳一戳事件，再以 assistant 视角保存 AI 反戳动作，两条记录均写入官方存储和自定义存储，绑定当前会话 |
| `enable_poke_after_reply` | bool | `false` | 回复消息后戳用户一下。若动作真实成功，会额外单独保存一条 AI 视角的戳一戳历史事件 |
| `poke_after_reply_probability` | float | `0.15` | 回复后戳用户的概率 |
| `poke_after_reply_delay` | float | `0.5` | 回复后到戳之间的延迟（秒） |
| `enable_poke_trace_prompt` | bool | `false` | 追踪谁戳了机器人，并在提示词中告知AI |
| `poke_trace_max_tracked_users` | int | `5` | 最大追踪用户数。超过上限时会移除当前最早登记的记录 |
| `poke_trace_ttl_seconds` | int | `300` | 追踪记录保留时间（秒） |
| `poke_enabled_groups` | list | `[]` | 启用戳一戳功能的群列表（空=所有群） |

## 转发消息解析

将合并转发按节点、片段顺序展开。引用分享卡片只保留可读摘要。嵌套图片能否进入模型由图片处理设置决定。单次转发展开的保护上限为 30 次接口调用、15 秒、1,024 个节点和 4,096 个片段，遇到局部错误或超出预算时允许保留占位。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_forward_message_parsing` | bool | `false` | 在支持的 QQ / OneBot 群消息中，按原有顺序展开合并转发、引用和分享卡片，作为一条消息参与上下文。嵌套图片仍受图片处理开关、范围和数量限制。无法读取的节点保留可读占位，其余内容继续处理。单条转发的请求共享调用次数和时间限制。 |
| `forward_max_nesting_depth` | int | `3` | 限制转发消息的递归展开深度。默认 3 层，0 仅处理最外层，硬上限为 10。 |

## 欢迎消息解析

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_welcome_message_parsing` | bool | `false` | 检测群成员入群欢迎消息 |
| `welcome_message_mode` | string | `"skip_probability"` | 处理模式：`normal`（正常走完整流程）、`skip_probability`（跳过概率筛选，仍需AI决策）、`skip_all`（跳过概率和AI决策，直接回复）、`parse_only`（仅解析标记，不触发回复） |

## 群聊等待窗口

群聊等待窗口（GWW）按会话、发送者和窗口令牌归属。若另有插件或平台在更早阶段接管空 @，可以关闭 AstrBot 的 `empty_mention_waiting` 后单独核对。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_group_wait_window` | bool | `false` | 启用等待窗口。收到消息后短暂等待，收集后续消息一起处理，避免逐条回复。如果空 @ 已被平台接管，可按需调整 `empty_mention_waiting`。 |
| `group_wait_window_timeout_ms` | int | `3000` | 等待超时（毫秒，200-30000）。越长越能收集到完整信息，但响应越慢 |
| `group_wait_window_max_extra_messages` | int | `3` | 最多额外收集的消息数量 |
| `group_wait_window_max_users` | int | `5` | 最多同时追踪的发送者数量 |
| `group_wait_window_attention_decay_per_msg` | float | `0.05` | 窗口内每收到一条消息时注意力衰减量 |
| `group_wait_window_at_mode` | string | `"force_close"` | @消息窗口行为模式（force_close/intercept/immediate/bypass）。这里的“@消息”核心上仍然是**@AI自己**的消息；普通 `@别人` / `@多个别人` 不应仅因为包含At就误触发窗口打断逻辑。窗口接管混合 @ 消息时只剥离 AI 自己的 At，其他 At 与 @全体结构继续通过 `mention_info` 保留。 |
| `group_wait_window_keyword_mode` | string | `"intercept"` | 关键词消息窗口行为模式（intercept/force_close/immediate/bypass）。所有模式（bypass 除外）下，同用户的窗口内关键词消息都会先被缓存进窗口（关键词标记打掉），再根据模式决定是否立即结束窗口，打断消息不会产生独立的第二条处理管道 |
| `group_wait_window_poke_mode` | string | `"bypass"` | 戳一戳窗口行为模式（bypass/force_close）。戳一戳消息本身不会被窗口缓存吸收；`force_close` 只用于结束已有窗口，不改变戳一戳自己的处理链路 |
| `group_wait_window_merge_at_list_mode` | string | `"whitelist"` | @消息窗口接管的用户过滤模式（在 `at_mode=intercept/immediate/force_close` 时生效）。命中后，窗口逻辑只会洗刷掉 **@AI 自己的 At 组件**，不会移除或折叠其他人的 At；其他人相关的原始 At 与解析结果仍需正常保留进缓存/转正/历史。 可选 `whitelist`、`blacklist`。 |
| `group_wait_window_merge_at_user_list` | list | `[]` | @消息窗口接管的用户ID列表（在 `at_mode=intercept/immediate/force_close` 时生效）。留空表示对所有用户生效；无论名单如何命中，窗口侧都只洗刷 AI 自己的 At，不洗刷他人的 At，不折叠重复的他人 At。 |

等待窗口吸收的消息如果本身被 AstrBot 视为唤醒消息（例如 `@AI` 或平台未忽略的 `@全体成员`），插件会在缓存后消费当前事件的默认 LLM 兜底，避免同一条消息被平台默认回复链再次处理。窗口消息的读取、回落、保存与清理仍只依赖 `sender_id + gww_token` 或显式的 Smart 融合组，不依赖这个事件标记，因此不会扩大窗口匹配范围。

### 窗口消息的回落机制

当窗口锚点消息经过读空气AI判定"不回复"后，插件会自动将当前窗口批次内的所有窗口缓冲消息（`window_buffered=True`）转为普通缓存。该机制通过窗口令牌（`gww_token`）精确绑定当前批次，具备三层隔离：

- **会话隔离**（`chat_id`）：不同群聊/私信之间互不影响
- **用户隔离**（`sender_id`）：仅转换当前窗口所属用户的消息，同群其他用户的窗口消息不受影响
- **窗口隔离**（`gww_token`）：同一用户先后或并发存在的多个窗口之间令牌不同，旧窗口的转换不会误伤新窗口的缓存消息

回落后的消息等同于普通缓存消息：参与 Phase-1 正式转正、冷群自动转正、按原始时间戳与其他普通消息统排顺序。这确保了下一次成功触发回复时上下文先后顺序始终正确，旧窗口消息不会再被 Phase-2 错误拼接。

窗口内消息会完整走普通缓存的图片/At/系统提示过滤链路。过滤后若内容严格等于空字符串 `""`，不会缓存、不会计入窗口数量，但会刷新窗口 deadline；若只剩空格、换行或制表符，则仍按有内容保留。读空气 AI、普通回复的上下文拼接、AI 回复的追加消息标记、Phase-2 转正与清理均按 `sender_id + gww_token` 精确处理；当 Smart 批次为多个窗口建立融合组时，上述读/转/存/清操作会改按该融合组统一处理，融合组只包含本批次显式标记的窗口，不会扫描其它窗口，也不会覆盖已有其它融合组。Smart 自身吸收的 follower 不经过窗口缓存过滤链路，不会因为“戳一戳不进入窗口缓存”或窗口空内容过滤而被漏掉；它们只是在给 AI 看时复用“追加消息”展示格式。主动对话生成流程不会读取尚未转正的窗口缓冲消息，也不会读取普通链路临时持有的 Smart 批次快照；它会在触发前等待已通过概率/强制触发的普通候选链路和活跃等待窗口。窗口消息的正式保存仍由普通回复 Phase-2 或冷群转正处理；若普通链路因主动/转正 owner 等待超时回退缓存，同窗口消息或同融合组窗口消息会移除 `window_buffered` 标记转为普通缓存并保留原始时间戳。融合后的大窗口不重新套用 `group_wait_window_max_extra_messages` 数量限制：各原窗口在进入融合前已按自身配置限制过，融合阶段只负责把这些已存在的窗口消息按时间线交给当前批次处理。

## 表情过滤

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_emoji_filter` | bool | `false` | 检测纯表情/贴图消息，降低其触发概率 |
| `emoji_probability_decay` | float | `0.7` | 衰减系数。`0.7` 表示概率降低到原来的 30%（即衰减 70%） |
| `emoji_decay_min_probability` | float | `0.1` | 衰减后的概率下限，确保不会降为零 |

## 消息质量预判

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_message_quality_scoring` | bool | `false` | 根据消息内容质量动态调整概率 |
| `message_quality_question_boost` | float | `0.15` | 疑问句/话题性消息的概率提升量（+10%） |
| `message_quality_water_reduce` | float | `0.1` | 纯水聊/复读消息的概率降低量（-10%） |
| `message_quality_water_words` | list | [内置值，53 项](../_conf_schema.json) | 消息文本去除首尾空格后完全等于列表中某个词时，触发水消息概率降低。可直接增删改，配置是什么就是什么。 |
| `message_quality_question_words` | list | [内置值，40 项](../_conf_schema.json) | 消息文本中包含列表中某个词时，触发疑问句概率提升。问号（？?）始终自动检测，无需填入。可直接增删改，配置是什么就是什么。 |

## 回复密度限制

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_reply_density_limit` | bool | `true` | 限制单位时间内的回复频率，防止刷屏 |
| `reply_density_window_seconds` | int | `300` | 统计时间窗口（秒），默认5分钟 |
| `reply_density_max_replies` | int | `3` | 窗口内最大回复次数（硬限制），达到后停止回复 |
| `reply_density_soft_limit_ratio` | float | `0.6` | 软限制比例。默认 0.6 表示达到 60%（即 4×0.6≈2 次）时开始提示AI减少回复 |
| `reply_density_ai_hint` | bool | `true` | 软限制触发时是否在提示词中告知AI当前状态 |

## 注意力机制

### 基础配置

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_attention_mechanism` | bool | `false` | 启用多用户注意力追踪。每个用户有 0-1 之间的连续注意力值。开启后会替代传统的 `after_reply_probability` 回复后临时提升模式，两者互斥 |
| `attention_increased_probability` | float | `0.9` | 注意力最大提升概率参考值，作为高注意力时的概率上限参考。实际概率 = 当前概率 + (参考值 − 当前概率) × 注意力分数 × 情绪因子，渐进式计算 |
| `attention_decreased_probability` | float | `0.1` | 注意力最低概率参考值，注意力很低或情绪负面时的概率保底下限 |
| `attention_duration` | int | `120` | 不活跃用户清理阈值基数。超过此值×3秒无交互记录的用户会被清理出追踪列表。后台衰减不受此值影响 |
| `attention_max_tracked_users` | int | `10` | 最大同时追踪用户数 |

### 衰减与变化

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `attention_decay_halflife` | int | `300` | 注意力指数衰减半衰期（秒）。公式：`新分数 = 旧分数 × 0.5^(经过时间/半衰期)`。衰减在每次访问档案时自动计算，同时后台每60秒对所有已追踪用户执行一次定期衰减，确保静默期间注意力仍持续平滑下降 |
| `attention_boost_step` | float | `0.4` | 回复用户时注意力提升步长（范围0-1）。此步长在指数衰减之后独立叠加，不参与衰减计算：`最终注意力 = 衰减后分数 + boost_step`（上限1.0） |
| `attention_decrease_step` | float | `0.1` | 回复某用户后，同群其他被追踪用户的注意力降低步长（范围0-1）。执行顺序：先衰减，再减此步长。与 `attention_decay_on_no_reply_step` 是独立配置 |
| `enable_attention_decay_on_no_reply` | bool | `true` | 控制普通概率路径进入读空气判断后未回复时的注意力扣减。关闭后仍保留按时间计算的自然衰减。等待续谈的保护期内不会提前扣减。 |
| `attention_decay_on_no_reply_step` | float | `0.2` | 普通概率路径消息被读空气判定不回复时的单次注意力衰减幅度 |
| `attention_decay_on_no_reply_min_threshold` | float | `0.3` | 只有当前注意力高于此值时，未回复衰减才生效；低于此值跳过，防止过度惩罚 |

> **衰减机制重要说明**：
> - 所有衰减（注意力、情绪）都使用指数公式 `0.5^(elapsed/halflife)`，不是线性也不是固定时间清零
> - 后台每60秒对所有已追踪用户执行一次统一衰减，**不依赖消息事件触发**。静默期间注意力仍会持续下降并落盘保存
> - 后台衰减任务只在**群聊功能总开关 + 注意力机制**同时启用时才启动；关任意一个都不会运行
> - 衰减使用独立的 `last_decay_time` 基线追踪，与 `last_interaction`（交互时间）解耦，同一请求链路中多次访问不会重复衰减
> - 注意力提升/降低步长（boost/step）不参与衰减计算公式，始终在衰减之后独立加减

### 情绪检测

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_attention_emotion_detection` | bool | `false` | 是否启用注意力机制的消息情感检测。开启后分析消息正负面情绪调整情绪值；关闭则所有回复视为正面交互 |
| `emotion_decay_halflife` | int | `600` | 情绪值（-1到+1）向中性值0衰减的半衰期（秒）。公式与注意力衰减相同 `0.5^(elapsed/halflife)`，共用同一套后台定期衰减机制 |
| `emotion_boost_step` | float | `0.1` | 被回复用户情绪基础提升幅度（范围0-1）。中性消息时的默认提升值 |
| `attention_enable_negation` | bool | `true` | 是否启用否定词检测。开启后"不讨厌"不会被误判为负面情绪 |
| `attention_positive_emotion_boost` | float | `0.1` | 检测到正面消息时在基础提升之上的额外情绪提升 |
| `attention_negative_emotion_decrease` | float | `0.15` | 检测到负面消息时的情绪降低幅度（替代基础提升） |
| `attention_emotion_keywords` | text | [内置值，187 字符](../_conf_schema.json) | 用于注意力机制的情感分析。JSON格式，包含'正面'和'负面'两类关键词。正面消息会额外提升情绪值，负面消息会降低情绪值。注意：这与情绪追踪系统(mood_keywords)是独立的配置 |
| `attention_negation_words` | list | `["不", "没", "别", "非", "无", "未", "勿", "莫", "不是", "没有", "别再", "一点也不", "根本不", "从不", "绝不", "毫不"]` | 用于注意力机制情感检测的否定词列表。当情感关键词前出现这些词时，会忽略该关键词。可自定义添加。注意：这与情绪追踪系统的否定词列表是独立的 |
| `attention_negation_check_range` | int | `5` | 在情感关键词前检查多少个字符范围内是否有否定词。默认5个字符，可覆盖'一点也不讨厌'等情况 |

### 注意力溢出

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_attention_spillover` | bool | `true` | 对一个用户的高注意力会"溢出"到同群其他用户 |
| `attention_spillover_ratio` | float | `0.35` | 溢出比例。其他用户可获得最高注意力用户此比例的溢出加成，基于衰减后活跃度计算 |
| `attention_spillover_decay_halflife` | int | `90` | 溢出效果衰减半衰期。溢出活跃度随时间指数衰减，与注意力衰减共用同一公式 |
| `attention_spillover_min_trigger` | float | `0.4` | 只有最高注意力分数超过此阈值才会产生溢出效果，避免冷淡对话时误触发 |

### 注意力冷却

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_attention_cooldown` | bool | `true` | 启用注意力冷却。它是正式冷却总开关：开启后，普通概率路径消息 no-reply 会进入冷却链路；若同时开启待冷却保护层，则先进入待冷却再决定是否升级为正式冷却；若关闭待冷却保护层，则直接进入正式冷却 |
| `enable_cooldown_auto_release` | bool | `true` | 是否允许正式冷却在超时后自动解冻；关闭时只会在该用户最终被 AI 回复时解除 |
| `cooldown_max_duration` | int | `600` | 正式冷却的最大持续时间（秒） |
| `cooldown_trigger_threshold` | float | `0.3` | 触发冷却的注意力阈值 |
| `enable_pending_attention_cooldown` | bool | `true` | 启用未接续谈保护层。开启后先进入待冷却，再视同一用户后续消息决定是否升级为正式冷却；关闭后将直接进入正式冷却 |
| `pending_cooldown_grace_user_messages` | int | `1` | 未接续谈保护阶段最多观察同一用户后续多少条自己的消息 |
| `pending_cooldown_max_wait_seconds` | int | `60` | 未接续谈保护最长等待时间（秒），超时后自动失效 |
| `pending_cooldown_same_user_probability_floor` | float | `0.18` | 未接续谈保护期间给同一用户保留的最低概率保护 |

> **重要说明**：
> - 这套机制分为两段：**待冷却（未接续谈保护）** 和 **正式冷却**。待冷却是否启用由 `enable_pending_attention_cooldown` 单独控制；正式冷却则由 `enable_attention_cooldown` 总控。
> - “读空气未回复衰减”现在是独立机制：未开启冷却时，可直接对普通 no-reply 执行衰减；开启冷却后，只有在用户正式进入冷却时才执行该衰减，待冷却阶段不会衰减。
> - `enable_cooldown_auto_release` / `cooldown_max_duration` 只作用于**正式冷却**，不作用于待冷却阶段。
> - 正式冷却与待冷却都只保存在**运行态内存**中，插件或平台重启后会清空，不再作为长期文件持久化。
> - 只有仍在当前会话注意力追踪列表中的用户，待冷却/正式冷却才有意义；若用户已不在注意力追踪列表中，会被自动从冷却名单中移除。
> - 这套保护补丁只作用于**普通概率路径消息**（非@AI、非关键词触发）。关键词唤醒和@AI消息不走这套误伤保护逻辑；但一旦这些路径最终成功触发回复，仍会统一解除正式冷却。

### 冷却升级迁移说明

以下旧配置项已移除，不再建议继续保留在配置文件中：

- `attention_decrease_on_no_reply_step` → `attention_decay_on_no_reply_step`
- `attention_decrease_threshold` → `attention_decay_on_no_reply_min_threshold`
- `cooldown_attention_decrease` → `attention_decay_on_no_reply_step`
- `enable_attention_decay_on_confirmed_no_reply` → `enable_attention_decay_on_no_reply`
- `confirmed_no_reply_attention_decrease_step` → `attention_decay_on_no_reply_step`
- `pending_cooldown_at_cancel_active` → 无替代，统一改为“最终成功回复即解除正式冷却”
- `skip_no_reply_decay_during_pending_reconnect` → 无替代，统一改为“待冷却观察期内固定不衰减”

升级后如果检测到这些旧键，插件会在启动日志中输出迁移提示。

同时，旧版独立 `cooldown_data.json` 中的冷却数据会在启动后由后台任务自动迁入当前运行态内存，再安全清理旧冷却残留；注意力、情绪等长期状态文件不会因此被删除。

## 对话疲劳

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_conversation_fatigue` | bool | `false` | 启用对话疲劳。连续对话后逐渐降低回复意愿，模拟真人节奏 |
| `fatigue_reset_threshold` | int | `300` | 疲劳重置的沉默时间（秒），不说话这么久后疲劳清零 |
| `fatigue_threshold_light` | int | `3` | 轻度疲劳的消息数阈值 |
| `fatigue_threshold_medium` | int | `5` | 中度疲劳的消息数阈值 |
| `fatigue_threshold_heavy` | int | `8` | 重度疲劳的消息数阈值 |
| `fatigue_probability_decrease_light` | float | `0.1` | 轻度疲劳的概率衰减 |
| `fatigue_probability_decrease_medium` | float | `0.2` | 中度疲劳的概率衰减 |
| `fatigue_probability_decrease_heavy` | float | `0.35` | 重度疲劳的概率衰减 |
| `fatigue_closing_probability` | float | `0.3` | 中度/重度疲劳时 AI 发出结束语（如"我先忙了"）的概率。轻度疲劳不触发 |

## 动态时段概率

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_dynamic_reply_probability` | bool | `false` | 根据一天中的不同时段调整回复概率 |
| `reply_time_periods` | text | [内置值，178 字符](../_conf_schema.json) | 时段配置，JSON字符串格式。每个时段含 `name`、`start`、`end`、`factor` |
| `reply_time_transition_minutes` | int | `30` | 时段之间的平滑过渡时间（分钟） |
| `reply_time_use_smooth_curve` | bool | `true` | 使用正弦曲线（而非线性）过渡 |
| `reply_time_min_factor` | float | `0.1` | factor 最小值限制 |
| `reply_time_max_factor` | float | `2.0` | factor 最大值限制 |

## 拟人模式

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_humanize_mode` | bool | `false` | 启用拟人化行为模式，模拟人类的"沉默→关注→参与"对话节奏 |
| `humanize_silent_mode_threshold` | int | `3` | 连续 N 条消息未回复后进入沉默状态 |
| `humanize_silent_max_duration` | int | `600` | 沉默最长持续时间（秒） |
| `humanize_silent_max_messages` | int | `8` | 沉默中收到 N 条消息后自动醒来 |
| `humanize_enable_dynamic_threshold` | bool | `true` | 动态调整消息计数阈值 |
| `humanize_base_message_threshold` | int | `1` | 动态阈值的基础值 |
| `humanize_max_message_threshold` | int | `3` | 动态阈值的最大值 |
| `humanize_include_decision_history` | bool | `true` | 在AI决策中包含历史决策记录，保持一致性 |
| `humanize_interest_keywords` | list | `[]` | 兴趣话题关键词。检测到时提升回复概率 |
| `humanize_interest_boost_probability` | float | `0.3` | 兴趣话题的概率提升量 |

## 主动对话

总开关和全局群聊名单先行。还必须满足主动对话开关、主动群白名单和各项触发条件。重启后需先收到该会话的有效群消息以确定平台实例和机器人路由。路由不明时跳过，不会选择同类平台的第一个账号。

### 基础配置

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_proactive_chat` | bool | `false` | 启用主动对话。群聊沉默一段时间后，AI自动发起话题 |
| `proactive_silence_threshold` | int | `600` | 群聊沉默多久后可能触发主动对话（秒，默认30分钟） |
| `proactive_probability` | float | `0.3` | 满足条件后主动发言的概率 |
| `proactive_check_interval` | int | `60` | 定时检查间隔（秒） |
| `proactive_normal_reply_cooldown` | int | `60` | 普通对话冷静期。AI 通过普通回复流程成功回复后，在该时间内主动对话不会触发，避免刚正常回完又立刻主动发言；设为 0 表示关闭这层冷静期 |
| `proactive_enabled_groups` | list | `[]` | 在哪些群组中启用主动对话功能。留空则在所有群聊中启用；填写群号则只在指定群组中启用。仅在群聊总开关和全局群聊名单允许的范围内生效 |
| `proactive_prompt` | text | [内置值，2465 字符](../_conf_schema.json) | 主动发起对话时给AI的专用提示词。留空则使用默认提示。可以定制AI主动发言的风格和话题方向。 |
| `proactive_gen_fallback_provider_ids` | list | `[]` | 主动对话【生成】AI的备用提供商列表（有序）。主动对话生成默认直连平台当前配置的默认回复AI，且超时由平台管理；当该调用【报错 / 超时 / 返回空】时，会按列表顺序自动换用下一个备用提供商重试。 |
| `proactive_retry_prompt` | text | [内置值，352 字符](../_conf_schema.json) | 【拟人化核心功能】当AI主动说话后没人回应，再次尝试时的专用提示词。会在这个提示词后附加上次发送的内容。留空则使用默认提示。可以定制AI被忽视后的反应风格（委屈/幽默/换话题等） |
| `proactive_generation_timeout_warning` | int | `15` | 主动对话AI生成内容耗时超过此阈值时会在日志中显示警告。默认15秒。如果AI响应较慢，可以适当调高此值 |
| `proactive_reply_context_prompt` | text | [内置值，331 字符](../_conf_schema.json) | 【读空气AI】当用户回复主动对话时，添加到决策AI提示词中的上下文说明。用于帮助AI理解这是对主动对话的回复。留空使用默认提示词。支持自定义，可以根据你的人格调整提示语气和内容。 |

### 用户活跃要求

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `proactive_require_user_activity` | bool | `true` | 要求有用户近期活跃才触发（避免在深夜没人的群自言自语） |
| `proactive_min_user_messages` | int | `3` | 近期至少有这么多条用户消息 |
| `proactive_user_activity_window` | int | `300` | 活跃时间窗口（秒） |

### 失败保护

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `proactive_max_consecutive_failures` | int | `3` | 连续被无视 N 次后进入冷却 |
| `proactive_cooldown_duration` | int | `1800` | 冷却持续时间（秒） |
| `proactive_failure_sequence_probability` | float | `-1` | 【功能说明】控制每次失败是否计入连续失败次数。 |
| `proactive_failure_threshold_perturbation` | float | `0.0` | 围0-1。 |

### 安静时段

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `proactive_enable_quiet_time` | bool | `false` | 启用安静时段限制 |
| `proactive_quiet_start` | string | `"23:00"` | 安静时段开始 |
| `proactive_quiet_end` | string | `"07:00"` | 安静时段结束 |
| `proactive_transition_minutes` | int | `30` | 安静时段边界平滑过渡 |

### AI 判断

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_proactive_ai_judge` | bool | `false` | 主动发言前由主动对话预判断AI判断当前是否适合说话 |
| `proactive_ai_judge_include_persona` | bool | `true` | 是否为主动对话预判断AI自动注入判断专用人格。开启时默认跟随当前会话当前生效的人格；关闭时按中性时机判断执行 |
| `proactive_ai_judge_persona_name` | string | `""` | 仅在 `proactive_ai_judge_include_persona=true` 时生效。留空=使用当前会话当前生效的人格（推荐）；填写完整人格名=强制让主动对话预判断AI按该人格判断当前是否适合开口。若找不到则自动回退 |
| `proactive_ai_judge_prompt` | text | [内置值，845 字符](../_conf_schema.json) | 主动对话预判断提示词。留空使用默认提示词。Web 面板可展开查看完整默认内容；传统配置页面不会显示这段预览，如需查看建议到 Web 面板对应配置项处查看。开启额外推理时无需手动写入推理协议；若缺失，系统会自动补充并保留你的原始提示词正文 |
| `proactive_ai_judge_timeout` | int | `15` | 主动对话预判断超时（秒）。该判断链路仍使用独立的 `provider.text_chat()` 直连方式，与回复生成 Hook 链分离 |
| `enable_proactive_ai_reasoning` | bool | `false` | 开启主动对话判断AI额外推理模式。AI必须先输出推理块，再在最后一行单独输出 yes/no；最终结论不得附带解释、前后缀或标点。推理块自动剥离。解析失败默认不触发（不进入冷却） |
| `proactive_ai_reasoning_log` | bool | `false` | 开启后将主动对话判断AI的推理相关内容输出到 AstrBot 日志 |
| `proactive_ai_reasoning_log_mode` | string | `"processed"` | 主动对话判断AI推理日志输出模式。`processed` = 输出解析后的额外推理块；`raw` = 输出模型原始完整文本 |

### 后续效果

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `proactive_use_attention` | bool | `true` | 主动对话使用注意力机制 |
| `proactive_temp_boost_probability` | float | `0.5` | 主动对话后临时概率提升 |
| `proactive_temp_boost_duration` | int | `120` | 临时提升持续时间（秒） |
| `enable_proactive_at_conversion` | bool | `false` | 主动对话是否转换为@消息 |
| `proactive_attention_reference_probability` | float | `0.7` | 【第1层控制】主动对话时，有多大概率参考注意力排行榜（前提：'启用注意力感知主动对话'=开启）。 |
| `proactive_attention_rank_weights` | string | `"1:55,2:25,3:12,4:8"` | 【第2层控制】当决定参考排行榜时，各排名用户被选中的权重。 |
| `proactive_attention_max_selected_users` | int | `2` | 【第3层控制】从候选池中最多选几个用户提示给AI。默认2个。💡说明：假设权重配置了6个排名（候选池6人），max=2表示每次从这6人中按权重随机选2个。如果设为1则每次只选1人（更专注）；设为3则选3人（话题更丰富但可能分散）。建议1-3个。⚠️此值不能大于权重配置的排名数 |
| `proactive_focus_last_user_probability` | float | `0.6` | 【增强功能】当本次选中的用户中包含上次互动的用户时，有多大概率给AI特别标记'⭐可以延续之前的话题'。0=不标记，1=总是标记。默认0.6。⚠️重要：①这不影响用户选择，只是在已选中时增强提示；②只在参考排行榜且恰好选中上次用户时生效。建议0.4-0.7，让对话有连贯性但不僵化 |

## 自适应互动评分

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_adaptive_proactive` | bool | `true` | 根据用户互动效果自动调整主动对话策略 |
| `score_increase_on_success` | int | `15` | 成功获得回复时加分 |
| `score_decrease_on_fail` | int | `8` | 被无视时减分 |
| `score_quick_reply_bonus` | int | `5` | 快速获得回复的额外加分 |
| `score_multi_user_bonus` | int | `10` | 多人参与回复的额外加分 |
| `score_streak_bonus` | int | `5` | 连续成功的额外加分 |
| `score_revival_bonus` | int | `20` | 低分时重新获得互动的加分 |
| `interaction_score_decay_rate` | int | `2` | 每日自然衰减分数 |
| `interaction_score_min` | int | `10` | 最低分数 |
| `interaction_score_max` | int | `100` | 最高分数 |

## 主动对话时段概率

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_dynamic_proactive_probability` | bool | `false` | 按时段调整主动对话的概率 |
| `proactive_time_periods` | text | [内置值，179 字符](../_conf_schema.json) | 时段配置（与回复时段格式相同） |
| `proactive_time_transition_minutes` | int | `45` | 时段过渡时间 |
| `proactive_time_min_factor` | float | `0.0` | factor 最小值 |
| `proactive_time_max_factor` | float | `2.0` | factor 最大值 |
| `proactive_time_use_smooth_curve` | bool | `true` | 使用正弦曲线过渡 |

## 吐槽系统

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_complaint_system` | bool | `true` | 连续被无视时AI会"吐槽"或抱怨，让Bot更有性格 |
| `complaint_trigger_threshold` | int | `2` | 触发吐槽的最低连续被无视次数 |
| `complaint_max_accumulation` | int | `15` | 最大累积被无视次数 |
| `complaint_decay_on_success` | int | `2` | 成功获得回复时减少的累积次数 |
| `complaint_level_light` | int | `2` | 🔧新版本改进：累积失败达到此次数时，下一次主动对话会触发轻度吐槽（概率见下方配置）。可以 >= max_failures，因为吐槽基于累积失败次数，不受冷却重置影响。例如：设为2表示累积失败2次后有30%概率触发轻度吐槽。默认2次。建议2-4次 |
| `complaint_probability_light` | float | `0.3` | 达到轻度吐槽次数时，以多大概率真正触发吐槽。默认0.3（30%概率）。设置0.0=永不触发，1.0=必定触发 |
| `complaint_level_medium` | int | `3` | 🔧新版本改进：累积失败达到此次数时，下一次主动对话会触发明显吐槽（概率见下方配置）。 |
| `complaint_probability_medium` | float | `0.6` | 达到明显吐槽次数时，以多大概率真正触发吐槽。默认0.6（60%概率）。设置0.0=永不触发，1.0=必定触发 |
| `complaint_level_strong` | int | `4` | 🔧新版本改进：累积失败达到此次数时，下一次主动对话会触发强烈吐槽（概率见下方配置）。 |
| `complaint_probability_strong` | float | `0.8` | 达到强烈吐槽次数时，以多大概率真正触发吐槽。默认0.8（80%概率）。设置0.0=永不触发，1.0=必定触发 |
| `complaint_decay_check_interval` | int | `21600` | 多久检查一次累积失败次数是否需要时间衰减。默认21600秒(6小时)。建议3600-43200秒(1-12小时) |
| `complaint_decay_no_failure_threshold` | int | `43200` | 多久没有新的主动对话失败后，开始自然衰减累积失败次数。默认43200秒(12小时)。建议21600-86400秒(6-24小时) |
| `complaint_decay_amount` | int | `1` | 每次时间衰减时，减少多少累积失败次数。默认1次。建议1-2次 |

## 情绪系统

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_mood_system` | bool | `true` | 启用情绪追踪，检测对话中的情绪变化并影响AI回复语气 |
| `enable_negation_detection` | bool | `true` | 检测否定表达（如"不"、"没有"等） |
| `mood_decay_time` | int | `300` | 情绪自然衰减时间（秒） |
| `mood_cleanup_threshold` | int | `3600` | 清理过期情绪记录的时间阈值 |
| `mood_cleanup_interval` | int | `600` | 情绪清理检查间隔 |
| `negation_words` | list | `["不", "没", "别", "非", "无", "未", "勿", "莫", "不是", "没有", "别再", "一点也不", "根本不", "从不", "绝不", "毫不"]` | 用于情绪检测的否定词列表。当情绪关键词前出现这些词时，会忽略该关键词。可自定义添加(留空将使用默认代码硬编写的配置) |
| `negation_check_range` | int | `5` | 在情绪关键词前检查多少个字符范围内是否有否定词。默认5个字符，可覆盖'一点也不开心'等情况 |
| `mood_keywords` | text | [内置值，405 字符](../_conf_schema.json) | 各种情绪对应的关键词列表(JSON格式)。可自定义添加或修改情绪类型和关键词 |

## 频率调整器

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_frequency_adjuster` | bool | `true` | 分析群聊消息节奏，自动调整回复频率 |
| `frequency_ai_include_persona` | bool | `true` | 是否为频率判断AI自动注入判断专用人格。开启时默认跟随当前会话当前生效的人格，并按该人格在当前时段下应有的活跃倾向判断；关闭时按中性群聊参与强度判断 |
| `frequency_ai_persona_name` | string | `""` | 仅在 `frequency_ai_include_persona=true` 时生效。留空=使用当前会话当前生效的人格（推荐）；填写完整人格名=强制让频率判断AI按该人格判断“正常 / 过于频繁 / 过少”。若找不到则自动回退 |
| `frequency_check_interval` | int | `180` | 分析间隔（秒） |
| `frequency_analysis_timeout` | int | `20` | 分析超时 |
| `frequency_adjust_duration` | int | `360` | 调整效果持续时间 |
| `frequency_analysis_message_count` | int | `15` | 参与分析的消息数量 |
| `frequency_min_message_count` | int | `8` | 最少消息数才进行分析 |
| `frequency_decrease_factor` | float | `0.75` | 降低频率系数 |
| `frequency_increase_factor` | float | `1.1` | 提升频率系数 |
| `frequency_min_probability` | float | `0.01` | 调整后概率下限 |
| `frequency_max_probability` | float | `0.6` | 调整后概率上限 |
| `enable_frequency_ai_reasoning` | bool | `false` | 开启频率判断AI额外推理模式。AI必须先输出推理块，再在最后一行单独输出「正常/过于频繁/过少」之一；最终结论不得附带解释、前后缀或标点。推理块自动剥离。解析失败默认不调整概率 |
| `frequency_ai_reasoning_log` | bool | `false` | 开启后将频率判断AI的推理相关内容输出到 AstrBot 日志 |
| `frequency_ai_reasoning_log_mode` | string | `"processed"` | 频率判断AI推理日志输出模式。`processed` = 输出解析后的额外推理块；`raw` = 输出模型原始完整文本 |

## 打字模拟

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_typing_simulator` | bool | `true` | 模拟打字延迟，根据回复长度等待相应时间后发送 |
| `typing_speed` | float | `15.0` | 打字速度（字符/秒） |
| `typing_max_delay` | float | `3.0` | 最大延迟（秒） |
| `typing_delay_timeout_warning` | int | `5` | 打字延迟模拟耗时超过此阈值时会在日志中显示警告。默认5秒。一般情况下不需要修改 |

## 打字错误生成

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_typo_generator` | bool | `true` | 基于拼音相似性生成自然错别字，让AI回复更像真人打字 |
| `typo_error_rate` | float | `0.02` | 错别字概率（2% = 每50个字平均1个错别字） |
| `typo_homophones` | text | [内置值，498 字符](../_conf_schema.json) | 【可自定义】自定义的同音字/错别字映射表(JSON格式)。格式: {"原字": ["替换字1", "替换字2"]}。此配置会与内置的默认同音字表合并，相同的字会覆盖默认值。留空使用默认配置 |
| `typo_min_text_length` | int | `5` | 文本长度低于此值时不添加错字。默认5个字符 |
| `typo_min_chinese_chars` | int | `3` | 文本中汉字数量低于此值时不添加错字。默认3个汉字 |
| `typo_min_message_length` | int | `10` | 消息长度低于此值时直接跳过错字处理。默认10个字符 |
| `typo_min_count` | int | `0` | 每条消息最少添加几个错字（保底数量）。默认0，表示可能不添加任何错字 |
| `typo_max_count` | int | `2` | 每条消息最多添加几个错字（上限）。默认2个 |

## 重复过滤

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_duplicate_filter` | bool | `true` | 检测AI是否发送了重复内容并过滤 |
| `duplicate_filter_check_count` | int | `5` | 检查最近 N 条回复 |
| `enable_duplicate_time_limit` | bool | `true` | 启用重复检测时间限制 |
| `duplicate_filter_time_limit` | int | `1800` | 时间限制（秒），超过此时间的旧回复不参与重复检测 |

## 记忆系统

按当前会话的实际人格解析记忆范围。外部记忆插件、模型与 API 版本各自配置，未安装相应服务时不保证有记忆返回。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_memory_injection` | bool | `false` | 将长期记忆注入AI上下文，让AI记住之前的对话 |
| `memory_plugin_mode` | string | `"auto"` | 记忆模式：`auto`（自动检测，优先 LivingMemory → 回退 Legacy → 都没有则跳过）、`legacy`（传统模式，稳定性高）、`livingmemory`（智能模式，混合检索+人格隔离）。auto 模式下两个插件都安装时优先使用 LivingMemory，都未安装时自动跳过记忆注入不会报错 |
| `memory_insertion_timing` | string | `"post_decision"` | 记忆注入时机：`pre_decision`（决策前，记忆影响"是否回复"）、`post_decision`（决策后，记忆只影响"回复内容"） |
| `livingmemory_version` | string | `"auto"` | LivingMemory 架构版本适配方式：`auto`（推荐，自动识别 v2/v1）、`v2`（2.x+ 新架构）、`v1`（1.x 旧架构） |
| `livingmemory_persona_compat_mode` | string | `"auto"` | LivingMemory 人格ID兼容模式：`auto`（推荐，自动尝试新版/旧版人格接口）、`resolver_only`、`legacy_only`、`off` |
| `livingmemory_top_k` | int | `5` | 召回的记忆条数，仅在 livingmemory 模式或 auto 检测到 LivingMemory 时有效 |

## 工具提示

工具提醒属于文字提示。工具、技能和子代理的实际权限由 AstrBot 的会话配置、人格及上游工具筛选决定。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_tools_reminder` | bool | `false` | 在模型请求准备阶段，根据当前会话实际可用的工具生成文字提醒。平台负责组装和授权，插件不会把其他会话或已停用的工具加入请求。此开关只改变提醒文本。 |
| `tools_reminder_persona_filter` | bool | `false` | 在当前会话工具范围内，按实际选中的人格进一步收窄提醒内容。无法取得可靠的人格或工具列表时可省略提示。不会给模型新增权限。 |

### 工具提醒的运行规则

提醒读取当前请求最终可见的工具列表。使用 `skills_like` 模式时遵循平台当轮工具边界。不会把全局注册表重新并入会话，也不会覆盖其他插件已经筛掉的工具。判断与主动对话的人格覆盖可单独配置。人格解析或工具提醒失败时，提醒允许省略。

### 历史保存与过滤

Skills 提示、工具调用指引、工具列表提醒、情绪参考和逐插件补充信息为本轮输入。历史保存会清理这些临时标记，工具调用参数和结果按「消息缓存」中的单次保留长度限制保存。

## 内容过滤

输出过滤控制发给用户的内容，保存过滤控制历史。两套规则分别设置，普通回复和主动对话共用。完整送达时保存路径使用清理协议标记后的原文，不带装饰性错字。部分投递失败时只保留能确认送达的正文片段。

主动发言直接交给原平台实例发送，普通回复的表情插件可能没有机会处理 `&&happy&&` 等标签。需要移除时，可以手动把 `&&*&&` 加入相应的规则列表。**默认没有这条规则**。它会删除成对的 `&&` 和中间所有内容，例如代码 `a && b && c` 中的 `b` 也会被删除。群里经常讨论代码时请谨慎使用。

以下以完整送达的主动发言 `早安&&happy&&` 为例，已开启的过滤项均已填写上述规则。

| 开启的过滤 | 群里收到的内容 | 官方会话和插件自定义历史 |
| --- | --- | --- |
| 都关闭 | `早安&&happy&&` | `早安&&happy&&` |
| 仅输出 | `早安` | `早安&&happy&&` |
| 仅保存 | `早安&&happy&&` | `早安` |
| 两项都开 | `早安` | `早安` |

主动发言的输出过滤后如无正文，会跳过发送。如果只有保存结果为空，消息仍会发出，两份历史都不写空的 AI 回复。主动重试也不再引用这条空正文。平台原生群消息记录按实际发送内容保存。

### 配置项总览

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_output_content_filter` | bool | `false` | 在 AI 回复发送给用户前进行过滤 |
| `output_content_filter_rules` | list | `["<思考>*</思考>", "<think>*</think>", "<thinking>*</thinking>", "{{>*[正式回复]", "[内部提示]*>}}"]` | 输出过滤规则列表 |
| `enable_save_content_filter` | bool | `false` | 在保存到历史记录前进行过滤 |
| `save_content_filter_rules` | list | `["<analysis>*</analysis>", "<reasoning>*</reasoning>", "{{>*[开始回复]", "[系统备注]*>}}"]` | 保存过滤规则列表 |

### 规则语法

每条规则由 **开始标记** + 通配符 `*` + **结束标记** 组成，支持三种模式：

#### 1. 范围过滤（Range）

```
<开始标记>*<结束标记>
```

移除两个标记之间的**所有内容（包含标记本身）**。会在整段文本中**循环匹配**，直到找不到为止。

**示例：**
```
规则: [思考]*[/思考]
原文: 你好 [思考] 让我想想怎么回 [/思考] 今天天气不错 [思考] 再看看 [/思考] 对吧
结果: 你好  今天天气不错  对吧
```

#### 2. 头部过滤（Head）

```
{{>*<结束标记>
```

从文本**开头**到结束标记（包含标记）全部移除。**只匹配第一次出现**，不循环。

**示例：**
```
规则: {{>*[系统指令结束]
原文: [系统指令] 你是一个AI助手 [系统指令结束] 好的，我来回答你的问题
结果:  好的，我来回答你的问题
```

#### 3. 尾部过滤（Tail）

```
<开始标记>*>}}
```

从开始标记（包含标记）到文本**末尾**全部移除。**只匹配第一次出现**，不循环。

**示例：**
```
规则: [内部标记]*>}}
原文: 这是我的回答 [内部标记] 下面是一些内部元信息不需要发出去
结果: 这是我的回答
```

### 过滤执行顺序

#### 规则按顺序逐条执行，后一条在前一条的结果上继续过滤

```python
# 伪代码
for rule in rules:
    content = apply_rule(content, rule)
```

这意味着规则列表中排在后面的规则看到的是前面规则已经过滤过的文本。**规则顺序会影响最终结果。**

**示例：规则顺序的影响**
```
规则1 (tail): [A]*>}}
规则2 (range): [A]*[B]

原文: 保留内容 [A] 垃圾 [B] 更多
→ 规则1 执行后: 保留内容         （[A] 及之后全部移除）
→ 规则2 执行后: 保留内容         （找不到 [A]*[B] 的匹配，无变化）

如果规则顺序反过来:
→ 规则2 先执行: 保留内容  垃圾       （[A] [B] 范围被移除，但 [B] 后面的 " 更多" 还在）
→ 规则1 再执行: 保留内容  垃圾       （此时文本中已无 [A]，Tail 规则不触发）
```

> **建议**：把范围最广的规则（如 Head/Tail）放在前面，精细的范围规则放在后面。

#### 三种模式内部的重复匹配行为不同

| 模式 | 内部行为 |
|------|----------|
| Range `A*B` | **循环匹配** — `while True` 反复查找删除，直到文本中再无匹配 |
| Head `{{>*B` | **单次匹配** — 只找第一个 `B` 标记，从开头砍到那里就停 |
| Tail `A*>}}` | **单次匹配** — 只找第一个 `A` 标记，从那里砍到末尾就停 |

**Head 不会帮你清理第二个同类标记：**
```
规则: {{>*[END]
原文: 垃圾 [END] 好内容 [END] 更多好内容
结果:  好内容 [END] 更多好内容
                ↑ 第二个 [END] 没有被处理
```

如果确实需要清理后面的 `[END]`，可以追加一条 Tail 规则 `[END]*>}}` 收尾。

#### 交错叠加不会出问题

三种模式可以自由组合。例如 Head 砍掉前半段 → Range 挖掉中间的标记块 → Tail 去掉末尾的元信息，每条规则在之前的结果上独立执行，系统不会崩溃或产生错误输出。

### 适用场景

| 场景 | 推荐模式 | 示例规则 |
|------|----------|----------|
| 移除 AI 的思考过程 | Range | `<thinking>*</thinking>` |
| 移除其他插件注入的提示词块 | Range | `[第三方提示]*[/第三方提示]` |
| 去掉 AI 回复开头的系统指令残留 | Head | `{{>*[指令结束]` |
| 去掉 AI 回复末尾的内部元信息 | Tail | `[内部]*>}}` |
| 同时清理多种标记 | 多规则组合 | 见上方示例 |

### 与 AI 思考链过滤的关系

判断型 AI 先过滤思考文本，再区分 yes、no、空响应和无效格式。回复正文会清理开头的伪引用标签和代码块外的推理标记。平台真实引用组件、代码示例和单独启用的推理展示由各自的路径处理。

## 回复生成

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `reply_ai_prompt_mode` | string | `"append"` | 回复提示词模式。`append`：追加到内置提示后；`override`：完全替换。无论哪种模式，这一层都属于**运行时生成回复用的提示词**，不会作为普通历史正文持久化保存；当 `concurrent_mode=smart` 且开启 `enable_smart_batch_reply_hint` 时，决策阶段和回复阶段分别动态插入 Smart 批次提示（决策阶段侧重判断对象、回复阶段侧重如何组织回复） |
| `reply_ai_extra_prompt` | text | `""` | 自定义回复提示词。用于约束「生成最终回复内容」的 AI；建议保持“直接生成要发出去的话”的职责边界，不要写成 yes/no 判断口吻，也不要继续强化“先判断再说”的内部取舍描述；同时不要要求模型把内心想法、思考过程、系统提示词、工具/搜索过程或其他元信息写进最终发言。留空时回退到代码内置默认提示词；该提示词本身属于运行时指令，不应被保存到历史中；若需查看默认提示词正文，建议到 Web 面板对应配置项处查看预览，传统配置页面不会显示这段默认提示词预览；Smart 批次提示增强生效时，决策阶段和回复阶段会分别注入可自动过滤的 Smart 提示 |

普通群回复在本轮收齐后交给平台装饰和发送，可继续使用平台分段。工具产生的中间文本只有确认发送后才记为已回复。请求前缀稳定性有利于缓存复用，命中率和费用以提供商统计为准。

## 历史管理指令

群聊指令要求群聊总开关和群名单允许。下列三项均为独立的执行者白名单。填写后仅名单内用户能执行，管理员也需显式列入。Web 上的维护操作使用面板的登录权限。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `plugin_gcp_reset_allowed_user_ids` | list | `[]` | 群聊全局重置 `gcp_reset` 的用户 ID。空名单仅限 AstrBot 管理员。 |
| `plugin_gcp_reset_here_allowed_user_ids` | list | `[]` | 群聊当前会话重置 `gcp_reset_here` 的用户 ID。空名单仅限 AstrBot 管理员。 |
| `gcp_clear_image_cache_allowed_user_ids` | list | `[]` | 群聊图片描述缓存清理 `gcp_clear_image_cache` 的用户 ID。空名单仅限 AstrBot 管理员。 |

`gcp_reset` 和 `gcp_reset_here` 分别持久化全局与单会话截止时间，过滤插件读取的官方对话、平台原生历史和本地备份。全局重置覆盖内存尚未加载的旧会话。插件不会删除平台数据库原件。清除图片描述缓存不等同于清除历史。

## 私聊功能（未完成）

1.0 只保留私信模块的加载和配置兼容。下列字段用于识别旧配置，请保持私信总开关关闭。私信功能没有纳入本次群聊验收范围。

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `enable_private_chat` | bool | `false` | 1.0 未完成私信功能，请保持关闭。下列私信字段保留用于兼容存量配置，插件 Web 不可修改。 |
| `private_enable_user_filter` | bool | `false` | 开启后，收到私信时会对发送者的用户ID进行名单检查。需配合下方的名单模式和用户名单使用。名单留空时此功能不生效 |
| `private_user_filter_mode` | string | `"blacklist"` | 选择名单的运作模式。黑名单模式：名单内用户的私信将被本插件忽略；白名单模式：仅处理名单内用户的私信 可选 `blacklist`、`whitelist`。 |
| `private_user_filter_list` | list | `[]` | 填写用户ID，根据上方名单模式作为黑名单或白名单生效。仅影响本插件的私信处理，不影响其他插件和平台。留空则不过滤任何用户 |
| `private_enable_message_aggregator` | bool | `false` | 开启后，当用户连续发送多条消息时，插件会等待一段时间将消息合并为一条再处理。适用于用户习惯分多条消息发送一段话的场景。合并的消息之间以两个换行分隔。关闭则每条消息独立处理 |
| `private_aggregator_wait_time` | float | `5.0` | 收到消息后等待多长时间无新消息，才将聚合后的消息提交处理。每次收到新消息时计时器会重置。建议2-10秒。值越大等待越久、聚合越多，但用户体验上响应会更慢。默认5秒 |
| `private_aggregator_max_messages` | int | `20` | 单次聚合最多合并多少条消息。达到此上限后立即提交处理，不再等待新消息。设置-1表示不限制条数（系统保护上限50条）。默认20条 |
| `private_aggregator_separator` | string | `"\\n\\n"` | 多条消息合并时使用的分隔符。支持转义字符：\n表示换行。默认为两个换行符（即消息之间空一行）。例如：'\n'表示单换行，'\n---\n'表示用分隔线分隔 |
| `private_enable_aggregator_filter` | bool | `false` | 开启后，可以通过黑名单/白名单控制哪些用户启用消息聚合功能。未匹配的用户消息将直接处理（不聚合）。名单留空时此功能不生效（等同于关闭） |
| `private_aggregator_filter_mode` | string | `"blacklist"` | 选择聚合名单的运作模式。黑名单模式：名单内的用户不启用聚合（直接处理）；白名单模式：仅名单内的用户启用聚合 可选 `blacklist`、`whitelist`。 |
| `private_aggregator_filter_list` | list | `[]` | 填写用户ID，根据上方名单模式作为黑名单或白名单生效。控制哪些用户使用消息聚合功能。留空则不过滤任何用户（所有人都启用/禁用聚合，取决于聚合总开关） |
| `private_include_timestamp` | bool | `true` | 是否在消息前插入发送时间（年月日 星期几 时分秒），帮助AI感知对话发生的时间。与群聊的时间戳配置独立，互不影响 |
| `private_include_sender_info` | bool | `true` | ⚠️ 仅控制「冒号前系统元数据区」是否注入当前消息发送者的用户名和ID，同时控制 [系统提示] 触发方式说明的注入。与群聊的发送者信息配置独立，互不影响。 |
| `private_enable_image_processing` | bool | `false` | 开启后，私信消息中的图片将被转换为文字描述，让AI能理解图片内容。 |
| `private_image_to_text_provider_id` | string | `""` | 用于将图片转换为文字描述的AI提供商。留空则即使开启了图片处理，图片也会直接传递给AI（多模态模式）。 |
| `private_image_to_text_prompt` | text | `"请详细描述这张图片的内容"` | 图片转文字时发送给AI的提示词。可以根据需要自定义，例如要求AI重点描述图片中的文字内容、人物表情等 |
| `private_image_to_text_timeout` | int | `60` | 图片转文字AI调用的超时时间(秒)，超过此时间将放弃转换并使用占位符。建议根据你的AI提供商速度调整，默认60秒 |
| `private_max_images_per_message` | int | `10` | 单条私信消息最多处理多少张图片。超出的图片将被忽略（用占位符替代）。 |
| `private_enable_image_description_cache` | bool | `false` | 私信尚未完成，建议保持关闭。缓存开关与群聊分别生效，共用同一份按图片内容匹配的描述文件 |
| `private_image_description_cache_max_entries` | int | `500` | 本地最多缓存多少条图片描述。超过时自动清理最旧记录（保留80%最新的）。 |
| `private_gcp_clear_image_cache_filter_mode` | string | `"blacklist"` | 私信功能尚未完成，建议保持关闭。若已启用私信，名单为空时仅限 AstrBot 管理员清理图片缓存。非空名单可按 whitelist 仅允许名单内用户，或按 blacklist 排除名单内用户。与群聊的清理权限分开。 |
| `private_gcp_clear_image_cache_filter_list` | list | `[]` | 填写用户ID，根据上方名单模式作为黑名单或白名单生效。控制哪些用户能在私信中使用gcp_clear_image_cache清除图片缓存指令。 |
| `private_enable_command_filter` | bool | `true` | 开启后，插件会忽略以指定前缀开头的私信消息（通常是指令消息），不进行任何处理，但不影响其他插件处理这些消息。此配置独立于群聊的指令过滤配置 |
| `private_command_prefixes` | list | `["/", "!", "#"]` | 需要过滤的私信指令前缀，如 /、!、# 等。当私信消息以这些前缀开头时，插件会跳过处理。留空表示不过滤任何前缀 |
| `private_enable_full_command_detection` | bool | `false` | 开启后，会检测私信消息是否为完整的指令（全字符串匹配）。例如：消息为'new'会被识别为指令并跳过处理，但'new你好'会被当作普通消息处理。需要先启用「私信：启用指令标识过滤」才生效 |
| `private_full_command_list` | list | `["new", "help", "reset"]` | 需要检测的完整指令列表（不包含前缀符号），如 new、help、reset 等。当私信消息（去除空白符后）完全等于列表中的某个指令时，插件会跳过处理。留空表示不检测。需要先启用「私信：启用完整指令字符串检测」才生效 |
| `private_enable_command_prefix_match` | bool | `false` | 开启后，会额外检测私信消息开头是否匹配配置的指令（前缀匹配），用于支持带参数的指令。例如：配置'add'后，'add 1 你好'会被识别为指令并跳过处理。此功能独立于完整指令检测，两者可同时启用 |
| `private_command_prefix_match_list` | list | `[]` | 需要进行前缀匹配的指令列表（不包含前缀符号），如 add、query、set 等。当私信消息开头以列表中的某个指令开头时，插件会跳过处理。留空表示不检测。需要先启用「私信：启用指令前缀匹配检测」才生效。⚠️匹配时会检测指令后是否为空格或消息结束，避免误匹配 |
| `private_chat_enable_debug_log` | bool | `false` | 开启后会私信消息处理输出更多详细的调试日志，便于排查问题和了解插件运行状态 |

[← 返回 README](../README.md) | [深度指南与常见问题](ARCHITECTURE.md) | [消息工作流程 →](MESSAGE_WORKFLOW.md) | [项目结构 →](PROJECT_STRUCTURE.md) | [桌面端兼容 →](DESKTOP_COMPATIBILITY.md)
