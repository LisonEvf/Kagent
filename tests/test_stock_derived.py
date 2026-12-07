"""派生分析计算测试（v2：缠论 / 均线突破 / 资金模式 / 信号）。

这些模块的价值在于**给 LLM 提供可推理的素材**，所以测试重点是
「算错了会不会误导模型」——每个几何判定都要有明确的正反用例。
"""

from __future__ import annotations

import pytest

from kagent.live.stock_chan import (
    analyze_chan,
    detect_divergence,
    find_fractals,
    find_pivots,
    find_strokes,
    locate_buy_sell_point,
    macd,
    merge_bars,
)
from kagent.live.stock_ma import (
    analyze_ma,
    detect_breakout,
    ma_states,
    moving_average,
)


# ---------------------------------------------------------------- 工具


def bars_from(closes: list[float], vols: list[float] | None = None) -> list[dict]:
    """由收盘价序列构造 OHLC（每根有实体与上下影线，开盘=前收）。"""
    vols = vols or [1e6] * len(closes)
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append({"d": f"2026-01-{i + 1:03d}", "o": o,
                    "h": max(o, c) * 1.005, "l": min(o, c) * 0.995,
                    "c": c, "v": vols[i]})
    return out


# ---------------------------------------------------------------- 缠论：包含处理


def test_merge_handles_containment_upward():
    """向上趋势中被包含的 K，取高（high 取 max，low 取 max）。"""
    bars = [{"d": "d0", "h": 11.0, "l": 10.0, "c": 10.5},
            {"d": "d1", "h": 10.8, "l": 10.2, "c": 10.5}]     # 被 d0 包含
    merged = merge_bars(bars)
    assert len(merged) == 1
    assert merged[0].high >= 11.0 - 1e-9


def test_merge_monotonic_keeps_all():
    bars = [{"d": f"d{i}", "h": 10 + i, "l": 9 + i, "c": 9.5 + i} for i in range(10)]
    assert len(merge_bars(bars)) == 10


# ---------------------------------------------------------------- 缠论：分型


def test_fractal_detects_bottom_and_top():
    # 下跌 -> 底 -> 上涨 -> 顶
    closes = [100 - i for i in range(10)] + [91 + i for i in range(1, 15)]
    merged = merge_bars(bars_from(closes))
    fs = find_fractals(merged)
    assert any(f.kind == "bottom" for f in fs), "V 形必须识别出底分型"


def test_fractal_none_on_monotonic():
    """单调行情没有拐点，不该编出分型。"""
    merged = merge_bars(bars_from([100 + i for i in range(20)]))
    assert find_fractals(merged) == []


# ---------------------------------------------------------------- 缠论：笔与中枢


def _wave_bars() -> list[dict]:
    """多拐点数据：下跌→反弹→再跌→涨→回调→涨。"""
    prices: list[float] = []
    p = 120.0
    for step, n in [(-1.0, 10), (1.2, 7), (-1.6, 9), (1.8, 8),
                    (-0.8, 5), (2.0, 12), (-1.4, 6), (1.5, 10)]:
        for _ in range(n):
            p += step
            prices.append(round(p, 2))
    return bars_from(prices)


def test_strokes_alternate_direction():
    merged = merge_bars(_wave_bars())
    strokes = find_strokes(find_fractals(merged))
    assert len(strokes) >= 3
    for a, b in zip(strokes, strokes[1:]):
        assert a.direction != b.direction, "相邻笔方向必须相反"


def test_pivot_needs_three_overlapping_strokes():
    merged = merge_bars(_wave_bars())
    strokes = find_strokes(find_fractals(merged))
    pivots = find_pivots(strokes)
    for p in pivots:
        assert p.high > p.low, "中枢上沿必须高于下沿"
        assert p.strokes == 3


def test_pivot_position():
    merged = merge_bars(_wave_bars())
    strokes = find_strokes(find_fractals(merged))
    pivots = find_pivots(strokes)
    if pivots:
        p = pivots[0]
        assert p.position(p.high + 1) == "above"
        assert p.position(p.low - 1) == "below"
        assert p.position((p.high + p.low) / 2) == "inside"


# ---------------------------------------------------------------- 缠论：MACD 与背驰


def test_macd_shapes():
    dif, dea, hist = macd([100 + i * 0.5 for i in range(60)])
    assert len(dif) == len(dea) == len(hist) == 60
    # 持续上涨 → DIF 为正
    assert dif[-1] > 0


def test_macd_short_series_is_empty():
    """数据不足时返回空，绝不补零凑数。"""
    assert macd([1.0, 2.0, 3.0]) == ([], [], [])


def test_no_divergence_on_single_stroke():
    merged = merge_bars(bars_from([100 + i for i in range(30)]))
    strokes = find_strokes(find_fractals(merged))
    _, _, hist = macd([b["c"] for b in bars_from([100 + i for i in range(30)])])
    d = detect_divergence(strokes, hist, [100 + i for i in range(30)])
    assert d.kind == "none"


# ---------------------------------------------------------------- 缠论：汇总


def test_analyze_chan_shape():
    r = analyze_chan(_wave_bars())
    d = r.to_dict()
    for key in ("merged_bars", "fractals", "strokes", "pivots",
                "divergence", "point", "trend", "level"):
        assert key in d
    assert r.level == "daily_simplified"
    assert r.merged_bars > 0


def test_analyze_chan_empty_is_safe():
    r = analyze_chan([])
    assert r.strokes == [] and r.pivots == []


def test_buy_sell_point_labels_are_known():
    r = analyze_chan(_wave_bars())
    assert r.point in ("B1", "B2", "B3", "S1", "S2", "S3", "none")


# ---------------------------------------------------------------- 均线


def test_moving_average_requires_enough_bars():
    """数据不足返回 None —— 绝不缩短窗口凑一条均线出来。"""
    assert moving_average([1.0] * 10, 55) is None
    assert moving_average([1.0] * 55, 55) == pytest.approx(1.0)


def test_ma_states_reports_missing_reason():
    states, missing = ma_states(bars_from([10 + i * 0.1 for i in range(30)]))
    assert states == []
    assert 55 in missing and 233 in missing
    assert "需 55 根" in missing[55]


def test_ma_states_full_data():
    states, missing = ma_states(bars_from([10 + i * 0.1 for i in range(250)]))
    assert {s.period for s in states} == {55, 233}
    assert missing == {}
    assert all(s.side == "above" for s in states)   # 持续上涨应全在均线上方


# ---------------------------------------------------------------- ABCD 突破


def test_breakout_A_volume_break():
    """长期在均线下方，今天放量上穿 → A 型，3 星。"""
    closes = [100.0] * 40 + [92.0] * 25 + [101.0]
    vols = [1e6] * 65 + [3e6]
    b = detect_breakout(bars_from(closes, vols), 20, lookback=40)
    assert b is not None and b.kind == "A"
    assert b.stars == 3


def test_breakout_A_weak_volume_lower_stars():
    closes = [100.0] * 40 + [92.0] * 25 + [101.0]
    b = detect_breakout(bars_from(closes), 20, lookback=40)
    assert b is not None and b.kind == "A" and b.stars == 2


def test_breakout_C_short_break_then_recover():
    """短暂跌破几根后收回 → C 型（回踩确认），比 A 强。"""
    closes = [100.0] * 40 + [94.0] * 6 + [100.0]
    b = detect_breakout(bars_from(closes), 20, lookback=40)
    assert b is not None and b.kind == "C"
    assert b.stars >= 3


def test_breakout_D_hold_and_pull_away():
    """一直守在均线上、贴近不破后拉开 → D 型（最强，5 星）。"""
    closes = [100.0] * 60
    ma = moving_average(closes, 20)
    closes[-6:] = [ma * 1.003] * 3 + [ma * 1.004] * 2 + [ma * 1.05]
    b = detect_breakout(bars_from(closes), 20, lookback=40)
    assert b is not None and b.kind == "D"
    assert b.stars == 5


def test_breakout_none_on_downtrend():
    b = detect_breakout(bars_from([120 - i * 0.4 for i in range(40)]), 20, lookback=40)
    assert b is None


def test_breakout_down_direction():
    """跌破方向镜像：放量阴线收盘跌破均线。"""
    closes = [100.0] * 40 + [95.0] * 18 + [88.0]
    vols = [1e6] * 58 + [3e6]
    b = detect_breakout(bars_from(closes, vols), 20, lookback=40)
    assert b is not None and b.direction == "down"


def test_analyze_ma_reports_arrangement():
    r = analyze_ma(bars_from([50 + i * 0.12 for i in range(250)]))
    assert "多头排列" in r.arrangement
    assert r.breakout is not None
# ---------------------------------------------------------------- 资金与位置


def test_position_windows_follow_evf_table():
    """EVF 原文：2-4% 是最佳窗口，>10% 不追，>15% 绝对不追。"""
    from kagent.live.stock_flow import classify_position

    assert classify_position(3.0).window == "best"
    assert classify_position(6.0).window == "wait_pullback"
    assert classify_position(12.0).window == "no_chase"
    assert classify_position(18.0).window == "never"
    assert classify_position(-2.0).window == "declining"


def test_flow_modes_distinct():
    from kagent.live.stock_flow import classify_flow

    assert classify_flow({"chg": 3, "main_net_yi": 2, "main_net_5d_yi": 5}).mode == "pure_inflow"
    assert classify_flow({"chg": 3, "main_net_yi": -1.5, "main_net_5d_yi": 4}).mode == "flip_negative"
    assert classify_flow({"chg": 1, "main_net_yi": 0.8, "main_net_5d_yi": -2}).mode == "flip_positive"
    assert classify_flow({"chg": -2, "main_net_yi": -3, "main_net_5d_yi": -6}).mode == "pure_outflow"


def test_flow_iron_rule_on_negative_main_net():
    """铁律：主力净额转负的标的绝对不碰。"""
    from kagent.live.stock_flow import classify_flow

    assert classify_flow({"chg": 5, "main_net_yi": -0.5, "main_net_5d_yi": 1}).iron_rule_hit is True
    assert classify_flow({"chg": 5, "main_net_yi": 0.5, "main_net_5d_yi": 1}).iron_rule_hit is False


def test_flow_reports_data_gap_honestly():
    """缺 openkph 三层数据时必须明说，而不是假装有。"""
    from kagent.live.stock_flow import classify_flow

    f = classify_flow({"chg": 1, "main_net_yi": 1, "main_net_5d_yi": 2})
    assert len(f.data_gap) >= 2
    assert any("dadan" in g or "bsvolume" in g for g in f.data_gap)


# ---------------------------------------------------------------- 十全十美信号


def test_seven_up_detected_with_caveat():
    from kagent.live.stock_signals import detect_signals

    closes = [100.0] * 20 + [100 + i * 0.6 for i in range(1, 9)]
    hits = detect_signals(bars_from(closes))
    seven = [h for h in hits if h.key == "seven_up"]
    assert seven, "8 连阳应触发七阳上阵"
    assert "高位" in seven[0].caveat, "必须提示高位连阳可能见顶"


def test_no_signals_on_flat_market():
    from kagent.live.stock_signals import detect_signals

    assert detect_signals(bars_from([100.0] * 30)) == []


def test_signals_empty_on_short_data():
    from kagent.live.stock_signals import detect_signals

    assert detect_signals(bars_from([10.0, 11.0, 12.0])) == []


def test_bad_board_high_volume():
    from kagent.live.stock_signals import detect_bad_boards

    closes = [100 + i * 0.5 for i in range(29)] + [115.0]
    stock = {"code": "600000", "name": "测试", "quote": {"chg": 10.0},
             "kline": bars_from(closes, [1e6] * 29 + [5e6])}
    names = [w.name for w in detect_bad_boards(stock)]
    assert "高位巨量板" in names


def test_bad_board_ignored_when_not_limit_up():
    from kagent.live.stock_signals import detect_bad_boards

    closes = [100 + i * 0.5 for i in range(29)] + [115.0]
    stock = {"code": "600000", "name": "测试", "quote": {"chg": 2.0},
             "kline": bars_from(closes, [1e6] * 29 + [5e6])}
    assert detect_bad_boards(stock) == []
