from __future__ import annotations

import pandas as pd
import pytest

from kagent.analysis.forward_eval import (
    BASELINE_NAMES,
    build_baseline_masks,
    compare_state_accuracy_and_return,
    evaluate_baselines,
    moving_block_bootstrap_ci,
    walk_forward_windows,
)
from kagent.analysis.forward_returns import (
    DEFAULT_ROUNDTRIP_COST_PCT,
    add_forward_labels,
    is_a_share_symbol,
)


def _dates(n=8):
    return pd.bdate_range("2026-01-05", periods=n)


def test_forward_labels_numeric_has_cost_and_mdd():
    dates = _dates(7)
    close = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 10.0, 11.0], index=dates)
    df = pd.DataFrame({
        "instrument_id": "CN.SH.600000",
        "trade_date": dates,
        "close": close.to_numpy(),
    })
    out = add_forward_labels(df)
    row = out.iloc[0]
    assert row["fwd_entry_date"] == dates[1].strftime("%Y-%m-%d")
    assert row["fwd_exit_1d_date"] == dates[2].strftime("%Y-%m-%d")
    assert row["fwd_ret_1d_pct"] == pytest.approx((12.0 / 11.0 - 1) * 100, abs=1e-9)
    assert row["fwd_net_ret_1d_pct"] == pytest.approx(
        row["fwd_ret_1d_pct"] - DEFAULT_ROUNDTRIP_COST_PCT, abs=1e-9
    )
    assert row["fwd_ret_3d_pct"] == pytest.approx((14.0 / 11.0 - 1) * 100, abs=1e-9)
    assert row["fwd_ret_5d_pct"] == pytest.approx(0.0, abs=1e-9)
    assert row["fwd_mdd_1d_pct"] == pytest.approx(0.0, abs=1e-9)
    assert row["fwd_mdd_3d_pct"] == pytest.approx(0.0, abs=1e-9)
    assert row["fwd_mdd_5d_pct"] == pytest.approx((10.0 / 14.0 - 1) * 100, abs=1e-9)
    # 到期不存在：不是 0
    assert pd.isna(out.iloc[-1]["fwd_ret_1d_pct"])
    assert pd.isna(out.iloc[-1]["fwd_exit_1d_date"])


def test_forward_labels_use_market_calendar_not_row_shift():
    dates = _dates(5)
    df = pd.DataFrame({
        "instrument_id": "CN.SZ.000001",
        "trade_date": [dates[0], dates[1], dates[3], dates[4]],
        "close": [10.0, 11.0, 12.0, 13.0],
    })
    out = add_forward_labels(df, calendar=dates, horizons=(1,))
    first = out.iloc[0]
    # d2 没有 bar：不能把 d3 的 bar 拉到 exit 日期；也不能跳过 d2
    assert pd.isna(first["fwd_ret_1d_pct"])
    assert pd.isna(first["fwd_mdd_1d_pct"])
    # d1 -> d3 是 2 日，不是 1 日
    assert pd.isna(out.iloc[1]["fwd_ret_1d_pct"])


def test_forward_mdd_missing_intermediate_is_none_but_return_may_exist():
    dates = _dates(6)
    df = pd.DataFrame({
        "instrument_id": "CN.SZ.000002",
        "trade_date": [dates[0], dates[1], dates[3], dates[4], dates[5]],
        "close": [10.0, 11.0, 12.0, 13.0, 14.0],
    })
    out = add_forward_labels(df, calendar=dates, horizons=(2,))
    row = out.iloc[0]  # entry d1=11, exit d3=12; d2 缺 close
    assert row["fwd_ret_2d_pct"] == pytest.approx((12.0 / 11.0 - 1) * 100, abs=1e-9)
    assert pd.isna(row["fwd_mdd_2d_pct"])


def test_forward_labels_do_not_mutate_and_zero_cost_matches_gross():
    dates = _dates(5)
    df = pd.DataFrame({
        "instrument_id": "CN.SH.600000",
        "trade_date": dates,
        "close": [10.0, 11.0, 9.0, 12.0, 13.0],
        "keep": [1, 2, 3, 4, 5],
    })
    before = df.copy()
    out = add_forward_labels(df, horizons=(1,), roundtrip_cost_pct=0)
    assert df.equals(before)
    assert out["fwd_net_ret_1d_pct"].iloc[0] == pytest.approx(out["fwd_ret_1d_pct"].iloc[0])


def test_forward_labels_reject_duplicate_rows():
    d = _dates(2)[0]
    df = pd.DataFrame({
        "instrument_id": ["CN.SH.600000", "CN.SH.600000"],
        "trade_date": [d, d],
        "close": [10.0, 10.1],
    })
    with pytest.raises(ValueError, match="重复"):
        add_forward_labels(df)


def test_a_share_prefix_gate():
    assert is_a_share_symbol("CN.SH.600519")
    assert is_a_share_symbol("CN.SZ.300750")
    assert is_a_share_symbol("CN.BJ.920001")
    assert not is_a_share_symbol("CN.SH.510300")   # ETF
    assert not is_a_share_symbol("CN.SH.000001")   # index
    assert not is_a_share_symbol("CN.SZ.159915")   # ETF


def _panel():
    """30 dates, 6 stocks, enough history for masks and 1/3/5 labels."""
    dates = _dates(32)
    symbols = [f"CN.SZ.30000{i}" for i in range(6)]
    # varied, monotone-ish paths; last 6 dates leave 5d labels unavailable
    data = []
    for j, sym in enumerate(symbols):
        base = 10.0 + j
        for i, d in enumerate(dates):
            close = base + 0.03 * i + (0.4 if (i + j) % 5 == 0 else 0.0)
            data.append({"instrument_id": sym, "trade_date": d, "close": close, "amount": 1e8 + j})
    return pd.DataFrame(data)


def test_baseline_masks_are_same_universe_and_do_not_use_future_values():
    df = _panel()
    dates = _dates(32)
    close = df.pivot(index="trade_date", columns="instrument_id", values="close").reindex(dates)
    amount = df.pivot(index="trade_date", columns="instrument_id", values="amount").reindex(dates)
    masks = build_baseline_masks(close, amount, pick_n=3, min_history=5, seed=7)
    assert set(masks) == set(BASELINE_NAMES)
    assert masks["equal_weight"].equals(masks["equal_weight"])
    for name in ("random", "momentum_20", "fixed_trend_mom20"):
        assert (masks[name].sum(axis=1) <= masks["equal_weight"].sum(axis=1)).all()
    # 改变 t 之后的未来价格：t 及之前的 mask 必须不变
    t = 20
    close2 = close.copy()
    close2.iloc[t + 1:] *= 3.0
    masks2 = build_baseline_masks(close2, amount, pick_n=3, min_history=5, seed=7)
    for name in BASELINE_NAMES:
        assert masks[name].iloc[: t + 1].equals(masks2[name].iloc[: t + 1])
    # seed 相同 / 不同
    masks_same = build_baseline_masks(close, amount, pick_n=3, min_history=5, seed=7)
    masks_other = build_baseline_masks(close, amount, pick_n=3, min_history=5, seed=8)
    assert masks["random"].equals(masks_same["random"])
    assert not masks["random"].equals(masks_other["random"])


def test_block_bootstrap_and_walk_forward():
    ci = moving_block_bootstrap_ci([1, 2, 3, 4, 5], block_days=2, reps=200, seed=1)
    assert ci["n_days"] == 5 and ci["block_days"] == 2
    assert ci["ci_low"] <= ci["mean"] <= ci["ci_high"]
    empty = moving_block_bootstrap_ci([], reps=10)
    assert empty["mean"] is None and empty["ci_low"] is None
    w = walk_forward_windows(_dates(10), test_days=4, step_days=4, min_days=2)
    assert len(w) == 3
    assert [x["n_days"] for x in w] == [4, 4, 2]
    assert w[0]["start"] == _dates(10)[0].strftime("%Y-%m-%d")


def test_evaluate_baselines_small_panel_contract():
    df = _panel()
    report = evaluate_baselines(
        df, start=_dates(32)[8].strftime("%Y-%m-%d"),
        end=_dates(32)[24].strftime("%Y-%m-%d"),
        pick_n=3, min_history=5, test_days=5, step_days=5, min_days=2,
        bootstrap_reps=50, block_days=2,
    )
    assert report["meta"]["label"]["horizons"] == [1, 3, 5]
    assert len(report["summary"]) == 12
    for s in report["summary"]:
        assert s["n_days"] > 0
        assert s["n_selected"] > 0 and s["n_valid"] > 0
        if s["baseline"] == "equal_weight":
            assert s["excess_vs_equal_weight_net_pct"] == 0.0
        else:
            assert s["excess_vs_equal_weight_net_pct"] is not None
        assert s["net_ci95"] and len(s["net_ci95"]) == 2
    assert report["walk_forward"]["1"]
    assert report["meta"]["evaluation"]["end"] == _dates(32)[24].strftime("%Y-%m-%d")


def test_state_accuracy_and_returns_are_reported_separately():
    out = compare_state_accuracy_and_return([
        {"state_correct": True, "net_return_pct": 2.0},
        {"state_correct": True, "net_return_pct": -1.0},
        {"state_correct": False, "net_return_pct": 5.0},
    ])
    assert out["n"] == 3
    assert out["state_accuracy"] == pytest.approx(2 / 3, abs=1e-4)
    assert out["mean_return_pct"] == pytest.approx(2.0, abs=1e-4)
    assert out["mean_return_when_state_correct"] == pytest.approx(0.5, abs=1e-4)
    assert out["mean_return_when_state_wrong"] == pytest.approx(5.0, abs=1e-4)
