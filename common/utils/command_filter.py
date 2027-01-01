"""指令消息检测和短期指令标记。

这个模块支撑群聊入口的“两阶段指令过滤”：
1. 高优先级 handler 调用 CommandDetector 判断事件是不是命令。
2. 如果是命令，CommandMessageStore 用 message_id 记一小段时间。
3. 低优先级群聊 handler 再按相同 message_id 查询，命中就跳过 Chat Plus 回复管线。

这样设计的意图是“让命令继续交给 AstrBot/其他插件处理，同时防止 Chat Plus 把命令当聊天”。
检测器和存储器分开，是为了让检测逻辑保持无状态，短期跨 handler 通信由 store 单独负责。
"""

import time
from typing import Any

from ..models.config import MAX_COMMAND_MARKER_SECONDS, CommandFilterConfig
from ..parsers.component_normalizer import normalize_segment
from ..parsers.event_message_reader import extract_event_message_content
from .logging import log_always


class CommandMessageStore:
    """指令过滤器和群聊接收器共享的短期消息标记存储。

    存储内容:
        message_id -> 标记时间戳

    TTL 的存在很重要：高优先级和低优先级 handler 通常会很快处理同一事件，
    但如果平台重复投递或旧事件延迟抵达，过期标记不应一直影响未来消息。
    """

    def __init__(self, ttl_seconds: int) -> None:
        """初始化短期标记表，初始加载与更新共用同一边界。"""

        self.update_ttl(ttl_seconds)
        # _message_ids 保存已经被高优先级 handler 识别为指令的消息。
        # key 是 message_id，value 是 mark 时的时间戳，用来判断是否过期。
        self._message_ids: dict[str, float] = {}

    def update_ttl(self, ttl_seconds: int) -> None:
        """根据当前配置更新标记保留时间。"""

        # 正常调用已在统一入口校验。直接构造或刷新也不能让标记无限期驻留。
        self._ttl_seconds = min(MAX_COMMAND_MARKER_SECONDS, max(1, ttl_seconds))

    def mark(self, message_id: str, now: float | None = None) -> None:
        """记录某条消息已被识别为指令。

        参数:
            message_id: 两个 handler 之间共享的消息标识。
            now: 可注入当前时间，便于测试和让调用方复用同一时间戳。
        """

        # normalized_id 是清理后的消息 ID。空字符串没有跨阶段匹配意义，
        # 所以后面的负向判断会直接放弃标记。
        normalized_id = str(message_id or "").strip()
        if not normalized_id:
            # message_id 缺失时不写入 store。写入空 key 会导致所有缺 ID 消息互相污染。
            return
        # 写入前顺手清理，保证 store 的体积和活跃事件数量大致相关。
        self.prune(now)
        # marked_at 是这条指令被识别的时间。调用方传 now 时使用同一个时间基准；
        # 没传时现场取 time.time()。
        self._message_ids[normalized_id] = now if now is not None else time.time()

    def contains(self, message_id: str, now: float | None = None) -> bool:
        """返回某条消息当前是否被标记为指令。

        查询前会 prune 一次，因此过期标记不会继续影响低优先级群聊入口。
        """

        # 查询时必须使用和 mark 相同的规范化方式，否则 " 123 " 和 "123" 会查不到。
        normalized_id = str(message_id or "").strip()
        if not normalized_id:
            # 空 ID 不可能安全匹配某条具体消息，因此返回 False，表示“不按指令跳过”。
            return False
        self.prune(now)
        return normalized_id in self._message_ids

    def prune(self, now: float | None = None) -> None:
        """移除过期的指令标记。

        这里先收集 expired_ids 再删除，是为了避免遍历 dict 时同时修改 dict。
        """

        # current_time 是本次过期计算使用的统一当前时间。
        # now 可注入，方便调用方在一次事件处理中保持时间一致，也方便测试。
        current_time = now if now is not None else time.time()
        expired_ids = [
            message_id
            for message_id, marked_at in self._message_ids.items()
            # 这就是 TTL 负向判断：如果“现在 - 标记时间”已经大于保留秒数，
            # 说明低优先级入口已经不应该再受这条旧标记影响。
            if current_time - marked_at > self._ttl_seconds
        ]
        for message_id in expired_ids:
            # 删除过期 ID 后，contains 就不会再命中这些旧指令。
            del self._message_ids[message_id]


class CommandDetector:
    """检测群聊指令形态的消息，但不阻断事件继续传播。

    检测顺序:
        1. 组件级前缀检测：只看第一段 Plain，适合 `/命令`、`!命令`。
        2. 全文本完全匹配：把所有 Plain 拼起来并去掉空白，适合 `help`、`reset`。
        3. 全文本命令前缀匹配：适合 `new xxx`，要求命令后为空白或结束。

    返回 True 只表示“Chat Plus 应该跳过”，不表示消息一定会被其他插件消费。
    """

    def __init__(self, config: CommandFilterConfig) -> None:
        """保存当前指令检测配置。

        参数:
            config: 从 PluginConfig.group_chat.command_filter 传入的标准化配置。
        """

        self._config = config

    def update_config(self, config: CommandFilterConfig) -> None:
        """替换检测器配置。"""

        self._config = config

    def is_command_message(self, event: Any) -> bool:
        """当事件应该被 Chat Plus 跳过时返回 True。

        参数:
            event: AstrBot 消息事件；会从 get_messages 或 message_obj.message 读取消息链。

        返回:
            True 表示命中配置中的指令形态，调用方应标记并在正式入口跳过。
            False 表示没有命中，消息可继续作为普通聊天内容处理。
        """

        config = self._config
        if not config.enabled:
            # 指令过滤关闭时必须返回 False，意思是“不要因为指令过滤跳过 Chat Plus”。
            return False

        messages = _get_message_chain(event)
        if not messages:
            # 没有消息链就没有可判断的 Plain 组件。这里保守返回 False，
            # 让后续入口按普通消息/空消息逻辑继续判断。
            return False

        # 组件级前缀检测保留“第一段 Plain”的概念，不把图片、@ 等组件强行拼成文本。
        if _has_command_prefix(messages, config.prefixes):
            return True

        # 后两类检测需要完整纯文本，所以只拼 Plain 组件；非文本组件不参与命令判断。
        plain_text = _join_plain_text(messages)
        if config.full_match_enabled and _matches_full_command(plain_text, config.full_commands):
            # 完整命令匹配命中，说明整条纯文本就是配置的命令之一。
            return True

        if config.prefix_match_enabled and _matches_command_prefix(plain_text, config.prefix_match_commands):
            # 命令词前缀匹配命中，例如 "new topic" 命中 "new"。
            return True

        return False


def _get_message_chain(event: Any) -> list[Any]:
    """从共享读取器取得平台交给插件的组件链，或包装其纯文本备用结果。

    读取器优先公开 get_messages，再按约定尝试包装字段、文本方法和文本字段。
    这不是未经 AstrBot 预处理的原始 OneBot 链。返回纯文本时包装成 text 段；其他
    非列表形态按无法判定命令处理，不为了命令预扫描展开引用、媒体或额外请求平台。
    """

    try:
        # 与正文入口共用公开 getter -> 包装字段 -> 纯文本降级，不另建较短的失败路径。
        messages = extract_event_message_content(event)
    except Exception as exc:
        # 读取器本身异常时仍按无法判定命令退出，不影响其他处理器。
        log_always(
            None,
            "warning",
            "[ChatPlus] 指令预扫描读取消息对象异常，按非指令跳过: %s",
            exc,
        )
        return []
    if isinstance(messages, list):
        return messages
    if isinstance(messages, str) and messages:
        return [{"type": "text", "data": {"text": messages}}]
    # 全部来源不可用，或返回了命令检测不支持的容器时，上层按“无法判定为指令”处理。
    return []


def _has_command_prefix(messages: list[Any], prefixes: tuple[str, ...]) -> bool:
    """判断第一段纯文本是否以命令前缀开头。

    按槽位顺序跳过非文本和读取失败的组件，检查第一段可读 text/plain。
    因此先 @ 再跟命令仍可命中；第一段可读文本为空或不匹配时，不把后面的文本当开头。
    这里只读取文本，不将图片、引用等占位转换成命令内容。
    """

    if not prefixes:
        # 没有配置前缀时，这一类检测自然不能命中。
        return False

    first_text = ""
    for component in messages:
        text = _read_plain_text(component)
        if text is not None:
            # first_text 表示消息链里第一段纯文本。遇到第一段 Plain 就停止，
            # 因为前缀命令只关心“开头文字”，后面的 Plain 不应该触发前缀命令。
            first_text = text.strip()
            break

    if not first_text:
        # 没有任何 Plain 文本，或第一段 Plain 只有空白，就不能按前缀命令判断。
        return False
    return any(first_text.startswith(prefix) for prefix in prefixes if prefix)


def _join_plain_text(messages: list[Any]) -> str:
    """把消息链中的 Plain 文本按原顺序拼接。

    只拼 Plain 是为了避免把图片、引用、文件等组件格式化为奇怪的命令文本。
    """

    plain_texts = [_read_plain_text(component) or "" for component in messages]
    # 拼接后保留原文本内部空白，具体匹配函数会按自己的规则处理空白。
    return "".join(plain_texts)


def _read_plain_text(component: Any) -> str | None:
    """公开组件类型和通用 text/plain 字典均可读，坏槽位不遮住后续文字。"""

    try:
        seg_type, data = normalize_segment(component)
        if seg_type in {"plain", "text"}:
            return str(data.get("text") or "")
    except Exception:
        pass
    return None


def _matches_full_command(text: str, commands: tuple[str, ...]) -> bool:
    """判断纯文本是否完全等于某个命令。

    会去掉所有空白再比较，所以 `h e l p` 这类空白差异不会影响全匹配规则。
    """

    if not commands:
        # 没有配置完整命令列表时不可能命中。
        return False

    # cleaned_text 是去掉所有空白后的用户输入，用于容忍命令中间意外多打空格。
    cleaned_text = "".join(text.split())
    return any(cleaned_text == "".join(command.split()) for command in commands if command)


def _matches_command_prefix(text: str, commands: tuple[str, ...]) -> bool:
    """判断纯文本是否以某个完整命令词开头。

    命中条件要求命令后面要么结束，要么紧跟空白。这样配置 `new` 时，
    `new topic` 会命中，但 `newbie` 不会被误判为命令。
    """

    if not commands:
        # 没有配置命令词列表时不可能命中。
        return False

    # stripped_text 只去掉左侧空白，保留命令后面的内容，用来判断命令词后是否有参数。
    stripped_text = text.lstrip()
    for command in commands:
        # command_text 是配置里的单个命令词，strip 后为空则跳过，避免空命令匹配所有文本。
        command_text = str(command or "").strip()
        if not command_text or not stripped_text.startswith(command_text):
            continue
        # remaining 是用户文本中命令词之后的剩余部分。
        # 它用于区分 "new topic" 和 "newbie"：前者 remaining 以空白开头，后者不是。
        remaining = stripped_text[len(command_text):]
        if not remaining or remaining[0].isspace():
            return True
    return False
