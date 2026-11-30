"""错过补偿三层防护测试。

覆盖：
- L1: catch_up_on_start（当天已过时刻的 job 补跑）
- L2: APScheduler misfire 配置验证
- L3: check_yesterday_completion（昨日未闭环补跑）
- prev_trading_day 工具函数
"""

from __future__ import annotations

import pytest


# ───────────── prev_trading_day ─────────────

class TestPrevTradingDay:
    def test_weekday_to_weekday(self):
        """周三→周二。"""
        from kagent.runtime.scheduler import TradeScheduler
        # 用固定日期测试
        result = TradeScheduler.prev_trading_day("2026-12-03")  # 周三
        assert result == "2026-12-02"  # 周二

    def test_tuesday_to_monday(self):
        """周二→周一。"""
        from kagent.runtime.scheduler import TradeScheduler
        result = TradeScheduler.prev_trading_day("2026-12-01")  # 周二
        assert result == "2026-11-30"  # 周一

    def test_monday_to_friday(self):
        """周一→上周五（跳过周末）。"""
        from kagent.runtime.scheduler import TradeScheduler
        result = TradeScheduler.prev_trading_day("2026-11-30")  # 周一
        assert result == "2026-11-27"  # 周五


# ───────────── L1: catch_up_on_start ─────────────

class TestCatchUpOnStart:
    @pytest.mark.asyncio
    async def test_no_catchup_in_idle(self):
        """IDLE 时段不追赶。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from kagent.runtime.clock import Clock
        from kagent.runtime.scheduler import TradeScheduler

        # 冻结到周末
        Clock.freeze(datetime(2026, 11, 29, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")))  # 周日
        try:
            scheduler = TradeScheduler()
            scheduler.register_defaults()
            caught = await scheduler.catch_up_on_start()
            assert caught == []
        finally:
            Clock.unfreeze()

    @pytest.mark.asyncio
    async def test_catchup_missed_jobs(self):
        """交易时段内，已过时刻的 job 被补跑。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from kagent.runtime.clock import Clock
        from kagent.memory.store import InMemoryMemoryStore
        from kagent.runtime.scheduler import TradeScheduler

        # 冻结到工作日 10:30（auction 9:15 和 open30 10:00 已过）
        Clock.freeze(datetime(2026, 12, 3, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai")))  # 周三
        try:
            store = InMemoryMemoryStore()
            scheduler = TradeScheduler(store=store)
            # 注册一个已过的 job 和一个未到的 job
            ran_dates = []

            async def mock_handler(date: str) -> None:
                ran_dates.append(date)

            from kagent.runtime.scheduler import JobSpec
            scheduler.register(JobSpec("test_past", 9, 0, mock_handler))
            scheduler.register(JobSpec("test_future", 14, 0, mock_handler))

            caught = await scheduler.catch_up_on_start()
            assert "test_past" in caught
            assert "test_future" not in caught
            assert len(ran_dates) == 1
        finally:
            Clock.unfreeze()

    @pytest.mark.asyncio
    async def test_catchup_skips_already_ran(self):
        """已执行过的 job 不会被重复补跑（幂等）。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from kagent.runtime.clock import Clock
        from kagent.memory.store import InMemoryMemoryStore
        from kagent.runtime.scheduler import TradeScheduler, JobSpec

        Clock.freeze(datetime(2026, 12, 3, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai")))
        try:
            store = InMemoryMemoryStore()
            # 预设幂等标记
            await store.work_set("test_idem:2026-12-03", "1")

            scheduler = TradeScheduler(store=store)
            ran = []

            async def handler(date: str) -> None:
                ran.append(date)

            scheduler.register(JobSpec("test_idem", 9, 0, handler, idempotency_key="test_idem"))
            caught = await scheduler.catch_up_on_start()
            assert "test_idem" not in caught
            assert ran == []
        finally:
            Clock.unfreeze()

    @pytest.mark.asyncio
    async def test_catchup_skips_non_idempotent(self):
        """周期触发 job（idempotent=False）不参与追赶。"""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from kagent.runtime.clock import Clock
        from kagent.runtime.scheduler import TradeScheduler, JobSpec

        Clock.freeze(datetime(2026, 12, 3, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai")))
        try:
            scheduler = TradeScheduler()
            ran = []

            async def handler(date: str) -> None:
                ran.append(date)

            scheduler.register(JobSpec("tick", 0, 0, handler,
                                       interval_seconds=30, idempotent=False))
            caught = await scheduler.catch_up_on_start()
            assert "tick" not in caught
            assert ran == []
        finally:
            Clock.unfreeze()


# ───────────── L2: misfire 配置验证 ─────────────

class TestMisfireConfig:
    def test_default_misfire_grace_time(self):
        """默认 misfire_grace_time=300（5分钟）。"""
        from kagent.runtime.scheduler import JobSpec
        spec = JobSpec("test", 9, 0, lambda d: None)
        assert spec.misfire_grace_time == 300

    def test_coalesce_default_true(self):
        """默认 coalesce=True（多次错过只补最新一次）。"""
        from kagent.runtime.scheduler import JobSpec
        spec = JobSpec("test", 9, 0, lambda d: None)
        assert spec.coalesce is True

    def test_build_scheduler_passes_misfire(self):
        """build_scheduler 将 misfire_grace_time 传给 APScheduler。"""
        from kagent.runtime.scheduler import TradeScheduler, JobSpec
        scheduler = TradeScheduler()
        ran = []

        async def handler(date: str) -> None:
            ran.append(date)

        scheduler.register(JobSpec("test_mf", 9, 0, handler, misfire_grace_time=600))
        aps = scheduler.build_scheduler()
        job = aps.get_job("test_mf")
        assert job is not None
        assert job.misfire_grace_time == 600


# ───────────── L3: check_yesterday_completion ─────────────

class TestCheckYesterdayCompletion:
    @pytest.mark.asyncio
    async def test_yesterday_already_done(self):
        """昨日已完成 → 不补跑。"""
        from kagent.memory.store import InMemoryMemoryStore
        from kagent.runtime.scheduler import TradeScheduler

        store = InMemoryMemoryStore()
        yesterday = TradeScheduler.prev_trading_day()
        await store.work_set(f"journal:{yesterday}", "1")

        scheduler = TradeScheduler(store=store)
        scheduler.register_defaults()
        result = await scheduler.check_yesterday_completion()
        assert result is False

    @pytest.mark.asyncio
    async def test_yesterday_not_done_triggers_journal(self):
        """昨日未完成 → 补跑 journal。"""
        from kagent.memory.store import InMemoryMemoryStore
        from kagent.runtime.scheduler import TradeScheduler

        store = InMemoryMemoryStore()
        scheduler = TradeScheduler(store=store)

        # 注入一个会记录调用的 handler
        called_with = []

        async def mock_journal(date: str) -> None:
            called_with.append(date)

        from kagent.runtime.scheduler import JobSpec
        scheduler.register(JobSpec("journal", 15, 0, mock_journal, idempotency_key="journal"))

        result = await scheduler.check_yesterday_completion()
        assert result is True
        assert len(called_with) == 1
        assert called_with[0] == TradeScheduler.prev_trading_day()

    @pytest.mark.asyncio
    async def test_no_journal_spec_returns_false(self):
        """未注册 journal job → 返回 False。"""
        from kagent.memory.store import InMemoryMemoryStore
        from kagent.runtime.scheduler import TradeScheduler

        store = InMemoryMemoryStore()
        scheduler = TradeScheduler(store=store)
        # 不注册任何 job
        result = await scheduler.check_yesterday_completion()
        assert result is False
