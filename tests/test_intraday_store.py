"""分钟日数据统一读入口：canonical DataService 优先 + legacy 显式回退（2026-12-24）。"""

from __future__ import annotations

from datetime import time

import pandas as pd
import pytest

from kagent.data import intraday_store as st
from kagent.data import tdxview_bridge as tv


needs_warehouse = pytest.mark.skipif(not tv.available(), reason="tdxview canonical 仓库未迁入")


def test_legacy_mode_reads_only_temp_dir(tmp_path, monkeypatch):
    day = "2099-01-02"
    pd.DataFrame([
        {"symbol_key": "SH.600000", "time": time(9, 30), "price": 9.9, "vol": 10, "avg": 9.9},
        {"symbol_key": "SZ.000001", "time": time(9, 30), "price": 8.8, "vol": 20, "avg": 8.8},
    ]).to_parquet(tmp_path / f"{day}.parquet")
    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path))
    st.reset_cache()
    assert st.available_days() == [day]
    rows = st.load_day_rows(day)
    assert len(rows) == 2 and rows[0]["symbol_key"] == "SH.600000"
    df = st.load_symbol_day_frame("600000", day)
    assert len(df) == 1 and float(df["price"].iloc[0]) == 9.9
    assert st.day_symbol_count(day) == 2
    assert st.load_day_rows("2099-01-03") is None
    st.reset_cache()


@needs_warehouse
def test_canonical_day_reads_after_ingestion():
    st.reset_cache()
    days = st.available_days()
    assert days[0] == "2023-12-21" and days[-1] == "2026-12-24"
    assert "2026-12-24" in days
    assert st.day_symbol_count("2026-12-18") == 5583
    df = st.load_symbol_day_frame("600000", "2026-12-21")
    assert df is not None and len(df) == 240
    first = df.iloc[0].to_dict()
    assert first["symbol_key"] == "SH.600000"
    assert float(first["price"]) == 10.42
    assert float(first["avg"]) == 10.400361
    assert st.day_amount_curve("2026-12-18")[0][0] == "09:30"


@needs_warehouse
def test_canonical_symbol_day_matches_bridge():
    rows = st.load_day_rows("2026-12-24", columns=["symbol_key", "time", "price", "vol", "avg"])
    assert rows and len(rows) > 1_000_000
    via_bridge = tv.load_day_minutes("600000", "2026-12-24")
    assert via_bridge and len(via_bridge) == 240

