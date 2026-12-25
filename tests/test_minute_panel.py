from __future__ import annotations

import numpy as np
import pandas as pd

from kagent.analysis.minute_panel import normalize_minute_frame


def _frame():
    return pd.DataFrame([
        {
            "instrument_id": "CN.SH.600000", "trade_date": "2026-12-25",
            "minute_at": "2026-12-25 09:31:00", "last_price": 10.5, "avg_price": 10.4,
            "volume": 10.0, "volume_unit": "LOT", "volume_multiplier": 100,
            "time_inferred": True, "quality": "OK",
        },
        {
            "instrument_id": "CN.SH.600000", "trade_date": "2026-12-24",
            "minute_at": "2026-12-24 09:31:00", "last_price": 10.0, "avg_price": 10.0,
            "volume": 20.0, "volume_unit": "LOT", "volume_multiplier": 100,
            "time_inferred": True, "quality": "PARTIAL",
        },
    ])


def test_minute_frame_is_ok_only_and_has_both_units():
    out = normalize_minute_frame(_frame())
    assert len(out) == 1
    assert out.iloc[0]["quality"] == "OK"
    assert out.iloc[0]["volume_lots"] == 10.0
    assert out.iloc[0]["volume_shares"] == 1000.0
    # no silent 0 for a malformed multiplier
    bad = _frame()
    bad.loc[0, "volume_multiplier"] = np.nan
    out_bad = normalize_minute_frame(bad)
    assert np.isnan(out_bad.iloc[0]["volume_shares"])


def test_minute_frame_quality_none_is_explicit_audit_mode():
    out = normalize_minute_frame(_frame(), quality=None)
    assert set(out["quality"]) == {"OK", "PARTIAL"}
    assert len(out) == 2


def test_minute_frame_unknown_unit_does_not_assume_lots():
    f = _frame()
    f.loc[0, "volume_unit"] = "UNKNOWN"
    out = normalize_minute_frame(f)
    assert np.isnan(out.iloc[0]["volume_shares"])


def test_zero_price_rows_are_not_researchable():
    """质量 OK 但全天 0 价的停牌/未上市 ETF 行必须剔除。"""
    f = _frame()
    zero = f.iloc[[0]].copy()
    zero["instrument_id"] = "CN.SH.512440"
    zero["last_price"] = 0.0
    zero["avg_price"] = 0.0
    zero["volume"] = 0.0
    out = normalize_minute_frame(pd.concat([f, zero], ignore_index=True))
    assert "CN.SH.512440" not in set(out["instrument_id"])
    assert (out["price"] > 0).all()
