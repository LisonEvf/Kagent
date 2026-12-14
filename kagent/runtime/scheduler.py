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
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from kagent.api.event_bus import EventBus
from kagent.memory.store import MemoryStore
from kagent.runtime.clock import Clock

JobHandler = Callable[[str], Awaitable[None]]


class _BoundarySpec:
    """区间边界 job 的「当日唯一」投影：幂等键追加区间代码。

    借壳 JobSpec 的最小属性集，只为让 :meth:`TradeScheduler._guarded_run`
    把同一天的 9 个边界分别记账（否则第 2 个边界起全被幂等跳过）。
    """

    def __init__(self, spec: JobSpec, boundary: tuple[int, int, str]) -> None:
        self._spec = spec
        self.idempotency_key = f"{spec.idempotency_key}:{boundary[2]}"
        self.idempotent = spec.idempotent
        self.handler = spec.handler
        self.boundary = boundary

    def __getattr__(self, item):  # 其余属性透明转发
        return getattr(self._spec, item)


class JobSpec:
    """一个调度作业的定义（plan §5.4）。

    - ``hour``/``minute``：每日触发时刻（Asia/Shanghai）；
    - ``interval_seconds``：非空时走周期触发（如 sentinel 30s），否则走 cron；
    - ``intraday_boundaries``：非空时走**区间边界触发**（融合方案 A3）——
      一天多个不同时刻，既不是 cron（cron 只给一个时刻）也不是 interval
      （周期固定）。用 ``DateTrigger`` 逐日注册，缺省按 240 个交易日的窗口滚动；
      处理器收到 ``kwargs["boundary"] = (hour, minute, code)``；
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
        intraday_boundaries: list[tuple[int, int, str]] | None = None,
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
        self.intraday_boundaries = list(intraday_boundaries or [])
        self.idempotent = idempotent
        self.coalesce = coalesce
        self.misfire_grace_time = misfire_grace_time

    @property
    def is_interval(self) -> bool:
        return bool(self.interval_seconds)

    @property
    def is_intraday(self) -> bool:
        return bool(self.intraday_boundaries) and not self.interval_seconds


class TradeScheduler:
    """交易日调度器（plan §5.4）。

    构造时传入 ``store``（幂等标记 / job_runs 落库）；未传时用进程内
    :class:`InMemoryMemoryStore`（仅当次进程有效，重启丢失——生产应接 Redis/DB）。
    """

    def __init__(self, store: MemoryStore | None = None) -> None:
        self._store = store
        self._jobs: dict[str, JobSpec] = {}
        self._scheduler: AsyncIOScheduler | None = None
        # register_defaults() 会填充：哪些 job 实际是空操作（D12-14）
        self._noop_jobs: list[str] = []
        #: 标记「这个是应用启动时那个实例」，供 ``/pulse`` 读取自检状态。
        #: 不做成模块级单例函数，是为了让测试可以随便造实例而不互相干扰。
        self.is_default = False

    # ---------- 注册 ----------

    def register(self, spec: JobSpec) -> None:
        """注册一个 job。"""
        self._jobs[spec.name] = spec

    def specs(self) -> list[JobSpec]:
        """按注册顺序返回全部 JobSpec（CLI --list / 观测用）。"""
        return list(self._jobs.values())

    def noop_jobs(self) -> list[str]:
        """实际使用空操作处理器的 job 名（``register_defaults`` 后可用）。

        D12-14：``OWNERS`` 把这些 job 登记成某个 owner「负责」，
        但它们到点什么都不做——这份清单就是让 ``trigger_owners.check``
        能把这种「登记与实现不一致」暴露出来，而不是等用户发现没动静。
        """
        return list(getattr(self, "_noop_jobs", []))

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
        # D12-14：记下哪些 job 实际拿的是缺省 _noop。
        # 供 trigger_owners.check(noop_jobs=...) 发现「登记为已接线、实际空转」——
        # 这类不一致在 /pulse 上看不出来，却意味着该时刻什么都不会发生。
        self._noop_jobs = [s.name for s in specs if s.handler is _noop]
        for spec in specs:
            self.register(spec)

    # ---------- 幂等 / 手动入口 ----------

    def _work_key(self, spec: JobSpec, date: str) -> str:
        return f"{spec.idempotency_key}:{date}"

    async def _guarded_run(
        self,
        spec: JobSpec,
        date: str,
        boundary: tuple[int, int, str] | None = None,
    ) -> bool:
        """带幂等的 job 执行：返回 True=已执行，False=当天已跑过被跳过。

        ``spec.idempotent=False``（如 sentinel 30s 周期触发）跳过幂等记账，
        直接跑处理器（去重交给 D5 EventDedup）。

        ``boundary`` 非空时（区间边界 job）：处理器按
        ``handler(date, boundary=...)`` 调用；若处理器只接受一个位置参数，
        则退化为 ``handler(date)``（兼容既有注入方式与单测）。
        """
        async def _call() -> None:
            if boundary is None:
                await spec.handler(date)
                return
            try:
                await spec.handler(date, boundary=boundary)
            except TypeError:
                # 处理器不接受 boundary 关键字 → 退化为单参调用
                await spec.handler(date)

        if spec.idempotent:
            if self._store is not None:
                done = await self._store.work_get(self._work_key(spec, date))
                if done:
                    return False
            await _call()
            if self._store is not None:
                await self._store.work_set(self._work_key(spec, date), "1")
            return True
        await _call()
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
                sched.add_job(
                    self._wrap(spec),
                    trigger,
                    id=spec.name,
                    replace_existing=True,
                    coalesce=spec.coalesce,
                    misfire_grace_time=spec.misfire_grace_time,
                )
                continue
            if spec.is_intraday:
                # 区间边界：一天多个不同时刻，逐日注册（融合方案 A3）
                for when, boundary in self._intraday_dates(spec):
                    sched.add_job(
                        self._wrap(spec, boundary=boundary),
                        DateTrigger(run_date=when, timezone="Asia/Shanghai"),
                        id=f"{spec.name}@{when:%Y%m%dT%H%M}-{boundary[2]}",
                        replace_existing=True,
                        coalesce=spec.coalesce,
                        misfire_grace_time=spec.misfire_grace_time,
                    )
                continue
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

    # 区间边界的前瞻注册天数：进程通常在同一天内重启，240 天足够覆盖
    # 一次长假期间不重启的极端情况；超过后由 ``rearm_intraday`` 滚动补齐。
    INTRADAY_HORIZON_DAYS = 240

    def _intraday_dates(
        self, spec: JobSpec
    ) -> list[tuple[datetime, tuple[int, int, str]]]:
        """把 ``intraday_boundaries`` 展开成 ``[(datetime, boundary), ...]``。

        只注册**交易日**（走 ``kagent.data.calendar.is_trading_day``），
        非交易日不产生触发——否则周末会空跑 9 次扫描。
        """
        from kagent.data.calendar import is_trading_day

        today = datetime.now().date()
        out: list[tuple[datetime, tuple[int, int, str]]] = []
        for delta in range(self.INTRADAY_HORIZON_DAYS):
            day = today + timedelta(days=delta)
            if not is_trading_day(day):
                continue
            for hh, mm, code in spec.intraday_boundaries:
                out.append((datetime(day.year, day.month, day.day, hh, mm), (hh, mm, code)))
        return out

    def _wrap(
        self, spec: JobSpec, boundary: tuple[int, int, str] | None = None
    ) -> Callable[..., Awaitable[None]]:
        """把 job 处理器包成 APScheduler 回调（带幂等，按 Clock.today 取日）。

        区间边界 job 额外传 ``boundary=(hour, minute, code)`` 给处理器；
        幂等键也带上区间代码，否则同一天 9 个边界会被当成同一个 job 只跑一次。
        """
        async def _run(**kwargs) -> None:
            date = Clock.today()
            if boundary is not None:
                spec_effective = _BoundarySpec(spec, boundary)
                await self._guarded_run(spec_effective, date, boundary=boundary)
            else:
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
        """返回上一个交易日（D11-13：走法定休市日历，不再只跳周末）。"""
        from kagent.data.calendar import prev_trading_day as _prev

        base = date_str or Clock.today()
        return _prev(base)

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
