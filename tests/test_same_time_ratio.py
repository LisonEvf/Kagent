"""同时点量能比：前5日同一 HH:MM 累计成交额 vs 今日当前累计。"""

from __future__ import annotations

from datetime import datetime, time

import pandas as pd
import pytest

from kagent.live import same_time


def _write_day(path, rows):
    pd.DataFrame(rows).to_parquet(path, index=False)


def _seed(tmp_path, days=5, *, include_0930=True):
    for i in range(days):
        d = f"2026-12-{16 + i:02d}"
        rows = [{"time": time(10, 0), "price": 10.0, "vol": 200_000}]
        if include_0930:
            rows.insert(0, {"time": time(9, 30), "price": 10.0, "vol": 100_000})
        _write_day(tmp_path / f"{d}.parquet", rows)


def test_same_time_ratio_contracting_and_expanding(tmp_path):
    _seed(tmp_path)
    same_time.reset_cache()
    # 每天 09:30=1亿, 10:00=2亿 → 10:00 累计 3亿
    out = same_time.compute(
        "2026-12-23", 2.4, now=datetime(2026, 12, 23, 10, 0),
        intraday_dir=tmp_path,
    )
    assert out["available"] is True
    assert out["ratio"] == pytest.approx(0.8)
    assert out["state"] == "CONTRACTING"
    assert out["avg_same_time_yi"] == 3.0
    assert out["prior_days"] == 5
    assert out["days"] == [f"2026-12-{16 + i:02d}" for i in range(5)]

    out2 = same_time.compute(
        "2026-12-23", 3.6, now=datetime(2026, 12, 23, 10, 0),
        intraday_dir=tmp_path,
    )
    assert out2["ratio"] == pytest.approx(1.2)
    assert out2["state"] == "EXPANDING"


def test_same_time_ratio_needs_enough_history(tmp_path):
    _seed(tmp_path, days=2)
    same_time.reset_cache()
    out = same_time.compute(
        "2026-12-23", 3.0, now=datetime(2026, 12, 23, 10, 0),
        intraday_dir=tmp_path,
    )
    assert out["available"] is False
    assert "不足" in out["reason"]
    assert out["ratio"] is None


def test_same_time_ratio_unavailable_preopen_or_wrong_date(tmp_path):
    _seed(tmp_path)
    pre = same_time.compute(
        "2026-12-23", 3.0, now=datetime(2026, 12, 23, 9, 20),
        intraday_dir=tmp_path,
    )
    assert pre["available"] is False and "09:30" in pre["reason"]
    wrong = same_time.compute(
        "2026-12-22", 3.0, now=datetime(2026, 12, 23, 10, 0),
        intraday_dir=tmp_path,
    )
    assert wrong["available"] is False and "不一致" in wrong["reason"]
    zero = same_time.compute(
        "2026-12-23", 0, now=datetime(2026, 12, 23, 10, 0),
        intraday_dir=tmp_path,
    )
    assert zero["available"] is False


def test_intraday_same_time_state_is_used_by_market_read():
    from kagent.live.market_read import build_market_read

    snap = {
        "as_of": "2026-12-23",
        "_intraday_partial": True,
        "breadth": {"n": 5500, "up": 2500, "down": 2500, "up_ratio": 0.45,
                    "limit_up": 20, "limit_down": 10, "fail_rate": 0.2},
        "liquidity": {
            "amount_yi": 2405.0, "ratio": 0.8, "state": "CONTRACTING",
            "ratio_basis": "same_time_intraday", "ratio_full_day": 0.17,
            "ratio_same_time": 0.8,
            "ratio_same_time_meta": {"prior_days": 5, "minute": "10:00"},
        },
    }
    out = build_market_read(snap)
    liq = out["dimensions"]["liquidity"]
    assert liq["state"] == "contracting"
    assert liq["facts"]["ratio_basis"] == "same_time"
    assert liq["facts"]["ratio_same_time"] == 0.8
    assert "同时点" in liq["note"] and "不是全天同比" in liq["note"]


def test_liquidity_card_uses_same_time_state_not_static_ratio():
    from tests.test_live_v2 import make_snapshot
    from kagent.live.judgements import build_judgements

    snap = make_snapshot()
    snap["_intraday_partial"] = True
    snap["liquidity"] = {
        "amount_yi": 2405.0, "ratio": 0.93, "state": "NEUTRAL", "main_net_yi": 0.0,
        "ratio_basis": "same_time_intraday", "ratio_full_day": 0.17,
        "ratio_same_time": 0.93,
        "ratio_same_time_meta": {"prior_days": 5, "minute": "10:00"},
    }
    cards = build_judgements(snap)
    j3 = next(c for c in cards if c["id"].endswith("-03"))
    assert "量能持平（0.93x）" in j3["title"]
    assert "待归一" not in j3["title"] and "收缩" not in j3["title"]
    assert j3["stance"] == "OBSERVE", "中性带 0.85–1.15 文案写无方向，stance 不能是 DEFEND"
    assert "同时点" in j3["claim"] and "五日均值" not in j3["claim"]
    assert "前一日全天" in j3["why"]["text"]
    assert "同时点量能比" == j3["metrics"][1]["label"]
