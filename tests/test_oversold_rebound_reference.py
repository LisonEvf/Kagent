"""超跌反弹参考标准：只观察，不进入决策链。"""
from __future__ import annotations

from types import SimpleNamespace

from kagent.analysis.oversold_rebound import (
    build_oversold_rebound_reference,
    close_position,
    is_oversold_rebound_bar,
)
from kagent.live.market_read import build_market_read
from kagent.rules.thresholds import reset_threshold_config, upsert_threshold_config
from kagent.strategy import backtest


def _row(code="600001", name="普通股", chg=0.0, chg_20d=-5.0,
         close=10.0, open_=9.9, high=10.2, low=9.8):
    return {
        "code": code, "name": name, "chg": chg,
        "chg_5d": -2.0, "chg_20d": chg_20d,
        "close": close, "open": open_, "high": high, "low": low,
        "amount_yi": 5.0, "vol_ratio": 1.2,
        "is_st": False, "is_bj": False, "is_new_listing": False,
    }


def _rows(n=120):
    # 补足可评估样本；这些普通样本没有超跌。
    return [_row(code=f"60{i:04d}", chg_20d=2.0) for i in range(n)]


def test_reference_counts_oversold_and_rebound_without_being_a_decision():
    snap = {"_rows": _rows() + [
        _row(code="600901", chg=4.0, chg_20d=-25.0,
             close=10.4, open_=10.1, high=10.5, low=9.9),
        _row(code="600902", chg=-1.0, chg_20d=-30.0,
             close=9.8, open_=9.9, high=10.0, low=9.6),
        _row(code="600903", name="ST超跌", chg=4.0, chg_20d=-40.0,
             close=10.4, open_=10.1, high=10.5, low=9.9),
        _row(code="600904", chg=4.0, chg_20d=None,
             close=10.4, open_=10.1, high=10.5, low=9.9),
    ]}
    snap["_rows"][-2]["is_st"] = True

    out = build_oversold_rebound_reference(snap, min_universe=100)
    assert out["available"] is True
    assert out["state"] == "rebound"
    assert out["reference_only"] is True
    assert out["is_decision"] is False
    assert out["influences_score"] is False
    assert out["counts"]["oversold"] == 2       # ST 被排除，剩下的两只都超跌
    assert out["counts"]["positive"] == 1
    assert out["counts"]["rebound"] == 1
    assert out["counts"]["missing_chg_20d"] == 1  # 缺字段不补 0，也不算没超跌
    assert out["items"][0]["code"] == "600901"
    assert out["items"][0]["close_pos"] == 0.8333
    assert "不进入" in out["caveats"][1]


def test_missing_rows_is_unknown_not_zero_oversold():
    out = build_oversold_rebound_reference({"as_of": "2026-12-17"})
    assert out["available"] is False
    assert out["state"] == "unknown"
    assert out["missing"] == ["snapshot._rows"]
    assert out["counts"] == {}
    assert out["reference_only"] is True

    short = build_oversold_rebound_reference({"_rows": _rows(10)}, min_universe=100)
    assert short["available"] is False
    assert short["state"] == "unknown"
    assert short["missing"]


def test_no_oversold_is_none_not_unknown():
    out = build_oversold_rebound_reference({"_rows": _rows(100)})
    assert out["available"] is True
    assert out["state"] == "none"
    assert out["counts"]["oversold"] == 0
    assert out["missing"] == []


def test_market_read_exposes_reference_without_changing_four_dimensions():
    out = build_market_read({"_rows": _rows()})
    assert set(out["dimensions"]) == {"breadth", "sentiment", "liquidity", "mainline_style"}
    assert out["no_composite_score"] is True
    assert out["decision_entry"] == "playbook"
    ref = out["reference_only"]["oversold_rebound"]
    assert ref["reference_only"] is True
    assert ref["state"] == "none"


def test_reference_thresholds_come_from_threshold_config():
    snap = {"_rows": _rows() + [
        _row(code="600905", chg=4.0, chg_20d=-25.0,
             close=10.4, open_=10.1, high=10.5, low=9.9),
    ]}
    try:
        upsert_threshold_config("market_read.oversold_rebound.chg_20d_max", -30.0)
        out = build_market_read(snap)["reference_only"]["oversold_rebound"]
        assert out["thresholds"]["chg_20d_max"] == -30.0
        assert out["counts"]["oversold"] == 0
    finally:
        reset_threshold_config()


def test_historical_bar_matcher_uses_same_definition():
    bars = [{"d": f"2026-01-{i + 1:02d}", "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0}
            for i in range(20)]
    bars.append({"d": "2026-02-01", "o": 7.6, "h": 8.0, "l": 7.5, "c": 7.9})
    bars[-2]["c"] = 7.5
    assert is_oversold_rebound_bar(bars, 20) is True
    bad = [dict(b) for b in bars]
    bad[20]["c"] = 7.55
    assert is_oversold_rebound_bar(bad, 20) is False
    assert close_position(8.0, 7.5, 7.9) == 0.8


def test_backtest_adds_reference_benchmark_only():
    def bars(closes):
        out = []
        for i, c in enumerate(closes):
            out.append({"d": f"2026-01-{i + 1:02d}", "o": c * 0.99, "h": c * 1.02,
                        "l": c * 0.98, "c": c, "v": 1e6, "amount": 1e7})
        return out

    # 20 日后：从 10 跌到 7.5，再收 7.9（+5.3%，收阳收在高位）→ 命中参考组。
    a = bars([10.0] * 20 + [7.5, 7.9, 8.1])
    b = bars([10.0] * 22 + [10.1])
    a[21]["o"], a[21]["h"], a[21]["l"] = 7.6, 8.0, 7.5
    ds = SimpleNamespace(klines={"600001": a, "600002": b},
                         names={"600001": "普通股", "600002": "普通股"})
    date = a[21]["d"]
    days = [{"date": date, "plans": [], "bars": {}, "limit_up_pool": []}]
    benches = backtest.build_benchmarks(days, ds)
    assert set(benches) >= {"plan_equal", "pool_equal", "market_equal",
                            "oversold_rebound_equal"}
    ref = benches["oversold_rebound_equal"]
    assert list(ref[date]) == ["600001"]
    assert ref[date]["600001"] == round((8.1 / 7.9 - 1) * 100, 4)
    # 参考组只是基准，不会写成计划或信号。
    assert all(not d.get("plans") and not d.get("signals") for d in days)
