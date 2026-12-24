"""canonical ingestion：分钟/日线写入与 schema 对齐（临时仓库副本，2026-12-24）。"""

from __future__ import annotations

from datetime import date
from datetime import time
from pathlib import Path
from shutil import copy2

import pyarrow.parquet as pq
import pandas as pd
import pytest

from kagent.data import tdxview_bridge as tv
from kagent.data import canonical_ingest as ci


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
    day = "2026-12-25"
    sample = pq.read_table(_real_root() / "md/bar/year=2026/data_0.parquet").slice(0, 1).to_pylist()[0]
    row = dict(sample)
    row.update({
        "instrument_id": "CN.SH.600000", "market_key": "CN.SH",
        "bar_time": __import__("datetime").datetime(2026, 12, 25),
        "trade_date": date(2026, 12, 25), "year": 2026,
        "volume": 12345, "extra": "{}",
    })
    old_td = pq.read_table(tmp_root / "ref/trading_day/data_0.parquet").num_rows
    out = ci.ingest_daily([day], rows_by_day={day: [row]}, root=tmp_root)
    assert out["days"] == {day: 1}
    p = tmp_root / "md" / "bar" / "year=2026" / "data_ingest_20261225.parquet"
    t = pq.read_table(p)
    assert t.num_rows == 1 and t.column("volume").to_pylist() == [12345]
    assert pq.read_table(tmp_root / "ref/trading_day/data_0.parquet").num_rows == old_td + 3

