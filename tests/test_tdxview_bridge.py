"""tdxview 数据源/数据库迁入：bridge 映射与历史分时接入（2026-12-24）。"""

from __future__ import annotations

import pytest

from kagent.data import tdxview_bridge as tv
from kagent.live import api_iv_chart as chart


def test_symbol_of_aliases():
    assert tv.symbol_of("600000") == "CN.SH.600000"
    assert tv.symbol_of("SH600000") == "CN.SH.600000"
    assert tv.symbol_of("600000.SH") == "CN.SH.600000"
    assert tv.symbol_of("CN.SH.600000") == "CN.SH.600000"
    assert tv.symbol_of("000001") == "CN.SZ.000001"
    assert tv.symbol_of("920000") == "CN.BJ.920000"
    assert tv.symbol_of("688311") == "CN.SH.688311"
    assert tv.symbol_of("bad") is None


def test_load_history_prefers_tdxview(monkeypatch):
    rows = [{"t": "09:30", "price": 10.54, "avg": 10.5135, "vol": 15672.0}]
    calls = []
    monkeypatch.setattr(tv, "load_day_minutes",
                        lambda code, day: calls.append((code, day)) or rows)
    got, q, src = chart._load_history("600000", "2026-12-18")
    assert got == rows and q == "ok"
    assert src == "tdxview:md.intraday_minute"
    assert calls == [("600000", "2026-12-18")]


def test_load_history_tdxview_failure_falls_back(monkeypatch, tmp_path):
    def boom(code, day):
        raise RuntimeError("duckdb down")

    monkeypatch.setattr(tv, "load_day_minutes", boom)
    monkeypatch.setattr(chart, "_data_root", lambda: tmp_path)
    got, q, src = chart._load_history("600000", "2026-12-18")
    assert got == [] and q == "missing" and src.startswith("local:")


needs_warehouse = pytest.mark.skipif(not tv.available(), reason="tdxview canonical 仓库未迁入")


@needs_warehouse
def test_real_warehouse_day_minutes():
    rows = tv.load_day_minutes("600000", "2026-12-18")
    assert rows is not None and len(rows) == 240
    assert rows[0] == {"t": "09:30", "price": 10.54, "avg": 10.5135, "vol": 15672.0}
    assert rows[-1] == {"t": "14:59", "price": 10.41, "avg": 10.4449, "vol": 66084.0}


@needs_warehouse
def test_real_warehouse_daily_bars_and_singleton():
    svc = tv.get_data_service()
    assert svc is tv.get_data_service()
    h = svc.health()
    # 2026-12-24 起 canonical ingestion 已补齐到 12-24（原 12-18 的 725 天 + 6 个交易日）
    assert h["asOf"] == "2026-12-24"
    assert h["minuteDays"] == 729
    bars = tv.daily_bars("600000", limit=3, adjust="qfq")
    assert bars and len(bars) == 3
    assert bars[-1]["datetime"] == "2026-12-24"
    assert bars[-1]["close"] == 10.81
    assert len(tv.latest_minutes("600000") or []) == 240
