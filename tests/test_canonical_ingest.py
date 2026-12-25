"""canonical ingestion：分钟/日线写入与 schema 对齐（临时仓库副本，2026-12-24）。"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from pathlib import Path
from shutil import copy2

import pandas as pd
import pyarrow.parquet as pq
import pytest

from kagent.data import canonical_ingest as ci
from kagent.data import catalog as tv

pytestmark = pytest.mark.skipif(not tv.available(), reason="tdxview canonical 仓库未迁入")

_REAL = Path("data/warehouse/2026_12_2026_12_parquet")


def _real_root() -> Path:
    r = tv.warehouse_root()
    assert r is not None
    return r


@pytest.fixture()
def tmp_root(tmp_path):
    src = _real_root()
    root = tmp_path / "warehouse"
    files = [
        "md/bar/year=2026/data_0.parquet",
        "md/intraday_minute/trade_date=2026-12-18/data_0.parquet",
        "md/intraday_minute_meta/trade_date=2026-12-18/data_0.parquet",
        "ref/trading_day/data_0.parquet",
        "ops/ingest_run/dataset=quotation.K_Line/data_0.parquet",
    ]
    for rel in files:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        copy2(src / rel, dst)
    return root


def test_ingest_minutes_frame_writes_partition(tmp_root):
    day = "2026-12-25"
    df = pd.DataFrame([
        {"symbol_key": "SH.600000", "time": time(9, 30), "price": 10.0, "vol": 100, "avg": 10.0},
        {"symbol_key": "SH.600000", "time": time(9, 31), "price": 10.1, "vol": 20, "avg": 10.02},
        {"symbol_key": "SZ.000001", "time": time(9, 30), "price": 8.0, "vol": 30, "avg": 8.0},
        {"symbol_key": "SZ.000001", "time": time(9, 31), "price": 8.1, "vol": 40, "avg": 8.05},
    ])
    out = ci.ingest_minutes_frame(day, df, root=tmp_root, run_id="run_test")
    assert out["rows"] == 4 and out["symbols"] == 2
    p = tmp_root / "md" / "intraday_minute" / f"trade_date={day}" / "data_0.parquet"
    t = pq.read_table(p)
    assert t.num_rows == 4
    assert set(t.column("instrument_id").to_pylist()) == {"CN.SH.600000", "CN.SZ.000001"}
    assert t.column("point_index").to_pylist() == [0, 1, 0, 1]
    meta = pq.read_table(tmp_root / "md" / "intraday_minute_meta" / f"trade_date={day}" / "data_0.parquet")
    assert meta.num_rows == 2


def test_ingest_daily_appends_year_file_and_trading_day(tmp_root):
    # 用一个远未到的日期，避免真实仓库已经补到该日时 old_td+3 的断言失效。
    day = "2030-01-02"
    sample = pq.read_table(_real_root() / "md/bar/year=2026/data_0.parquet").slice(0, 1).to_pylist()[0]
    row = dict(sample)
    row.update({
        "instrument_id": "CN.SH.600000", "market_key": "CN.SH",
        "bar_time": __import__("datetime").datetime(2030, 1, 2),
        "trade_date": date(2030, 1, 2), "year": 2030,
        "volume": 12345, "extra": "{}",
    })
    old_td = pq.read_table(tmp_root / "ref/trading_day/data_0.parquet").num_rows
    out = ci.ingest_daily([day], rows_by_day={day: [row]}, root=tmp_root)
    assert out["days"] == {day: 1}
    p = tmp_root / "md" / "bar" / "year=2030" / "data_ingest_20300102.parquet"
    t = pq.read_table(p)
    assert t.num_rows == 1 and t.column("volume").to_pylist() == [12345]
    assert pq.read_table(tmp_root / "ref/trading_day/data_0.parquet").num_rows == old_td + 3


def test_merge_minutes_frame_keeps_existing_symbols(tmp_root):
    """只补 ETF 时必须保留同一天已有的 A 股分钟行（不能整日覆盖）。"""
    day = "2026-12-23"
    old = pd.DataFrame([
        {"symbol_key": "SH.600000", "time": time(9, 30), "price": 10.0, "vol": 100, "avg": 10.0},
        {"symbol_key": "SH.600000", "time": time(9, 31), "price": 10.1, "vol": 20, "avg": 10.02},
    ])
    ci.ingest_minutes_frame(day, old, root=tmp_root, run_id="run_old")
    new = pd.DataFrame([
        {"symbol_key": "SH.510300", "time": time(9, 30), "price": 4.0, "vol": 300, "avg": 4.0},
        {"symbol_key": "SH.510300", "time": time(9, 31), "price": 4.01, "vol": 40, "avg": 4.005},
    ])
    out = ci.merge_minutes_frame(day, new, root=tmp_root, run_id="run_new")
    assert out["rows"] == 4 and out["symbols"] == 2
    t = pq.read_table(tmp_root / "md" / "intraday_minute" / f"trade_date={day}" / "data_0.parquet")
    ids = t.column("instrument_id").to_pylist()
    assert ids.count("CN.SH.600000") == 2 and ids.count("CN.SH.510300") == 2
    assert ci.has_minutes_day(day, tmp_root) is True
    assert ci.has_minutes_day("2026-12-22", tmp_root) is False


def test_fetch_daily_rows_window_covers_60_day_backfill(monkeypatch):
    """60 天回补不能仍只取最近 30 根日线，否则前 30 天永远补不到。"""
    from kagent.data import gateway as gw
    from kagent.data.runtime_ingest import recent_trading_days

    calls: list[int] = []

    class _FakePool:
        def stock_kline(self, *args, **kwargs):
            calls.append(int(kwargs.get("count") or 0))
            return [{"datetime": None}]

    monkeypatch.setattr(gw, "get_pool", lambda name, size=None: _FakePool())
    days = recent_trading_days("2026-12-25", 60)
    ci.fetch_daily_rows(days, codes=["600000"], workers=1)
    assert calls == [65, 65]


def test_ingest_minutes_accepts_arrow_string_symbol_dtype(tmp_root):
    """旧分区经 ArrowStringArray 切片后曾触发 UnicodeDecodeError（2026-10-15 实盘）。"""
    day = "2030-01-03"
    df = pd.DataFrame({
        "symbol_key": pd.Series(["SH.600000"], dtype="string[pyarrow]"),
        "time": ["09:30"],
        "price": [10.0],
        "vol": [100],
        "avg": [10.0],
    })
    out = ci.ingest_minutes_frame(day, df, root=tmp_root)
    assert out["rows"] == 1 and out["symbols"] == 1


def test_dec_vals_skips_bad_values_instead_of_crashing():
    """上游偶发空串/NaN 应写 NULL，不应让整日分钟落库失败（12-17 实盘）。"""
    a = ci._dec_vals([" ", None, float("nan"), 1.234567], 20, 6)
    assert a.to_pylist() == [None, None, None, Decimal("1.234567")]


def test_ingest_daily_merge_preserves_other_instruments(tmp_root):
    """只补 ETF 日线时，不能把同日已有的 A 股 data_ingest_* 文件覆盖成 ETF-only。"""
    day = "2026-12-25"
    sample = pq.read_table(_real_root() / "md/bar/year=2026/data_0.parquet").slice(0, 1).to_pylist()[0]

    def row(instrument: str, market_key: str) -> dict:
        r = dict(sample)
        r.update({
            "instrument_id": instrument, "market_key": market_key,
            "bar_time": __import__("datetime").datetime(2026, 12, 25),
            "trade_date": date(2026, 12, 25), "year": 2026, "extra": "{}",
        })
        return r

    ci.ingest_daily([day], rows_by_day={day: [row("CN.SH.600000", "CN.SH")]}, root=tmp_root)
    out = ci.ingest_daily(
        [day], rows_by_day={day: [row("CN.SH.510300", "CN.SH")]}, root=tmp_root, merge=True,
    )
    p = tmp_root / "md" / "bar" / "year=2026" / "data_ingest_20261225.parquet"
    ids = set(pq.read_table(p).column("instrument_id").to_pylist())
    assert ids == {"CN.SH.600000", "CN.SH.510300"}
    assert out["days"][day] == 2
