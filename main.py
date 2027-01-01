"""Chat Plus 重构版的 AstrBot 插件入口。

这个文件是 AstrBot 能看到的插件根节点，职责故意保持很薄：
1. 在插件初始化时把 AstrBot 原始配置转换成项目内部的 PluginConfig。
2. 只构造群聊接收器。私聊目前只保留独立配置和存储接口。
3. 把 AstrBot 的群聊事件回调转交给群聊接收器，不在这里堆业务逻辑。

这样分层的意图是让 AstrBot 生命周期代码和 Chat Plus 自己的消息处理管线分开。
入站、接管、串行决策和发送后确认分别交由接收器、回复管线与平台适配层处理。
"""

import sys

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from .common.utils.config_reader import load_plugin_config
from .common.utils.logging import configure_logging, log_always, log_summary
from .group_chat.entry import GroupChatReceiver


class ChatPlusPlugin(Star):
    """Chat Plus 重构版的根插件壳。

    AstrBot 会实例化这个类，并根据装饰器注册下方事件处理函数。
    本类只负责“接线”：配置读取、receiver 构造、事件转发。
    """

    def __init__(self, context: Context, config: AstrBotConfig):
        """初始化插件入口并接好群聊接收器。

        参数:
            context: AstrBot 插件上下文，未来注册资源或释放资源时会用到。
            config: AstrBot 原始配置对象，会立即标准化为 PluginConfig。
        """

        super().__init__(context)

        # 保存 AstrBot 提供的上下文与原始配置，便于未来需要重新加载配置、
        # 注册资源或在 terminate 阶段释放资源时使用。
        self.context = context
        self.raw_config = config

        # 先注册运行期 logger 并默认关闭详细日志；配置加载期间的告警也能落进日志。
        configure_logging(detail_enabled=False, logger=logger)

        # 先把外部配置标准化为不可变 dataclass。后续业务层只读 PluginConfig，
        # 可以避免到处处理 AstrBotConfig、dict、缺省值和类型转换。
        self.plugin_config = load_plugin_config(config)

        # 配置加载完成后，用真实 debug_log 开关同步详细日志；公共解析层的
        # 良性回退/逐槽降级观测只在这个开关打开时才输出。
        configure_logging(
            detail_enabled=self.plugin_config.runtime.debug_log,
            logger=logger,
        )

        # 群聊逻辑集中放在 GroupChatReceiver。入口类不直接判断空消息、指令、
        # 黑名单等细节，只把 AstrBot event 原样交过去。
        self.group_receiver = GroupChatReceiver(
            config=self.plugin_config,
            logger=logger,
            context=context,
        )
        log_summary(logger, "[ChatPlus] 配置已加载，运行=%s，群聊=%s，详细日志=%s",
                    self.plugin_config.runtime.enabled, self.plugin_config.group_chat.enabled,
                    self.plugin_config.runtime.debug_log)

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=sys.maxsize)
    async def command_filter_handler(self, event: AstrMessageEvent):
        """首个群聊入口。未接管时只标记指令，接管后在原回调等待选择。"""
        try:
            await self.group_receiver.receive_first(event)
        except Exception:
            # 已接管事件在接收器 finally 中完成传播决策，入口只负责记录异常。
            log_always(
                logger,
                "exception",
                "[ChatPlus] 群聊首个回调异常，已结束本插件本次接管处理",
            )

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=sys.maxsize - 2)
    async def collect_group_history(self, event: AstrMessageEvent):
        """先记录允许收集的入站消息。后续指令消费或其他插件先发送不影响这条历史。"""

        try:
            await self.group_receiver.collect_history(event)
        except Exception:
            log_always(logger, "exception", "[ChatPlus] 群聊历史收集异常，继续平台处理")

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=-sys.maxsize)
    async def on_group_message(self, event: AstrMessageEvent):
        """只交付一次。宿主装饰与发送结束后才离开 yield 所在的作用域。"""

        try:
            async with self.group_receiver.platform_dispatch(event) as result:
                if result is not None:
                    yield result
        except Exception:
            # 回复管线内部已有解析失败兜底；这里仍保留入口级最后一道防线，
            # 未预期异常记录脱敏位置后中止本次事件，不向 AstrBot 扩散。
            log_always(
                logger,
                "exception",
                "[ChatPlus] 群聊消息处理异常，已中止本次事件",
            )

    @filter.after_message_sent(priority=sys.maxsize)
    async def capture_public_reply(self, event: AstrMessageEvent):
        """模型结果在标准发送管线中被接受后，核实并登记实际可见的文字。"""

        try:
            await self.group_receiver.after_delivery(event)
        except Exception as exc:
            log_always(logger, "error", "[ChatPlus] 交付后记录异常，禁止重发，原因=%s", type(exc).__name__)

    async def terminate(self):
        """热重载或卸载时先停收，等已交给线程池的历史事务提交或回滚。"""

        await self.group_receiver.close()
        log_summary(logger, "[ChatPlus] 群聊接收器已停止，待写事务已结束")
