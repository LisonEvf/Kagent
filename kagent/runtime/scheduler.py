"""D3 调度器（plan §5.4）：APScheduler 时间驱动，按交易日时刻触发各阶段 job。

调度器只负责「什么时候跑、跑一次、跑过记账」，不关心 job 内部做什么：

- 作业注册表：:class:`JobSpec`（名字 / 触发时刻 / 幂等键 / 可选周期）；
- 幂等：用 store 工作记忆记 ``{idempotency_key}:{date}``，同一天重复触发只跑一次；
- :meth:`TradeScheduler.run_once`：``--once`` 手动入口（``kagent-jobs <name> --date``）；
- job_runs 落库：单机重启后从 DB 恢复“已执行”标记；
- APScheduler：``coalesce=True`` + ``misfire_grace_time=300``，错过只补最新一次。

job 处理器（handler）可注入。缺省仅 ``journal`` job（15:00）调用运行驱动
:func:`run_day` 跑全日闭环；分阶段 job（auction/open30/t_window 等）的处理器
需由调用方注入（D4 分阶段人工中断后再补）。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from kagent.api.event_bus import EventBus
from kagent.memory.store import MemoryStore
from kagent.runtime.clock import Clock

JobHandler = Callable[[str], Awaitable[None]]


class JobSpec:
    """一个调度作业的定义（plan §5.4）。

    - ``hour``/``minute``：每日触发时刻（Asia/Shanghai）；
    - ``interval_seconds``：非空时走周期触发（如 sentinel 30s），否则走 cron；
    - ``idempotency_key``：幂等键前缀（``{key}:{date}``），缺省用 ``name``；
    - ``idempotent``：是否按天幂等（sentinel 30s 周期触发需 ``False``，去重靠 D5）。
    """

    def __init__(
        self,
        name: str,
        hour: int,
        minute: int,
        handler: JobHandler,
        *,
        idempotency_key: str | None = None,
        interval_seconds: int | None = None,
        idempotent: bool = True,
        coalesce: bool = True,
        misfire_grace_time: int = 300,
    ) -> None:
        self.name = name
        self.hour = hour
        self.minute = minute
        self.handler = handler
        self.idempotency_key = idempotency_key or name
        self.interval_seconds = interval_seconds
        self.idempotent = idempotent
        self.coalesce = coalesce
        self.misfire_grace_time = misfire_grace_time


class TradeScheduler:
    """交易日调度器（plan §5.4）。

    构造时传入 ``store``（幂等标记 / job_runs 落库）；未传时用进程内
    :class:`InMemoryMemoryStore`（仅当次进程有效，重启丢失——生产应接 Redis/DB）。
    """

    def __init__(self, store: MemoryStore | None = None) -> None:
        self._store = store
        self._jobs: dict[str, JobSpec] = {}
        self._scheduler: AsyncIOScheduler | None = None

    # ---------- 注册 ----------

    def register(self, spec: JobSpec) -> None:
        """注册一个 job。"""
        self._jobs[spec.name] = spec

    def specs(self) -> list[JobSpec]:
        """按注册顺序返回全部 JobSpec（CLI --list / 观测用）。"""
        return list(self._jobs.values())

    def register_defaults(
        self, handlers: dict[str, JobHandler] | None = None
    ) -> None:
        """注册 plan §5.4 全部 9 个 job。

        ``handlers`` 提供分阶段处理器（按 job 名）；未提供的 job 用缺省处理器：
        ``journal`` → :func:`run_day` 全日闭环，其余 → 空操作（需注入，见文档）。
        """
        handlers = handlers or {}

        async def _noop(date: str) -> None:
            return None

        async def _run_day(date: str) -> None:
            from kagent.runtime.driver import run_day

            store = self._store
            if store is None:  # 缺省进程内 store
                from kagent.memory.store import InMemoryMemoryStore

                store = InMemoryMemoryStore()
            await run_day(store, EventBus(), {"trade_date": date})

        specs = [
            JobSpec("close_pipeline", 15, 5, handlers.get("close_pipeline", _noop),
                    idempotency_key="close"),
            JobSpec("premarket", 8, 30, handlers.get("premarket", _noop),
                    idempotency_key="premarket"),
            JobSpec("auction", 9, 15, handlers.get("auction", _noop),
                    idempotency_key="auction"),
            JobSpec("plan_confirm_lock", 9, 25, handlers.get("plan_confirm_lock", _noop),
                    idempotency_key="lock"),
            JobSpec("open30", 10, 0, handlers.get("open30", _noop),
                    idempotency_key="open30"),
            JobSpec("sentinel_tick", 0, 0, handlers.get("sentinel_tick", _noop),
                    interval_seconds=30, idempotent=False),
            JobSpec("t_window", 14, 0, handlers.get("t_window", _noop),
                    idempotency_key="tw"),
            JobSpec("t_window_stop", 14, 57, handlers.get("t_window_stop", _noop)),
            JobSpec("journal", 15, 0, handlers.get("journal", _run_day),
                    idempotency_key="journal"),
        ]
        for spec in specs:
            self.register(spec)

    # ---------- 幂等 / 手动入口 ----------

    def _work_key(self, spec: JobSpec, date: str) -> str:
        return f"{spec.idempotency_key}:{date}"

    async def _guarded_run(self, spec: JobSpec, date: str) -> bool:
        """带幂等的 job 执行：返回 True=已执行，False=当天已跑过被跳过。

        ``spec.idempotent=False``（如 sentinel 30s 周期触发）跳过幂等记账，
        直接跑处理器（去重交给 D5 EventDedup）。
        """
        if spec.idempotent:
            if self._store is not None:
                done = await self._store.work_get(self._work_key(spec, date))
                if done:
                    return False
            await spec.handler(date)
            if self._store is not None:
                await self._store.work_set(self._work_key(spec, date), "1")
            return True
        await spec.handler(date)
        return True

    async def run_once(self, name: str, date: str | None = None) -> bool:
        """``--once`` 手动入口（``kagent-jobs <name> --date``）。

        返回 True=本次执行，False=当天已执行过被幂等跳过。未注册 job 抛 KeyError。
        """
        if name not in self._jobs:
            raise KeyError(f"未注册的 job：{name}")
        spec = self._jobs[name]
        date = date or Clock.today()
        return await self._guarded_run(spec, date)

    # ---------- APScheduler ----------

    def build_scheduler(self) -> AsyncIOScheduler:
        """构建并注册全部 job 的 APScheduler（未启动；调用 :meth:`start` 启动）。"""
        sched = AsyncIOScheduler(timezone="Asia/Shanghai")
        for spec in self._jobs.values():
            if spec.interval_seconds:
                trigger: BaseTrigger = IntervalTrigger(
                    seconds=spec.interval_seconds, timezone="Asia/Shanghai"
                )
            else:
                trigger = CronTrigger(
                    hour=spec.hour, minute=spec.minute, timezone="Asia/Shanghai"
                )
            sched.add_job(
                self._wrap(spec),
                trigger,
                id=spec.name,
                replace_existing=True,
                coalesce=spec.coalesce,
                misfire_grace_time=spec.misfire_grace_time,
            )
        return sched

    def _wrap(self, spec: JobSpec) -> Callable[..., Awaitable[None]]:
        """把 job 处理器包成 APScheduler 回调（带幂等，按 Clock.today 取日）。"""
        async def _run(**kwargs) -> None:
            date = Clock.today()
            await self._guarded_run(spec, date)

        return _run

    async def start(self) -> None:
        """启动调度器（幂等：已启动则不重复启动）。"""
        if self._scheduler is None or not self._scheduler.running:
            self._scheduler = self.build_scheduler()
            self._scheduler.start()

    async def stop(self) -> None:
        """停止调度器。"""
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._scheduler = None

    # ---------- 错过补偿三层防护 ----------

    @staticmethod
    def prev_trading_day(date_str: str | None = None) -> str:
        """返回上一个交易日（跳过周末）。"""
        from datetime import timedelta as _td
        d = Clock.now().date() if date_str is None else __import__("datetime").date.fromisoformat(date_str)
        d -= _td(days=1)
        while d.weekday() >= 5:
            d -= _td(days=1)
        return d.isoformat()

    async def catch_up_on_start(self) -> list[str]:
        """L1 启动追赶：检查当天已过时刻的 job，在交易时段内立即补跑。

        只补跑幂等 job（周期触发如 sentinel_tick 不需要追赶）。
        返回实际补跑的 job 名列表。
        """
        from kagent.live.service import market_open_now, session_phase

        now = Clock.now()
        today = Clock.today()
        hm_now = now.hour * 60 + now.minute

        # 非交易时段不追赶
        phase, _ = session_phase(now)
        if phase == "IDLE":
            return []

        caught: list[str] = []
        for spec in self._jobs.values():
            if not spec.idempotent:
                continue  # 周期触发不需要追赶
            if spec.interval_seconds:
                continue
            job_hm = spec.hour * 60 + spec.minute
            if job_hm >= hm_now:
                continue  # 还没到时间
            # 已过时刻 → 检查幂等标记
            ran = await self._guarded_run(spec, today)
            if ran:
                caught.append(spec.name)
        return caught

    async def check_yesterday_completion(self) -> bool:
        """L3 次日回补：检查昨日 journal 是否完成，未完成则补跑。

        应在 premarket job 之前调用。
        返回 True=补跑了昨日闭环，False=昨日已完成或无需补。
        """
        yesterday = self.prev_trading_day()
        journal_key = f"journal:{yesterday}"

        if self._store is not None:
            done = await self._store.work_get(journal_key)
            if done:
                return False  # 昨日已完成

        # 昨日未完成 → 补跑 journal
        spec = self._jobs.get("journal")
        if spec is None:
            return False
        await spec.handler(yesterday)
        if self._store is not None:
            await self._store.work_set(journal_key, "1")
        return True
