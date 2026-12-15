"""分阶段 job 真的执行了（P2-3）。

## 这个缺陷为什么隐蔽

``TradeScheduler`` 注册了 9 个 job，``app.py`` 调用 ``register_defaults()`` **不传 handlers**，
于是除 ``journal`` 外全部落到 ``_noop``。而 ``trigger_owners`` 把它们标成
``deferred`` 之后，自检返回 **0 条 findings** ——「没有报警」被当成了「没问题」。

看板上 ``/pulse → triggers.owners`` 显示「scheduler 管着 premarket/auction/open30…」，
实际到点什么都不发生。**登记与实现的脱离，比明确说"没做"更难发现。**

这里断言三件事：
1. 接上处理器后，``noop_jobs`` 必须显著下降（8 → 2）；
2. 每个阶段 handler 被调用后**真的留下痕迹**（``phase_marks``）；
3. handler 失败不抛异常（调度器不能被单个阶段拖垮）。
"""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def marks_path(tmp_path, monkeypatch):
    p = tmp_path / "phase_marks.json"
    monkeypatch.setenv("KAGENT_PHASE_MARKS", str(p))
    return p


@pytest.fixture()
def fake_sources(monkeypatch):
    """阶段 handler 的数据源 → 固定快照。

    D15-14：此前 handler 调的 ``svc.snapshot()`` 根本不存在，测试却只断言
    「有痕迹」，于是 2026-12-15 早上 auction/open30 的 payload 全是 null
    也没人发现。这里换成真实的方法名，并要求 payload 里必须有数。
    """
    from kagent.live import holdings_store, watchlist
    from kagent.live.service import LiveMarketService

    snap = {"breadth": {
        "up": 1872, "down": 3509, "limit_up": 32, "limit_down": 29,
        "open_ratio": 0.34, "up_ratio": 0.34, "fail_limit": 28,
        "fail_rate": 0.47, "touched_limit": 60,
    }}
    monkeypatch.setattr(LiveMarketService, "market_snapshot",
                        lambda self, *a, **k: dict(snap), raising=True)
    monkeypatch.setattr(watchlist, "list_items", lambda: [{"code": "600519"}])
    monkeypatch.setattr(holdings_store, "list_holdings",
                        lambda: [{"code": "600519", "cost": 10.0}])
    return snap


# ---------------------------------------------------------------- 接线本身


def test_phase_handlers_cover_most_jobs():
    """接上处理器后，空转 job 必须从 8 个降到 2 个。

    剩下两个是**刻意的**：
    - ``sentinel_tick``：与 pulse 的 alert_eval 语义重叠，接上等于同一批规则评估两遍；
    - ``plan_confirm_lock``：只有 D4 人工中断路径才需要。
    """
    from kagent.runtime.job_handlers import as_async_handlers
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults(handlers=as_async_handlers())
    noop = set(sched.noop_jobs())
    assert noop == {"sentinel_tick", "plan_confirm_lock"}, (
        f"空转 job 应只剩这两个（其余都已接线），实际 {sorted(noop)}")


def test_without_handlers_eight_jobs_are_noop():
    """反证：不传 handlers 时确实是 8 个空转 —— 这是缺陷的原貌。"""
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults()
    assert len(sched.noop_jobs()) == 8


def test_selfcheck_reports_remaining_noop():
    """剩下的 2 个必须持续出现在自检里，不能因为标了 deferred 就放过。"""
    from kagent.runtime import trigger_owners
    from kagent.runtime.job_handlers import as_async_handlers
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults(handlers=as_async_handlers())
    summ = trigger_owners.summary(
        scheduler_jobs=[s.name for s in sched.specs()],
        noop_jobs=sched.noop_jobs())
    assert summ["n_noop"] == 2
    assert summ["findings_n"] >= 2, "剩余空转必须被如实报出"
    assert set(summ["by_kind"].get("noop_still_noop") or []) == {
        "sentinel_tick", "plan_confirm_lock"}


# ---------------------------------------------------------------- 执行与留痕


@pytest.mark.parametrize("phase", [
    "premarket", "auction", "open30", "t_window", "t_window_stop", "close_pipeline"])
def test_each_phase_handler_leaves_a_mark(phase, marks_path, fake_sources):
    """每个阶段 handler 跑过之后必须留下痕迹（否则和 _noop 没区别）。"""
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    fn = getattr(job_handlers, phase)
    out = fn("2026-12-15")
    assert isinstance(out, dict), f"{phase} 应返回 dict，实际 {type(out)}"
    assert out.get("ok") is not False, f"{phase} 执行失败：{out.get('error')}"

    marks = phase_marks.today("2026-12-15")
    assert phase in marks, f"{phase} 没留下痕迹：{marks}"
    assert marks[phase]["runs"] >= 1


def test_repeated_run_increments_count(marks_path, fake_sources):
    """可补跑：同一天跑两次不能覆盖成 1 次，要能看出「跑了两遍」。"""
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    job_handlers.premarket("2026-12-15")
    job_handlers.premarket("2026-12-15")
    marks = phase_marks.today("2026-12-15")
    assert marks["premarket"]["runs"] == 2


def test_marks_are_isolated_per_day(marks_path, fake_sources):
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    job_handlers.auction("2026-12-15")
    assert "auction" in phase_marks.today("2026-12-15")
    assert phase_marks.today("2026-12-16") == {}


# ---------------------------------------------------------------- 失败隔离


def test_handler_failure_does_not_raise(marks_path, monkeypatch, fake_sources):
    """handler 内部异常必须被吞成 ``{"ok": False}``，不能炸掉调度器。"""
    from kagent.runtime import job_handlers

    svc = importlib.import_module("kagent.live.service")

    def boom(*a, **k):
        raise RuntimeError("模拟取数失败")

    monkeypatch.setattr(svc.LiveMarketService, "market_snapshot", boom, raising=True)
    out = job_handlers.auction("2026-12-15")
    assert out["ok"] is False
    assert "RuntimeError" in out["error"]


def test_async_wrapper_never_raises(marks_path, monkeypatch, fake_sources):
    """转成 async 后的包装层同样不能抛（APScheduler 会记成 job 失败）。"""
    from kagent.runtime import job_handlers

    def boom(date: str):
        raise RuntimeError("x")

    monkeypatch.setitem(job_handlers.PHASE_HANDLERS, "premarket", boom)
    handlers = job_handlers.as_async_handlers()
    # 不应抛
    import asyncio

    asyncio.run(handlers["premarket"]("2026-12-15"))


# ---------------------------------------------------------------- payload 必须有数


def test_auction_payload_has_real_numbers(fake_sources, marks_path):
    """auction 的 payload 不能是 null —— 它要采集的就是宽度快照。"""
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    out = job_handlers.auction("2026-12-15")
    assert out["up"] == 1872 and out["limit_up"] == 32 and out["open_ratio"] == 0.34
    payload = phase_marks.today("2026-12-15")["auction"]["payload"]
    assert payload["up"] == 1872 and payload["open_ratio"] == 0.34


def test_open30_payload_has_real_numbers(fake_sources, marks_path):
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    out = job_handlers.open30("2026-12-15")
    assert out["fail_limit"] == 28 and out["fail_rate"] == 0.47
    payload = phase_marks.today("2026-12-15")["open30"]["payload"]
    assert payload["fail_limit"] == 28 and payload["touched_limit"] == 60


def test_close_pipeline_payload_has_real_numbers(fake_sources, marks_path):
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    out = job_handlers.close_pipeline("2026-12-15")
    assert out["up_ratio"] == 0.34 and out["limit_down"] == 29
    payload = phase_marks.today("2026-12-15")["close_pipeline"]["payload"]
    assert payload["limit_down"] == 29


def test_premarket_and_t_window_read_existing_stores(fake_sources, marks_path):
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    out = job_handlers.premarket("2026-12-15")
    assert out["watch_n"] == 1
    out2 = job_handlers.t_window("2026-12-15")
    assert out2["holdings_n"] == 1
    marks = phase_marks.today("2026-12-15")
    assert marks["premarket"]["payload"]["watch_n"] == 1
    assert marks["t_window"]["payload"]["holdings_n"] == 1


def test_t_window_stop_records_timestamp(fake_sources, marks_path):
    from kagent.live import phase_marks
    from kagent.runtime import job_handlers

    out = job_handlers.t_window_stop("2026-12-15")
    assert out.get("window_closed_at")
    assert phase_marks.today("2026-12-15")["t_window_stop"]["payload"]["window_closed_at"]


# ---------------------------------------------------------------- 与 run_day 的边界


def test_phase_handlers_do_not_call_run_day():
    """阶段 handler **不得**跑完整闭环 —— 否则同一交易日会被重跑 5 次。

    这是 P2-3 最容易做错的地方：把 ``run_day`` 直接挂到 5 个阶段 job 上，
    看起来「接好了」，实际每次都在重跑 premarket→close 的全链路。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "kagent" / "runtime" / "job_handlers.py").read_text("utf-8")
    # 允许在注释里提到，但不允许在代码里 import / 调用
    code_lines = [ln for ln in text.splitlines()
                  if not ln.strip().startswith("#")]
    code = "\n".join(code_lines)
    assert "run_day(" not in code, "阶段 handler 不得调用 run_day"
    assert "from kagent.runtime.driver import run_day" not in code
