"""群聊 AstrBot 事件入口。

本模块位于 AstrBot 回调和 Chat Plus 内部处理管线之间，负责把外部事件整理成
“可以进入管线”的状态。它不是回复生成器，也不是消息解析器；它的核心职责是
准入和保护：
1. 运行总开关、群聊开关、指定群白名单检查。
2. 高优先级标记指令，接管群独立留档并等待串行选择，低优先级只交付活跃中心。
3. 空消息、其他插件已发送消息等情况提前退出，避免重复触发默认 LLM。
4. 将通过基础检查的消息交给 group_chat.pipeline_entry。

这些检查放在同一个 receiver 里，是为了保证所有进入后续管线的消息都已经满足
同一套最低前置条件。后续新增解析、上下文、回复生成时，应接在 pipeline 后面，
而不是绕过这里直接监听 AstrBot 群聊事件。
"""

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from itertools import count
from typing import Any

from ..common.models.cache_message import CACHE_SCOPE_GROUP
from ..common.models.config import PluginConfig
from ..common.models.message import MessagePipelineResult, ParsedMessageResult
from ..common.parsers.event_message_reader import extract_event_message_content
from ..common.parsers.member_join_parser import (
    TrustedMemberJoinEvent,
    extract_trusted_member_join_event,
)
from ..common.parsers.onebot_message_reconciler import recover_onebot_message_chain
from ..common.platform.event_control import keep_default_suppressed, stop_downstream
from ..common.platform.message_sender import observe, submit
from ..common.storage.ai_history import AIHistory
from ..common.storage.cache_message_repository import CacheMessageRepository
from ..common.storage.history_revision import HistoryPolicyChanged
from ..common.storage.history_write_attempt import HistoryWriteAttempt
from ..common.utils.command_filter import CommandDetector, CommandMessageStore
from ..common.utils.history_session import history_lock
from ..common.utils.history_writes import HistoryWrites
from ..common.utils.ids import get_event_message_id
from ..common.utils.log_alerts import log_degradation
from ..common.utils.log_context import event_log
from ..common.utils.logging import configure_logging, log_detail, log_safely, log_summary
from .cache_capture import GroupChatMessageCache, observe_receipt
from .event_gate import acquire, prepare_candidate, release_center, valid_center
from .event_handoff import EventHandoff, EventState, trace_event
from .history_handoff import CollectedMessage, HistoryIdentity, read_history_identity
from .pipeline_entry import launch_reply_pipeline
from .reception import record_group_reception
from .session_loop import SessionLoop


class GroupChatReceiver:
    """接收群聊事件，并保护后续群聊运行时入口。

    接收器持有历史收集器和事件级解析复用状态，并维护：
    1. 当前标准化配置，用于判断插件是否启用、哪些群启用、指令过滤参数等。
    2. 指令消息的短期标记表，用来连接高优先级预扫描和低优先级正式处理。

    调用关系:
        main.ChatPlusPlugin.command_filter_handler -> receive_first -> handle_command_filter
        main.ChatPlusPlugin.collect_group_history -> collect_history
        main.ChatPlusPlugin.on_group_message       -> platform_dispatch -> platform_reply
        main.ChatPlusPlugin.capture_public_reply   -> after_delivery
        handle_message                             -> launch_reply_pipeline
    """

    def __init__(
        self, config: PluginConfig, logger: Any, repository: CacheMessageRepository | None = None,
        *, context: Any = None, archive: AIHistory | None = None,
    ) -> None:
        """保存配置并构建依赖对象。

        参数:
            config: load_plugin_config 返回的标准化配置。
            logger: AstrBot logger；只在 debug_log 或拦截原因需要输出时使用。

        初始化意图:
            CommandDetector 负责“这条消息像不像指令”。
            CommandMessageStore 负责“已经判定为指令的消息 ID 短时间内可被正式入口看到”。
            二者分开，是因为检测逻辑不应该持有跨事件状态，而短期标记必须持有状态。
        """

        self._config = config
        self._logger = logger
        # 详细日志开关随 receiver 生命周期同步；公共解析层的良性回退观测共用同一开关。
        configure_logging(
            detail_enabled=config.runtime.debug_log,
            logger=logger,
        )
        self._command_store = CommandMessageStore(
            config.group_chat.command_filter.marker_ttl_seconds,
        )
        self._command_detector = CommandDetector(config.group_chat.command_filter)
        self._handoff = EventHandoff()
        # 本接收器内按采集次序分配，跨群共享计数器，间隔绝不能解释为某群缺行。
        self._arrivals = count(1)
        self._parse_revision = 1
        self._repository = repository if repository is not None else CacheMessageRepository()
        self._context = context
        self._archive = archive if archive is not None else AIHistory()
        self._sessions = SessionLoop(context, config.group_chat, self._repository, self._archive, logger)
        self._retiring = []
        self._writes = HistoryWrites()
        self._message_cache = _build_message_cache(config, logger, self._repository, self._writes)

    async def close(self) -> None:
        """停用本实例。排队或解析中的旧事件不得在新实例启动后继续写历史。"""

        self._message_cache = None
        await self._sessions.close()
        for previous in self._retiring:
            await previous.close()
        await self._writes.close()

    def update_config(self, config: PluginConfig) -> None:
        """根据标准化配置刷新接收器依赖。

        这个方法预留给 AstrBot 热更新配置或未来管理面板动态修改配置时调用。
        更新配置时必须同步刷新 detector 和 store 的参数，否则 receiver 的判断会
        和最新配置不一致。
        """

        if self._writes.closed:
            return
        successor = self._sessions.renewed(config.group_chat)
        self._retiring = [item for item in self._retiring if item.busy]
        if self._sessions.busy:
            self._retiring.append(self._sessions)
        self._sessions = successor
        self._config = config
        # 热更新时同步详细日志开关与运行期 logger，保证观测行为和最新配置一致。
        configure_logging(
            detail_enabled=config.runtime.debug_log,
            logger=self._logger,
        )
        # TTL 属于存储层参数：配置变化后，后续 prune/contains 会按新的保留时间工作。
        self._command_store.update_ttl(config.group_chat.command_filter.marker_ttl_seconds)

        # 指令前缀、全匹配命令、前缀匹配命令属于检测层参数，替换后立即生效。
        self._command_detector.update_config(config.group_chat.command_filter)

        # 收集器不再持有半组。切换保留上限、清理批量或解析策略时均可立即重建。
        self._parse_revision += 1
        self._writes.refresh()
        self._message_cache = _build_message_cache(config, self._logger, self._repository, self._writes)
        log_summary(self._logger, "[ChatPlus] 配置已更新，详细日志=%s", config.runtime.debug_log)

    @trace_event
    async def receive_first(self, event: Any) -> None:
        """早于普通处理器等待选择。未启用接管时原采集和回复准入路径保持独立。"""

        await self.handle_command_filter(event)
        state = self._handoff.state_for(event)
        cfg = self._config.group_chat
        if (not state or not self._should_watch_event(event) or not self._context
                or not acquire(event, state, cfg, self._logger)):
            return
        sessions = self._sessions
        try:
            await self.collect_history(event)
            if not prepare_candidate(self._context, event, state, cfg, self._logger):
                return
            if self._sessions is sessions:
                await self.handle_message(event)
        finally:
            if not release_center(event, state, sessions, self._logger):
                stop_downstream(event, self._logger)

    @asynccontextmanager
    async def platform_dispatch(self, event: Any):
        """保持原事件的交付顺序。宿主发送仍在进行时，下一条不能因整轮超时而越过。"""

        state = self._handoff.existing(event)
        delivery = state.pending if state else None
        if delivery is None:
            yield await self.platform_reply(event)
            return
        if delivery.closed or delivery.outlet_done is not None:
            # 其他插件等待期间本轮可能已过期。禁止迟到交付，也不能让默认模型重新作答。
            with event_log(state.trace):
                keep_default_suppressed(event, self._logger)
            yield None
            return
        delivery.outlet_done = asyncio.Event()
        try:
            yield await self.platform_reply(event)
        finally:
            # 异常、装饰器终止或发送后钩子缺失时，退出只表示下游已结束，不能推断成功。
            delivery.outlet_done.set()
            with event_log(state.trace):
                if not delivery.completed.done():
                    delivery.completed.set_result(False)
                    log_detail(self._logger, "[ChatPlus] 平台出口已结束，未取得有效发送回执")
                # 响应钩子或装饰器也可能改开关。撤销本插件动作时仍须保留接管语义。
                keep_default_suppressed(event, self._logger)

    @trace_event
    async def platform_reply(self, event: Any):
        """放行后原事件仍有效且没有其他处理器响应，才交还标准模型回复。"""

        state = self._handoff.state_for(event)
        if not state or not state.claimed:
            await self.handle_message(event)
            # 非接管路径只有历史和解析，不改变其他处理器的回复权。
            return None
        if not keep_default_suppressed(event, self._logger):
            return None
        delivery = state.pending
        if not delivery:
            return None
        try:
            return await submit(
                self._context, event, delivery, self._archive, self._config.group_chat,
                lambda: valid_center(event, delivery, self._sessions, self._logger), self._logger,
            )
        finally:
            if delivery.result is None and not delivery.completed.done():
                delivery.completed.set_result(False)

    async def after_delivery(self, event: Any) -> None:
        """只消费本插件挂在同一事件上的待交付动作，不处理其他插件的发言。"""

        state = self._handoff.existing(event)
        if state is None or state.pending is None:
            return
        with event_log(state.trace):
            delivery = state.pending
            if valid_center(event, delivery, self._sessions, self._logger, sent=True):
                await observe(self._context, event, delivery, self._archive, self._config.group_chat, self._logger)

    @trace_event
    async def handle_command_filter(self, event: Any) -> None:
        """高优先级指令标记器；不会阻断其他插件。

        处理意图:
            AstrBot 的命令消息也会作为普通群聊消息继续向后广播。如果 Chat Plus
            在低优先级群聊入口直接解析这些命令，可能会把 `/help`、`#xxx` 当成聊天内容。
            因此本函数先识别指令并标记 message_id，正式入口再通过 contains 跳过。

        注意:
            本函数只标记，不 return 任何“阻断”结果，也不会调用 event.stop。
            这是为了让 AstrBot 自身命令系统和其他插件照常处理该指令。
        """

        if not self._should_watch_event(event):
            # 这是最外层的“负向准入判断”：如果插件总开关、群聊开关、私聊排除、
            # 群白名单任意一项不通过，这条事件就完全不属于 Chat Plus 管辖范围。
            # 这里不写 extra，是因为它不是“处理失败”，而是“配置上就不应该处理”。
            return

        now = time.time()
        # now 是本轮预扫描统一使用的时间戳。mark 和 prune 共用同一个 now，
        # 可以避免同一条消息处理过程中出现非常小的时间差，测试时也更好复现。
        # 先清理过期 ID，避免长时间运行后短期标记表膨胀。
        self._command_store.prune(now)
        if not self._command_detector.is_command_message(event):
            # 负向判断：检测器明确认为这不是指令时，不能写入 command_store。
            # 否则普通聊天会在低优先级入口被误跳过。
            return

        # message_id 是两个处理阶段之间的关联键。若平台没有提供 message_id，
        # get_event_message_id 会构造一个相对稳定的组合键兜底。
        message_id = get_event_message_id(event)
        self._command_store.mark(message_id, now)
        # 高优先级收集可能等待平台查询，不能让同一事件的指令结论因 TTL 到期而丢失。
        state = self._handoff.state_for(event)
        if state is not None:
            state.command = True

        # extra 标记主要给调试、其他内部阶段或未来观测面板使用。
        # 回复入口优先复用本事件判定，并兼容原有的消息 ID 短期标记。
        _set_extra(event, "_chat_plus_command_message", True)
        log_detail(self._logger, "[ChatPlus] 已标记群聊指令")

    @trace_event
    async def collect_history(self, event: Any) -> None:
        """高优先级收集。只参与历史记录，不能阻断事件或改变默认回复权。"""

        if not self._should_watch_event(event):
            return
        state = self._handoff.state_for(event)
        if state is None or state.collected:
            return
        fact = None
        if self._config.group_chat.message_parsing.enable_member_join_parsing:
            fact = extract_trusted_member_join_event(event)
        if fact is None and _is_empty_event(event):
            return
        await self._prepare_history(event, state, fact)

    async def _prepare_history(
        self, event: Any, state: EventState, fact: TrustedMemberJoinEvent | None,
    ) -> CollectedMessage | None:
        """同一事件已完成时直接交接，仍在收集时等待原会话锁。"""

        identity = read_history_identity(event, fact, self._logger)
        if identity is None or self._message_cache is None:
            return None
        if state.collected:
            # 管线入口在最后一次观测之后统一复核身份，不能只比群号。
            log_detail(self._logger, "[ChatPlus] 本事件已收集，复核来源后复用结果")
            return state.collection
        received_at = time.time()
        async with history_lock(CACHE_SCOPE_GROUP, identity.source.umo):
            if state.source is not None and state.source != identity.source:
                return None
            if not state.collected:
                state.source = identity.source
                try:
                    await self._collect_once(event, identity, received_at, fact, state)
                finally:
                    # 工作线程可能已提交，任何取消都不允许下一回调重放收集。
                    state.collected = True
            return state.collection

    async def _collect_once(
        self, event: Any, identity: HistoryIdentity, received_at: float,
        fact: TrustedMemberJoinEvent | None, state: EventState,
    ) -> None:
        """先保存本次解析结果。取消或观测故障不能迫使回复入口再解析或回读正文。"""

        cache = self._message_cache
        if cache is None or not self._may_archive(event, identity, fact, cache):
            return
        # 等待解析时可能刷新配置。这里与 cache 同时取值，不能用写入时的配置代次替代。
        arrival = next(self._arrivals)
        revision = self._parse_revision
        result = await cache.parse(event, identity.bot_id, fact)
        if result is None:
            state.collection = CollectedMessage(identity, ParsedMessageResult("", False))
            return
        # 解析可能等待平台查询。若期间换了账号或会话，绝不能在原身份下登记解析依据。
        # 即使低优先级回调前身份又变回来，也只允许重新解析，禁止重放这次写入。
        if read_history_identity(event, fact, self._logger) != identity:
            log_safely(self._logger, "warning", "[ChatPlus] 解析结束时消息来源已改变，放弃本次采集结果")
            return
        message = CollectedMessage(identity, ParsedMessageResult(result.text, True))
        state.collection = message
        if result.has_content:
            reception = record_group_reception(
                message, received_at=received_at, arrival_sequence=arrival,
                parse_revision=revision, logger=self._logger,
            )
            message = replace(message, reception=reception)
            # 先保存未知结论。工作线程提交后如果协程被取消，仍可核对本次正文，不重放。
            state.collection = replace(message, missing_status="unknown")
            log_detail(self._logger, "[ChatPlus] 解析得到有效内容，开始逐条写入")
            state.collection = await self._save_current(event, message, received_at, fact)
            log_detail(self._logger, "[ChatPlus] 本条群聊历史收集结果=%s", state.collection.status)
        else:
            log_detail(self._logger, "[ChatPlus] 无正文或可信通知，跳过历史写入")

    async def _save_current(
        self, event: Any, message: CollectedMessage, received_at: float,
        fact: TrustedMemberJoinEvent | None,
    ) -> CollectedMessage:
        """仅明确未提交的策略撤销可重试一次，重新核验新配置与来源。"""

        for attempt in range(2):
            current = self._message_cache
            if current is None or not self._may_archive(event, message.identity, fact, current):
                log_detail(self._logger, "[ChatPlus] 当前策略或消息来源不再满足收集条件，停止写入")
                return replace(message, missing_status="failed") if attempt else message
            identity = message.identity
            write = HistoryWriteAttempt(
                CACHE_SCOPE_GROUP, identity.source.umo, identity.source.group_id,
                identity.bot_id, identity.sender_id, identity.platform_message_id,
            )
            try:
                receipt = await current.save(identity, received_at, message.parsed.text, attempt=write)
            except HistoryPolicyChanged:
                if write.rejected:
                    return replace(message, missing_status="failed")
                if write.committed:
                    log_degradation(self._logger, "会话历史写入确认", identity.source.umo,
                                    "提交后收到策略变化通知，结果未知，不重写")
                    return replace(message, missing_status="unknown")
                log_detail(self._logger, "[ChatPlus] 历史写入策略已撤销，未提交，尝试次数=%d", attempt + 1)
                continue
            if receipt is None:
                if write.rejected:
                    return replace(message, missing_status="failed")
                return replace(message, missing_status="unknown")
            # 公共收集核验后还经过群聊适配。首次绑定前不能用其他调用的结果补地址。
            if not write.matches(receipt):
                log_degradation(self._logger, "会话历史写入确认", identity.source.umo,
                                "群聊交接回执不匹配，结果未知，不重写")
                return replace(message, missing_status="unknown")
            confirmed = message.with_receipt(receipt)
            observe_receipt(event, receipt, self._logger)
            return confirmed
        log_safely(self._logger, "warning", "[ChatPlus] 历史策略连续变化，本条未保存")
        return replace(message, missing_status="failed")

    def _may_archive(
        self, event: Any, identity: HistoryIdentity,
        fact: TrustedMemberJoinEvent | None, cache: GroupChatMessageCache,
    ) -> bool:
        """排队与解析都可能跨越配置或来源变化。"""

        return (self._should_watch_event(event)
                and read_history_identity(event, fact, self._logger) == identity
                and cache.accepts(identity.sender_id))

    @trace_event
    async def handle_message(self, event: Any) -> MessagePipelineResult | None:
        """低优先级群聊接收器；通过基础保护后进入回复管线。

        先确认监听范围、可信入群事实和空消息状态。优先复用高优先级收集结果，
        独立调用时在回复守卫之前补做本次收集，确保指令或已回应消息也可留档。
        然后检查指令标记和其他处理器的发送状态，通过后进入 launch_reply_pipeline。

        入口提前退出返回 None。实际进入回复管线时原样返回 ``MessagePipelineResult``，
        供插件内部使用。外层 AstrBot 回调不向平台传递该对象。
        """

        if not self._should_watch_event(event):
            # 这里和高优先级指令预扫描使用同一套准入范围。
            # 只有同一套范围，预扫描标记和正式处理才不会出现“一个处理、一个不处理”的错位。
            return

        trusted_member_join_event: TrustedMemberJoinEvent | None = None
        if self._config.group_chat.message_parsing.enable_member_join_parsing:
            # aiocqhttp 会把 group_increase 包装成空消息。这里必须早于 _is_empty_event，
            # 同步 extractor 只校验 raw。指令和已处理消息可能已由独立的收集阶段完成解析。
            trusted_member_join_event = extract_trusted_member_join_event(event)
            if trusted_member_join_event is not None:
                # extra 只用于观测，真正的可信事实对象会作为参数向下传递，不能在后续
                # 从一个可被其他代码覆盖的 bool 标记重新构造平台事实。
                _set_extra(event, "_chat_plus_member_join_detected", True)

        # 空状态只读取一次。某些适配器 getter 可能是动态代理；重复读取不仅浪费工作，
        # 还可能在状态不稳定的代理上得到两次不同结果。
        is_empty_event = _is_empty_event(event)
        if is_empty_event and trusted_member_join_event is None:
            # 空群聊事件没有可解析内容，但 AstrBot 可能仍会走默认 LLM。
            # 这里明确阻止默认 LLM，并用 extra 留下原因，方便排查。
            _prevent_default_llm(event)
            _set_extra(event, "_chat_plus_empty_message", True)
            log_detail(self._logger, "[ChatPlus] 已忽略空群聊事件")
            return

        if trusted_member_join_event is not None and is_empty_event:
            # 可信加入通知只绕过“空消息”这一条守卫，后面的指令、send_oper、黑名单和
            # 回复管线顺序完全保留。该标记便于区分“原本非空”与“因事件解析而放行”。
            _set_extra(event, "_chat_plus_member_join_bypassed_empty_guard", True)
            log_detail(self._logger, "[ChatPlus] 成员加入通知已绕过空消息丢弃")

        message_id = get_event_message_id(event)
        # 优先使用同一事件保存的指令结论，稳定消息 ID 兼容已有短期标记。
        # 兼容未执行高优先级收集的独立调用。正常双回调只复用解析和写入结果。
        state = self._handoff.state_for(event) or EventState()
        try:
            collection = await self._prepare_history(event, state, trusted_member_join_event)
        except Exception as exc:
            collection = state.collection if state.collected else None
            log_safely(self._logger, "exception", "[ChatPlus] 历史收集异常，继续回复判断: %s", exc)
        if not self._should_watch_event(event):
            # 独立入口收集期间也可能关闭监听或移出白名单。
            return None
        if state.command or self._command_store.contains(message_id):
            # 这个判断承接 handle_command_filter 的预扫描结果。
            # 命中后只跳过回复，不影响已收集的历史和其他命令处理器。
            _set_extra(event, "_chat_plus_skipped_by_command_filter", True)
            log_detail(self._logger, "[ChatPlus] 已跳过群聊指令")
            return

        if _has_send_operation_or_unknown(event):
            # AstrBot 中其他插件/处理器如果已经发送消息，通常表示本事件已被消费。
            # Chat Plus 在这里退让，避免同一条用户消息产生多条机器人回复。
            # 动态代理连该属性都无法读取时同样失败关闭，宁可跳过一次，也不能误发第二条。
            _set_extra(event, "_chat_plus_skipped_by_send_oper", True)
            log_detail(
                self._logger,
                "[ChatPlus] 其他处理器已发送或发送状态不可确认，跳过本次群聊事件",
            )
            return

        _set_extra(event, "_chat_plus_group_received", True)
        log_detail(self._logger, "[ChatPlus] 已接收群聊事件")

        async def enqueue(reply_input):
            """业务侧只接收只读交接值，平台事件留在本次入口及有时限的队列。"""

            from .trigger_detector import candidate_for
            candidate = candidate_for(event, collection, reply_input)
            if candidate is None:
                log_detail(self._logger, "[ChatPlus] 缺少原生投递、顶层文字或接收依据，仅保留入站历史")
                return
            state.pending = await self._sessions.offer(event, candidate)

        # ---- 回复处理线 ----
        return await launch_reply_pipeline(
            event,
            config=self._config.group_chat,
            trusted_member_join_event=trusted_member_join_event,
            collection=collection,
            **({"responder": enqueue} if state.claimed else {}),
            logger=self._logger,
        )

    def _should_watch_event(self, event: Any) -> bool:
        """判断当前事件是否属于 Chat Plus 应监听范围。

        检查总开关、群聊开关和启用群。直接调用接收器时也要排除私聊事件。
        """

        if self._writes.closed or not self._config.runtime.enabled or not self._config.group_chat.enabled:
            # runtime.enabled 是整个插件总开关；group_chat.enabled 是群聊模块开关。
            # 任意一个为 False 都要返回 False，因为后续处理链路依赖两个层级都启用。
            return False

        try:
            is_private_chat = getattr(event, "is_private_chat", None)
        except Exception:
            # 群聊入口无法可靠确认私聊状态时失败关闭，避免把私聊事件误放进群聊配置链。
            return False
        # is_private_chat 是一个可选方法，不同 AstrBot/适配器版本可能没有。
        # 先取出来再判断 callable，是为了避免直接调用不存在的方法。
        if callable(is_private_chat):
            try:
                private_result = bool(is_private_chat())
            except Exception:
                # 方法存在却执行失败时同样无法建立“这是群聊”的可信事实，因此拒绝进入。
                return False
            if private_result:
                # 私聊事件不得进入群聊的指令标记、解析、存储或回复流程。
                return False

        enabled_groups = self._config.group_chat.enabled_groups
        if not enabled_groups:
            # enabled_groups 为空 tuple/list 表示“不启用白名单限制”，也就是所有群都允许。
            # 这里返回 True 是有意设计，不是漏了 group_id 检查。
            return True

        # enabled_groups 非空时表示显式白名单。平台返回的群 ID 统一转字符串后比较，
        # 这样配置里写 "123" 和平台返回 123 都能对齐。
        group_id = _call(event, "get_group_id")
        return group_id in set(enabled_groups)


def _is_empty_event(event: Any) -> bool:
    """判断事件是否没有文本且没有消息链。

    先检查可读的 get_message_str 摘要，再由共享读取器按公开 getter/包装链/文本字段回退。
    纯图片消息可以没有文本但链非空，不能丢弃；纯 At/File 也可能由受限 raw 恢复确认非空。
    守卫只决定能否继续，不负责展开组件、查询平台或改写来源。容器真值不可读时按空/未知退出。
    """

    message_text = _call(event, "get_message_str")
    # message_text 是平台给出的纯文本摘要。纯图片/文件消息经常没有文本，
    # 所以后面还要继续检查 messages，不能只凭这个字段判断空消息。
    if message_text:
        # 已有可靠文本即可确认非空，不再读取可能是动态代理的消息链属性。
        return False
    try:
        # 与正文、命令预扫描共享相同来源次序；getter 故障仍可使用可读包装链。
        messages = extract_event_message_content(event)
    except Exception:
        return True
    # message_text 已经在上方确认为空；这里只需要判断消息链是否存在内容。
    # 某些适配器会返回动态代理容器，其 ``__bool__`` 本身也可能抛错。无法可靠确认
    # 链内存在组件时必须按空事件失败关闭，不能让异常越过入口守卫或误放行到解析链。
    if type(messages) is list and not messages:
        # 纯 At/File 可能在适配器查询失败后变成空链；只读恢复可确认的 OneBot 槽位，
        # 让这些真实消息有机会进入解析器自己的字段回退。未知动态容器仍失败关闭。
        messages = recover_onebot_message_chain(messages, event=event)
    return _message_chain_is_empty_or_unknown(messages)


def _message_chain_is_empty_or_unknown(messages: Any) -> bool:
    """安全判断消息链是否为空；布尔状态不可读时按空链失败关闭。"""

    try:
        # bool 同时兼容普通 list、tuple 和适配器自定义消息链容器。
        # 这里只读取一次，避免动态代理在重复求值时产生不一致状态。
        has_messages = bool(messages)
    except Exception:
        # 无法确认链内确实有内容，就不能把未知事件放进回复管线。
        return True
    return not has_messages


def _build_message_cache(
    config: PluginConfig,
    logger: Any,
    repository: CacheMessageRepository | None = None,
    writes: HistoryWrites | None = None,
) -> GroupChatMessageCache | None:
    """构造群聊历史收集器。构造失败时返回 None。

    即使依赖构造失败，插件仍可启动并处理消息。下次更新配置时重新初始化。
    """

    try:
        return GroupChatMessageCache(config.group_chat, logger=logger, repository=repository, writes=writes)
    except Exception as exc:
        log_safely(
            logger,
            "exception",
            "[ChatPlus] 历史收集器初始化失败，跳过本次历史收集: %s",
            exc,
        )
        return None


def _prevent_default_llm(event: Any) -> None:
    """阻止空事件继续触发 AstrBot 默认 LLM。

    AstrBot 不同版本的事件对象可能提供 should_call_llm 方法，也可能只暴露 call_llm
    属性。这里按“方法优先、属性兜底”的方式兼容，避免因为版本差异抛异常。
    两条路径都失败时仍由本插件退出空事件处理，但无法保证平台后续默认 LLM 已被禁止；
    不能为了达到近似效果改用会同时停止其他插件传播的 stop_event。
    """

    try:
        should_call_llm = getattr(event, "should_call_llm", None)
    except Exception as exc:
        log_detail(None, "[ChatPlus] 默认模型控制方法不可读，尝试兼容属性: %s", exc)
        should_call_llm = None
    if callable(should_call_llm):
        # AstrBot 4.30.4 和 4.30.5 的 ProcessStage 均检查 not event.call_llm，因此传 True
        # 只禁止框架默认 LLM 请求，不停止其他插件的事件传播。
        try:
            should_call_llm(True)
            return
        except Exception as exc:
            log_detail(None, "[ChatPlus] 默认模型控制调用失败，尝试兼容属性: %s", exc)
    # 方法不可用才退到内部状态字段；没有等价的指南级公开 API。
    # stop_event 会同时停止其他插件传播，不能作为等价替换。字段写入仍是尽力而为。
    try:
        setattr(event, "call_llm", True)
        log_detail(None, "[ChatPlus] 已使用 call_llm 兼容属性控制默认模型")
    except Exception as exc:
        # 空事件仍会由本入口 return；控制默认 LLM 的兼容属性写入失败不能反向中断守卫。
        log_safely(None, "error", "[ChatPlus] 无法禁止空事件默认模型，已退出本插件处理: %s", exc)


def _has_send_operation_or_unknown(event: Any) -> bool:
    """隔离内部发送标记；没有等价公开 getter，异常时按“已发送”失败关闭。

    is_stopped/get_result 表示传播或结果状态，不能判断是否已经实际发送；不可互相替换。
    """

    try:
        return bool(getattr(event, "_has_send_oper", False))
    except Exception as exc:
        # 无法确认时不能冒险产生重复回复；True 让调用方沿原有 send_oper 跳过分支退出。
        log_detail(None, "[ChatPlus] 发送标记不可读，跳过本次群聊回复: %s", exc)
        return True


def _set_extra(event: Any, key: str, value: Any) -> None:
    """安全写入事件 extra 标记。

    extra 是跨阶段观测和调试用的轻量信号。若某个平台事件对象不支持 set_extra，
    本函数会静默跳过，保证兼容性优先于调试信息。
    """

    try:
        set_extra = getattr(event, "set_extra", None)
    except Exception:
        # 某些平台代理会在属性读取阶段抛错；extra 只是观测信息，不能阻断准入流程。
        return
    if callable(set_extra):
        # key 是内部约定的阶段标记名，value 通常是 True 或具体状态值。
        # 写 extra 不影响主流程，只是给调试和后续阶段读取。
        try:
            set_extra(key, value)
        except Exception:
            # 平台不支持该 extra、代理拒绝赋值或调试存储异常时静默跳过。
            return


def _call(event: Any, method_name: str) -> str:
    """安全调用事件上的同步取值方法。

    本项目大量面对 AstrBot/平台适配器对象，方法是否存在、是否抛错并不完全可控。
    这里统一返回字符串或空字符串，让调用方不用在每个入口重复 try/except。
    """

    try:
        method = getattr(event, method_name, None)
    except Exception:
        # 动态代理可能在读取 getter 属性时就抛错；按字段缺失返回空字符串。
        return ""
    if not callable(method):
        # 方法不存在时返回空字符串，调用方会把空值当作“平台没有提供该字段”处理。
        return ""
    try:
        return str(method() or "")
    except Exception:
        # 事件取值失败不应该让入口层崩溃；返回空字符串让后续白名单/ID 逻辑自然不命中。
        return ""
