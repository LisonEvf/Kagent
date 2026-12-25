"""canonical catalog：历史分时/日线映射与 api_iv_chart 接入。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from kagent.data import api as market_data
from kagent.data import catalog as tv
from kagent.live import api_iv_chart as chart

ROOT = Path(__file__).resolve().parents[1]


def test_schema_catalog_covers_57_tables_and_minute_meta():
    with (ROOT / "schema" / "warehouse_tables.csv").open(encoding="utf-8-sig") as fh:
        rows = {r["table"]: r for r in csv.DictReader(fh)}
    with (ROOT / "schema" / "warehouse_fields.csv").open(encoding="utf-8-sig") as fh:
        fields = list(csv.DictReader(fh))
    assert len(rows) == 57
    assert rows["md.intraday_minute_meta"]["fields"] == "12"
    assert rows["md.intraday_minute_meta"]["status"] == "landed"
    assert len(fields) == 1051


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
    monkeypatch.setattr(market_data, "load_day_minutes",
                        lambda code, day: calls.append((code, day)) or rows)
    got, q, src = chart._load_history("600000", "2026-12-18")
    assert got == rows and q == "ok"
    assert src == "tdxview:md.intraday_minute"
    assert calls == [("600000", "2026-12-18")]


def test_load_history_tdxview_failure_falls_back(monkeypatch):
    def boom(code, day):
        raise RuntimeError("duckdb down")

    monkeypatch.setattr(market_data, "load_day_minutes", boom)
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
    # 2026-12-25 晚 canonical 已补齐到 12-25（729 天 + 12-25 一天）
    assert h["asOf"] == "2026-12-25"
    assert h["minuteDays"] == 730
    bars = tv.daily_bars("600000", limit=3, adjust="qfq")
    assert bars and len(bars) == 3
    assert bars[-1]["datetime"] == "2026-12-25"
    assert bars[-1]["close"] == 10.9
    assert len(tv.latest_minutes("600000") or []) == 240
