"""空库启动 + 运行时自动落库（2026-12-25）。

覆盖：空 canonical 仓库的 DataService 零行视图、ensure_warehouse 建骨架、
RuntimeIngest 首次落库/幂等跳过、后台启动自动跑、/api/v2/ingest 状态接口。
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime
from datetime import time as clock_time
from decimal import Decimal

import pandas as pd
import pytest

from kagent.data import canonical_ingest as ci
from kagent.data import runtime_ingest as ri
from kagent.data import catalog as tv
from kagent.data.catalog import DataService


def _bar_row(day: str) -> dict:
    d = date.fromisoformat(day)
    return {
        "instrument_id": "CN.SH.600000", "market_key": "CN.SH",
        "bar_time": datetime(d.year, d.month, d.day), "freq": "1d",
        "adjust_type": "none", "open": Decimal(10), "high": Decimal("10.2"),
        "low": Decimal("9.9"), "close": Decimal("10.1"),
        "pre_close": Decimal("10.0"), "volume": 12345,
        "amount": Decimal("123450.0"), "turnover_pct": 1.2,
        "float_shares": 1_000_000, "up_count": None, "down_count": None,
        "bar_count": 1, "is_complete": True, "ohlc_quality": "OHLC",
        "source_protocol": "quotation.K_Line", "quality": "OK",
        "extra": "{}", "trade_date": d, "year": d.year,
    }


def _fake_ingest(day: str, codes: list[str], info: dict) -> dict:
    root = tv.warehouse_root()
    assert root is not None
    df = pd.DataFrame([
        {"symbol_key": "SH.600000", "time": clock_time(9, 30), "price": 10.0,
         "vol": 100, "avg": 10.0},
        {"symbol_key": "SH.600000", "time": clock_time(9, 31), "price": 10.1,
         "vol": 20, "avg": 10.02},
    ])
    minutes = ci.ingest_minutes_frame(day, df, root=root)
    daily = ci.ingest_daily([day], rows_by_day={day: [_bar_row(day)]}, root=root)
    svc = tv.get_data_service()
    svc.refresh()
    return {"minutes": minutes, "daily": daily, "asOf": svc.health().get("asOf")}


@pytest.fixture()
def empty_warehouse(tmp_path, monkeypatch):
    root = tmp_path / "warehouse"
    monkeypatch.setenv("KAGENT_TDXVIEW_WAREHOUSE", str(root))
    tv.reset_for_tests()
    yield root
    tv.reset_for_tests()


def test_latest_completed_trading_day_cutoff():
    assert ri.latest_completed_trading_day(datetime(2026, 12, 25, 15, 29)) == "2026-12-24"
    assert ri.latest_completed_trading_day(datetime(2026, 12, 25, 15, 30)) == "2026-12-25"
    # 周六 → 周五
    assert ri.latest_completed_trading_day(datetime(2026, 12, 26, 10, 0)) == "2026-12-25"


def test_empty_dataservice_opens_typed_zero_views(empty_warehouse):
    svc = DataService(empty_warehouse)
    h = svc.health()
    assert h["hasHistory"] is False and h["asOf"] is None
    assert h["dailyBars"] == 0 and h["minuteRows"] == 0
    # 空视图可以 query，不抛 read_parquet 找不到文件
    assert svc._query("SELECT count(*) AS n FROM v_bars") == [{"n": 0}]
    assert svc._query("SELECT count(*) AS n FROM v_minutes") == [{"n": 0}]


def test_ensure_warehouse_root_bootstraps_and_first_ingest(empty_warehouse, monkeypatch):
    monkeypatch.setattr(ci, "list_universe_codes", lambda root=None: ["600000"])
    root = tv.ensure_warehouse_root()
    assert root == empty_warehouse
    assert (root / "ref" / "trading_day" / "data_0.parquet").is_file()
    svc = tv.get_data_service()
    assert svc.health()["hasHistory"] is False

    out = ri.RuntimeIngest(enabled=False, ingest_fn=_fake_ingest, backfill_days=0,
                           now_fn=lambda: datetime(2026, 12, 25, 16, 0)).run_once(
        target="2026-12-25", origin="test")
    assert out["phase"] == "done", out
    assert out["hasHistory"] is True
    assert out["asOf"] == "2026-12-25"
    assert out["lastRun"]["targetDate"] == "2026-12-25"
    assert svc.health()["dailyBars"] == 1
    assert svc.health()["minuteRows"] == 2
    assert svc.health()["tradingDays"] == 1
    assert (root / "md" / "bar" / "year=2026" / "data_ingest_20261225.parquet").is_file()
    assert (root / "md" / "intraday_minute" / "trade_date=2026-12-25" / "data_0.parquet").is_file()
    # 新交易日必须同时补 ref.trading_session；否则 warehouse_views 的派生周期为空
    sessions = pd.read_parquet(root / "ref" / "trading_session" / "data_0.parquet")
    assert len(sessions) == 6
    assert set(sessions["session_no"].astype(int)) == {1, 2}
    assert set(sessions["session_date"].astype(str)) == {"2026-12-25"}

    # 同日再次运行：幂等跳过，不再取数
    called: list[str] = []

    def _fail_if_called(day, codes, info):  # pragma: no cover
        called.append(day)
        raise AssertionError("已追平不应再次落库")

    out2 = ri.RuntimeIngest(enabled=False, ingest_fn=_fail_if_called).run_once(
        target="2026-12-25", origin="test")
    assert out2["phase"] == "skipped"
    assert called == []


def test_auto_thread_runs_when_warehouse_empty(empty_warehouse, monkeypatch):
    monkeypatch.setattr(ci, "list_universe_codes", lambda root=None: ["600000"])
    fired = threading.Event()
    calls: list[str] = []

    def fake(day, codes, info):
        calls.append(day)
        fired.set()
        return _fake_ingest(day, codes, info)

    m = ri.RuntimeIngest(enabled=True, ingest_fn=fake, poll_seconds=2, backfill_days=0,
                         now_fn=lambda: datetime(2026, 12, 25, 16, 0))
    try:
        m.start()
        assert fired.wait(5.0), "空库启动后后台线程没有触发落库"
        deadline = time.time() + 5.0
        while time.time() < deadline and m.status()["phase"] != "done":
            time.sleep(0.05)
        st = m.status()
        assert st["phase"] == "done", st
        assert st["hasHistory"] is True and st["asOf"] == "2026-12-25"
        assert calls == ["2026-12-25"]
    finally:
        m.stop()
        tv.reset_for_tests()


def test_empty_first_run_backfills_recent_trading_days(empty_warehouse, monkeypatch):
    """空库首启按 backfill_days 回补最近交易日（升序），而不是只补最新一天。"""
    monkeypatch.setattr(ci, "list_universe_codes", lambda root=None: ["600000"])
    calls: list[str] = []

    def fake(day, codes, info):
        assert info["days"][-1] == "2026-12-25"
        calls.append(day)
        return _fake_ingest(day, codes, info)

    m = ri.RuntimeIngest(
        enabled=False, ingest_fn=fake, backfill_days=3,
        now_fn=lambda: datetime(2026, 12, 25, 16, 0),
    )
    out = m.run_once(target="2026-12-25", origin="test")
    assert out["phase"] == "done", out
    assert calls == ["2026-12-23", "2026-12-24", "2026-12-25"]
    assert out["daysTotal"] == 3 and out["daysDone"] == 3
    assert out["asOf"] == "2026-12-25"
    assert out["lastRun"]["counts"]["daysRequested"] == calls


def test_existing_history_only_catches_up_missing_days(empty_warehouse, monkeypatch):
    """已有 asOf=12-24 的库只应补 12-25，不重新跑 60 天。"""
    monkeypatch.setattr(ci, "list_universe_codes", lambda root=None: ["600000"])
    # 先以 0 天回补建立 asOf=12-24 的最小库
    ri.RuntimeIngest(
        enabled=False, ingest_fn=_fake_ingest, backfill_days=0,
        now_fn=lambda: datetime(2026, 12, 24, 16, 0),
    ).run_once(target="2026-12-24", origin="test")
    calls: list[str] = []

    def fake(day, codes, info):
        calls.append(day)
        return _fake_ingest(day, codes, info)

    out = ri.RuntimeIngest(
        enabled=False, ingest_fn=fake, backfill_days=60,
        now_fn=lambda: datetime(2026, 12, 25, 16, 0),
    ).run_once(target="2026-12-25", origin="test")
    assert out["phase"] == "done", out
    assert calls == ["2026-12-25"]


def test_recent_trading_days_skips_weekend():
    assert ri.recent_trading_days("2026-12-27", 2) == ["2026-12-24", "2026-12-25"]
    assert ri.trading_days_after("2026-12-24", "2026-12-28") == ["2026-12-25", "2026-12-28"]


def test_api_ingest_status_and_trigger(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kagent.live.api_ingest import router

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(ri, "status", lambda: {"phase": "waiting", "hasHistory": False})
    monkeypatch.setattr(ri, "trigger", lambda **kw: {"phase": "probing", "running": True})
    client = TestClient(app)
    assert client.get("/api/v2/ingest/status").json()["phase"] == "waiting"
    assert client.post("/api/v2/ingest/run").json()["running"] is True


def test_create_app_mounts_ingest_routes(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    monkeypatch.setattr(ri, "status", lambda: {"phase": "waiting", "hasHistory": False})
    monkeypatch.setattr(ri, "trigger", lambda **kw: {"phase": "probing", "running": True})
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    assert client.get("/api/v2/ingest/status").status_code == 200
    assert client.post("/api/v2/ingest/run").status_code == 200
