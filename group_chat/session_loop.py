"""每个机器人和完整会话一轮一发。回调等待期间既不持有历史锁，也不阻塞其他会话。"""

import asyncio
from collections import OrderedDict

from ..common.models.reply_round import Delivery
from ..common.platform.conversation_adapter import current_cid
from ..common.storage.reply_history import verify_candidates
from ..common.utils.history_writes import finish_write
from ..common.utils.logging import log_always, log_detail
from .analysis_service import analyze
from .decision_gate import allow_analysis, rank_window
from .focus_selector import event_matches
from .history_view import freeze
from .inbox import Inbox, Ticket
from .reply_service import decide
from .window_policy import queue_deadline


class SessionLoop:
    """同账号、同一完整会话严格串行。异群仅共享模型并发上限。"""

    def __init__(self, context, cfg, repository, archive, logger, *, rooms=None):
        self.context, self.cfg = context, cfg
        self.repository, self.archive, self.logger = repository, archive, logger
        self._rooms = rooms if rooms is not None else OrderedDict()
        self._active = asyncio.Semaphore(cfg.reply.max_parallel_sessions)
        self._tasks = set()
        self.closed = False

    @property
    def busy(self):
        return bool(self._tasks)

    def stop(self):
        self.closed = True
        for task in tuple(self._tasks):
            task.cancel()

    def renewed(self, cfg):
        """配置热更新沿用同一把会话锁，旧任务结算完成前新任务不能抢跑。"""

        self.stop()
        return SessionLoop(self.context, cfg, self.repository, self.archive, self.logger, rooms=self._rooms)

    async def close(self):
        self.stop()
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)

    def _room(self, source):
        """仅淘汰空闲会话。过载时本条已完成留档，不能无限占用事件和模型预算。"""

        if source in self._rooms:
            self._rooms.move_to_end(source)
            return self._rooms[source]
        if len(self._rooms) >= 128:
            free = next((k for k, v in self._rooms.items() if not v.occupants and not v.delivering), None)
            if free is None:
                return None
            del self._rooms[free]
        room = Inbox()
        self._rooms[source] = room
        return room

    async def offer(self, event, candidate):
        """始终等待原回调。排队溢出、取消和过期都不给旧事件另开后台发送。"""

        if self.closed:
            return None
        room = self._room(candidate.message.source)
        if not room or room.occupants >= self.cfg.queue.max_pending + 1:
            log_always(self.logger, "warning", "[ChatPlus] 会话队列已满，本条只留档")
            return None
        loop = asyncio.get_running_loop()
        ticket = Ticket(event, candidate, loop.time(), loop.create_future())
        room.occupants += 1
        # 每个任务继承自己的平台事件上下文，不能继承前一条消息的权限或人格快照。
        task = asyncio.create_task(self._serve(room, ticket))
        self._tasks.add(task)

        def release(finished):
            # 创建后尚未开始就被卸载取消，也要通知高优先级回调并归还名额。
            room.occupants -= 1
            self._tasks.discard(finished)
            ticket.finish()

        task.add_done_callback(release)
        log_detail(self.logger, "[ChatPlus] 已入串行队列，前方=%d", room.occupants - 1)
        try:
            return await ticket.result
        except asyncio.CancelledError:
            task.cancel()
            raise

    async def _serve(self, room, ticket):
        """公平锁只保护回复轮，不占用收集器的历史锁。超时绝不越过上一位。"""

        loop = asyncio.get_running_loop()
        try:
            limit = queue_deadline(ticket, self.cfg.queue)
            async with asyncio.timeout_at(limit):
                await room.lock.acquire()
            try:
                # 计时结束不代表宿主已停止发送。保持原排队期限，绝不取消外部插件的工作。
                if room.delivering:
                    log_detail(self.logger, "[ChatPlus] 上一条仍在平台出口，继续按原期限等待")
                    async with asyncio.timeout_at(limit):
                        await room.outlet.wait()
                room.outlet = None
                now = loop.time()
                if self.closed or ticket.result.done():
                    return
                if now >= limit:
                    raise TimeoutError
                ticket.deadline = now + self.cfg.reply.round_timeout_seconds
                log_detail(
                    self.logger,
                    "[ChatPlus] 已轮到本条，等待毫秒=%d，重新读取历史",
                    int(1000 * (now - ticket.entered)),
                )
                async with asyncio.timeout_at(ticket.deadline):
                    await self._run(room, ticket)
            finally:
                room.lock.release()
                log_detail(self.logger, "[ChatPlus] 当前轮结束，已释放会话锁")
        except TimeoutError:
            reason = "处理" if ticket.deadline else "排队"
            log_always(self.logger, "warning", "[ChatPlus] %s超时，本条不再尝试交付", reason)
        except Exception as exc:
            log_always(
                self.logger, "error", "[ChatPlus] 本轮异常，停止且不重试，原因=%s", type(exc).__name__
            )
        finally:
            ticket.finish()

    async def _run(self, room, ticket):
        loop = asyncio.get_running_loop()

        def valid():
            return not self.closed and ticket.valid(loop.time(), self.logger)

        batch = (ticket.candidate,)
        checked = await asyncio.to_thread(verify_candidates, self.repository, batch)
        if not valid():
            return
        if checked != batch:
            log_always(self.logger, "warning", "[ChatPlus] 按原地址恢复候选并完成复验")
        grades = rank_window(checked, room.state, self.cfg, loop.time())
        allowed = allow_analysis(grades, self.cfg)
        log_detail(
            self.logger,
            "[ChatPlus] 核验完成，候选=%d，分数=%s，允许分析=%s",
            len(checked),
            tuple(g.score for g in grades),
            allowed,
        )
        if not allowed:
            return
        async with self._active:
            if not valid():
                return
            view = await freeze(self.repository, self.archive, checked, grades, self.cfg, self.logger)
            if not valid() or not await finish_write(self.archive.begin, view):
                log_detail(self.logger, "[ChatPlus] 投递已处理或事件已失效，禁止重复请求")
                return
            delivery = await self._prepare(view, ticket, valid)
        if not delivery:
            await finish_write(self.archive.transition, view, "silent")
            log_detail(self.logger, "[ChatPlus] 本轮沉默，停止本条传播")
            return
        try:
            ticket.finish(delivery)
            log_detail(self.logger, "[ChatPlus] 放行唯一中心，候选=%d", delivery.proposal.number)
            # 放行后，后续插件可能停止传播，低优先级出口因而不会再被调用。
            # 只观察尚未提交的原事件。已提交的交付仍须等发送后回调或整轮超时。
            while not delivery.completed.done() and not delivery.submitted:
                await asyncio.wait({delivery.completed}, timeout=0.25)
                if (
                    not delivery.completed.done()
                    and not delivery.submitted
                    and not event_matches(ticket.event, delivery.center, self.logger)
                ):
                    log_detail(self.logger, "[ChatPlus] 原事件提前结束，撤销待提交的交付")
                    delivery.completed.set_result(False)
            if await asyncio.shield(delivery.completed):
                room.state.answered(delivery.center.message.sender_id, loop.time())
                log_detail(self.logger, "[ChatPlus] 本轮完成，平台发送调用已返回")
        finally:
            # 跨过本轮时限时仅留下结束信号，不占用模型槽位，不把事件传给下一轮。
            room.outlet = delivery.outlet_done
            if delivery.closed and not delivery.completed.done():
                # 发送后钩子已开始记账。轮次超时也要等写入完成，不能读到半轮。
                await asyncio.shield(delivery.completed)
            if not delivery.closed:
                delivery.closed = True
                await finish_write(
                    self.archive.transition, view, "unknown" if delivery.submitted else "failed"
                )

    async def _prepare(self, view, ticket, valid):
        """费用或外部动作一旦可能发生就保留登记。异常不换模型，不重放已执行工具。"""

        try:
            platform = ticket.event.get_platform_name()
            cid = None
            if self.cfg.compatibility.sync_conversation:
                try:
                    cid = await current_cid(self.context, view.source)
                except Exception as exc:
                    log_always(
                        self.logger,
                        "warning",
                        "[ChatPlus] 当前对话不可核实，跳过对话同步，原因=%s",
                        type(exc).__name__,
                    )
            advice = await analyze(self.context, view, self.cfg, platform, valid, self.logger)
            if not valid():
                return None
            proposal, persona = await decide(
                self.context, view, advice, self.cfg, platform, [ticket.event], valid, self.logger
            )
            if not proposal or not valid():
                return None
            # 临送出前再次核对全部参与判断的地址，期间清理了必要记录则放弃旧决定。
            checked = await asyncio.to_thread(verify_candidates, self.repository, view.candidates)
            if checked != view.candidates or not valid():
                return None
            return Delivery(
                view,
                proposal,
                ticket.deadline,
                persona,
                conversation_id=cid,
                owner=self,
                completed=asyncio.get_running_loop().create_future(),
            )
        except BaseException:
            await finish_write(self.archive.transition, view, "failed")
            raise
