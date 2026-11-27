"""D3 调度器（plan §5.4）：时间驱动 job 注册 + 幂等 + --once 手动入口。

验证：
- register_defaults 注册 plan §5.4 全部 9 个 job（时刻 / 周期 / 幂等键）；
- run_once 幂等：同一天第二次被跳过（返回 False）；
- run_once 手动入口：返回 True 并调用 handler；
- job_runs 落库：store 记 ``{idempotency_key}:{date}`` 标记（单机重启恢复）；
- build_scheduler 注册 APScheduler job（sentinel 走 30s 周期触发）。
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from kagent.memory.store import InMemoryMemoryStore
from kagent.runtime.clock import Clock
from kagent.runtime.scheduler import TradeScheduler


@pytest.fixture(autouse=True)
def _freeze_clock():
    """每个测试前后冻结到 09:30（Clock.today() = 2026-11-25）。"""
    Clock.freeze(datetime(2026, 11, 25, 9, 30, 0))
    yield
    Clock.unfreeze()


def _recorder() -> tuple:
    """返回 (handler, calls)：handler 记录传入日期。"""
    calls: list[str] = []

    async def _handler(date: str) -> None:
        calls.append(date)

    return _handler, calls


def test_register_defaults_registers_all_jobs():
    """plan §5.4 全部 9 个 job 已注册，时刻 / 周期 / 幂等键正确。"""
    sched = TradeScheduler()
    sched.register_defaults()

    assert set(sched._jobs) == {
        "close_pipeline", "premarket", "auction", "plan_confirm_lock",
        "open30", "sentinel_tick", "t_window", "t_window_stop", "journal",
    }
    # 时刻（plan §5.4 表）
    assert (sched._jobs["auction"].hour, sched._jobs["auction"].minute) == (9, 15)
    assert (sched._jobs["premarket"].hour, sched._jobs["premarket"].minute) == (8, 30)
    assert (sched._jobs["journal"].hour, sched._jobs["journal"].minute) == (15, 0)
    # 幂等键
    assert sched._jobs["plan_confirm_lock"].idempotency_key == "lock"
    assert sched._jobs["t_window"].idempotency_key == "tw"
    # sentinel 30s 周期触发
    assert sched._jobs["sentinel_tick"].interval_seconds == 30


def test_run_once_executes_then_idempotent():
    """run_once 第一次执行返回 True；同一天第二次幂等跳过返回 False。"""
    store = InMemoryMemoryStore()
    sched = TradeScheduler(store=store)
    handler, calls = _recorder()
    sched.register_defaults(handlers={"auction": handler})

    assert asyncio.run(sched.run_once("auction", "2026-11-25")) is True
    assert calls == ["2026-11-25"]
    # 同一天第二次 → 幂等跳过，handler 不再调用
    assert asyncio.run(sched.run_once("auction", "2026-11-25")) is False
    assert calls == ["2026-11-25"]


def test_run_once_marks_run_in_store():
    """已执行标记落库 ``{idempotency_key}:{date}``（单机重启后可恢复）。"""
    store = InMemoryMemoryStore()
    sched = TradeScheduler(store=store)
    handler, _ = _recorder()
    sched.register_defaults(handlers={"journal": handler})

    asyncio.run(sched.run_once("journal", "2026-11-25"))
    marker = asyncio.run(store.work_get("journal:2026-11-25"))
    assert marker == "1"


def test_non_idempotent_job_runs_every_time():
    """非幂等 job（sentinel 30s）不查标记、每次执行（去重靠 D5）。"""
    store = InMemoryMemoryStore()
    sched = TradeScheduler(store=store)
    handler, calls = _recorder()
    sched.register_defaults(handlers={"sentinel_tick": handler})

    assert sched._jobs["sentinel_tick"].idempotent is False
    assert asyncio.run(sched.run_once("sentinel_tick", "2026-11-25")) is True
    # 即使库里已有标记，非幂等 job 仍执行
    asyncio.run(store.work_set("sentinel_tick:2026-11-25", "1"))
    assert asyncio.run(sched.run_once("sentinel_tick", "2026-11-25")) is True
    assert len(calls) == 2


def test_run_once_unknown_job_raises():
    """未注册的 job 抛 KeyError。"""
    sched = TradeScheduler()
    with pytest.raises(KeyError):
        asyncio.run(sched.run_once("nope", "2026-11-25"))


def test_run_once_defaults_to_today():
    """未传 date 时用 Clock.today()（冻结 = 2026-11-25）。"""
    sched = TradeScheduler()
    handler, calls = _recorder()
    sched.register_defaults(handlers={"t_window": handler})

    asyncio.run(sched.run_once("t_window"))
    assert calls == ["2026-11-25"]


def test_default_journal_handler_runs_full_day():
    """缺省处理器：journal job 调用运行驱动 run_day（全日闭环落库）。"""
    store = InMemoryMemoryStore()
    sched = TradeScheduler(store=store)
    sched.register_defaults()  # 不传 handlers → journal 走缺省 run_day 处理器

    asyncio.run(sched.run_once("journal", "2026-11-25"))
    # run_day 跑完闭环后更新工作记忆 current_phase
    phase = asyncio.run(store.work_get("current_phase"))
    assert phase is not None


async def test_build_scheduler_registers_jobs():
    """APScheduler 注册全部 job（含 sentinel 周期触发）。"""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults()
    aps = sched.build_scheduler()
    assert isinstance(aps, AsyncIOScheduler)

    job_ids = {j.id for j in aps.get_jobs()}
    assert {"journal", "auction", "sentinel_tick", "premarket", "t_window"}.issubset(job_ids)

    # sentinel 走周期触发，其余走 cron（每日时刻）
    triggers = {j.id: type(j.trigger).__name__ for j in aps.get_jobs()}
    assert triggers["sentinel_tick"] == "IntervalTrigger"
    assert triggers["journal"] == "CronTrigger"


# ---------- kagent-jobs CLI ----------


def test_cli_list_prints_jobs(capsys):
    """``kagent-jobs --list`` 列出全部 9 个 job。"""
    from kagent.jobs import main

    rc = main(["--list"])
    out = capsys.readouterr().out
    assert rc == 0
    for name in ("journal", "auction", "sentinel_tick", "premarket", "t_window"):
        assert name in out
    assert "interval=30s" in out  # sentinel 周期


def test_cli_journal_executes():
    """``kagent-jobs journal --date`` 执行返回 0（跑 run_day）。"""
    from kagent.jobs import main

    rc = main(["journal", "--date", "2026-11-25"])
    assert rc == 0
