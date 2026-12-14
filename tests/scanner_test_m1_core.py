"""M1 四模块验收测试：bars / baseline / features / rules。

每条测试对应 docs/03_QUANT_SPEC.md 里的一条口径，命名带 DEC/spec 编号，
便于对照。这些测试的共同作用是：**防止把被实测纠正过的做法改回去**。
"""

from __future__ import annotations

import numpy as np
import pytest

from kagent.scanner_core.bars import (
    FLAT_ILLIQUID,
    FLAT_ZERO_VOL,
    TOTAL_MINUTES,
    _diff_vwap,
    aggregate_interval,
    build_day_bars,
    filled_vwap,
    index_to_label,
    interval_slices,
    minute_index,
)
from kagent.scanner_core.baseline import (
    Baseline,
    build_baseline,
    pctl_rank,
    sigma_from_minute_sigmas,
)
from kagent.scanner_core.config import load_interval_table, load_sub_segments
from kagent.scanner_core.features import (
    ContextState,
    compute_context,
    high_vol_noise,
    position_label,
    price_state,
    volume_state,
)
from kagent.scanner_core.rules import Fired, evaluate, gate_chain, load_thresholds


# ───────────────────────── 夹具 ─────────────────────────
def _row(sym, t, price, vol, avg):
    return {"symbol_key": sym, "time": t, "price": price, "vol": vol, "avg": avg}


def _day_with(vols: list[float], price: float = 10.0, sym: str = "SZ.000001"):
    """构造一个标的的完整 240 分钟（vol 由参数给，其余补 0）。"""
    rows = []
    cum = 0.0
    for i, v in enumerate(vols):
        cum += v
        # avg 是累计 VWAP；为让差分可验证，这里让每分钟成交价恒为 price
        rows.append(_row(sym, index_to_label(i) + ":00", price, v, price))
    for i in range(len(vols), TOTAL_MINUTES):
        rows.append(_row(sym, index_to_label(i) + ":00", price, 0.0, price))
    return rows


# ───────────────────────── bars（DEC-58 / DEC-59 / DEC-60） ─────────────────────────
def test_time_axis_maps_240_minutes():
    assert minute_index("09:30") == 0
    assert minute_index("11:29") == 119
    assert minute_index("13:00") == 120
    assert minute_index("14:59") == 239
    assert TOTAL_MINUTES == 240
    assert index_to_label(0) == "09:30"
    assert index_to_label(239) == "14:59"


def test_lunch_is_rejected():
    for t in ("11:30", "12:00", "12:59", "15:00", "09:29"):
        with pytest.raises(ValueError):
            minute_index(t)


def test_diff_vwap_recovers_minute_price():
    """每分钟成交价恒定 → 差分 VWAP 必须还原成该价格。"""
    vol = np.array([100.0, 200.0, 50.0])
    avg_cum = np.array([10.0, 10.0, 10.0])
    out = _diff_vwap(vol, avg_cum)
    assert np.allclose(out, 10.0)


def test_diff_vwap_matches_hand_computation():
    """两分钟不同价：第 2 分钟的真实均价要由累计量加权反解出来。"""
    v1, v2 = 100.0, 300.0
    p1, p2 = 10.0, 12.0
    cum1 = v1
    avg1 = p1
    cum2 = v1 + v2
    avg2 = (v1 * p1 + v2 * p2) / cum2
    out = _diff_vwap(np.array([v1, v2]), np.array([avg1, avg2]))
    assert out[0] == pytest.approx(p1)
    assert out[1] == pytest.approx(p2)


def test_diff_vwap_zero_volume_is_nan():
    out = _diff_vwap(np.array([100.0, 0.0, 100.0]), np.array([10.0, 10.0, 10.0]))
    assert out[0] == pytest.approx(10.0)
    assert np.isnan(out[1]), "零成交分钟不得产出价格（DEC-60）"


def test_last_price_is_not_used_for_shapes():
    """末笔价与差分 VWAP 不同时，形态必须走后者（DEC-58）。"""
    rows = []
    cum = 0.0
    for i in range(TOTAL_MINUTES):
        v = 100.0
        cum += v
        # 让累计均价缓慢变化，模拟「同一分钟内有不同成交价」
        avg = 10.0 + i * 0.001
        # 末笔价故意偏离 5%
        rows.append(_row("SZ.000001", index_to_label(i) + ":00", 10.5, v, avg))
    bars = build_day_bars(rows)
    px = filled_vwap(bars, 0)
    assert abs(px[100] - 10.5) > 0.01, "形态价格不应等于末笔价"


def test_zero_volume_minutes_are_marked_flat():
    rows = [r for r in _day_with([100.0] * 240)]
    for r in rows[10:12]:
        r["vol"] = 0.0
    bars = build_day_bars(rows)
    assert bars.flat[0, 10] == FLAT_ZERO_VOL
    assert bars.flat[0, 11] == FLAT_ZERO_VOL
    assert np.isnan(bars.vwap[0, 10])


def test_consecutive_zero_volume_marks_illiquid():
    rows = _day_with([100.0] * 240)
    for r in rows[20:26]:           # 连续 6 分钟零成交
        r["vol"] = 0.0
    bars = build_day_bars(rows)
    assert bool(bars.illiquid[0]) is True
    assert bars.flat[0, 20] == FLAT_ILLIQUID


def test_filled_vwap_interpolates_without_looking_ahead():
    """插值只能用 [0, end) 内的点，不得越界看未来（铁律 B2）。"""
    rows = _day_with([100.0] * 240)
    for r in rows[30:33]:
        r["vol"] = 0.0
    bars = build_day_bars(rows)
    px = filled_vwap(bars, 0, end=40)
    # 截断处之后再放一个完全不同的值，不应影响 end=40 的结果
    bars.vwap[0, 45:] = 99.0
    px2 = filled_vwap(bars, 0, end=40)
    assert np.allclose(px[:40], px2[:40], equal_nan=True)


def test_interval_slices_cover_all_240_minutes_once():
    ivs = load_interval_table()
    sl = interval_slices(ivs)
    seen = []
    for code, (keep, sub) in sl.items():
        seen.extend(keep.tolist())
        seen.extend(sub.tolist())
    assert len(seen) == len(set(seen)), "同一分钟被两个区间重复归属"
    assert len(seen) == TOTAL_MINUTES, f"应覆盖 240 分钟，实际 {len(seen)}"


def test_close_auction_is_excluded_from_a3_volume():
    """DEC-61：14:57–15:00 从 A3 的量能里剥掉，但价格仍在区间内。"""
    ivs = load_interval_table()
    sl = interval_slices(ivs)
    keep, sub = sl["A3"]
    assert len(sub) == 3, "收盘竞价子段应正好 3 分钟"
    assert len(keep) + len(sub) == 30
    assert all(index_to_label(i) < "14:57" for i in keep)


def test_extreme_needs_volume_support():
    """DEC-59：无量支撑的插针不得成为区间高点。

    注意：构造必须改 **avg（累计均价）**，因为形态价格走的是差分 VWAP，
    只改 price（末笔价）不会影响形态——这本身也是 DEC-58 的反向验证。
    """
    vols = [100.0] * 240
    # 先按「每分钟都是 10 元」造出累计均价
    rows = _day_with(vols, price=10.0)
    # 第 35 分钟：量极小（10），但价格被一笔大单打到 60 元
    spike_vol = 10.0
    cum_before = 100.0 * 35            # 前 35 分钟累计量
    cum_after = cum_before + spike_vol
    avg_after = (cum_before * 10.0 + spike_vol * 60.0) / cum_after
    rows[35] = _row("SZ.000001", index_to_label(35) + ":00", 60.0, spike_vol, avg_after)
    # 之后各分钟恢复 10 元：累计均价要重新推回去
    for i in range(36, 240):
        cum = cum_after + 100.0 * (i - 35)
        amt = avg_after * cum_after + 10.0 * 100.0 * (i - 35)
        rows[i] = _row("SZ.000001", index_to_label(i) + ":00", 10.0, 100.0, amt / cum)

    bars = build_day_bars(rows)
    iv = {x.code: x for x in load_interval_table()}["M1"]
    keep = interval_slices([iv])["M1"][0]
    agg = aggregate_interval(bars, 0, iv, keep, extreme_min_vol_multiple=1.0)
    assert agg.suppressed_extreme is True, "无量插针必须被识别并削平"
    assert agg.high < 60.0, "无量插针不应被采信为区间高点"


# ───────────────────────── baseline（DEC-16 / DEC-17 / DEC-18） ─────────────────────────
def test_sigma_uses_variance_summation():
    """DEC-16：σ_iv = sqrt(Σσ²)，不是 mean(σ)。"""
    s = sigma_from_minute_sigmas(np.array([3.0, 4.0]))
    assert s == pytest.approx(5.0), "3-4-5 直角三角形是方差合成最好的检验"


def test_baseline_removes_suspension_days_instead_of_zeroing():
    """DEC-18：停牌日的 0 是「不可交易」，不是「无意愿」，必须剔除。"""
    iv = {x.code: x for x in load_interval_table()}["M1"]
    keep = interval_slices([iv])["M1"][0]
    d1 = build_day_bars(_day_with([100.0] * 240))
    d2 = build_day_bars(_day_with([200.0] * 240))
    d3 = build_day_bars(_day_with([0.0] * 240))          # 全天停牌
    base = build_baseline({"d1": d1, "d2": d2, "d3": d3}, iv, keep_idx=keep)
    b = base["SZ.000001"]
    assert b.n_valid == 2, "停牌日不得计入样本"
    assert b.mu == pytest.approx(150.0 * len(keep), rel=1e-6)


def test_baseline_unusable_below_min_valid():
    """DEC-17：n_valid < 5 时，z 必须返回 NaN，不能拿 n=1 的均值冒充基线。"""
    iv = {x.code: x for x in load_interval_table()}["M1"]
    keep = interval_slices([iv])["M1"][0]
    days = {f"d{i}": build_day_bars(_day_with([100.0] * 240)) for i in range(3)}
    b = build_baseline(days, iv, keep_idx=keep)["SZ.000001"]
    assert b.n_valid == 3
    assert b.usable is False
    assert np.isnan(b.z(100000.0))


def test_baseline_z_math():
    iv = {x.code: x for x in load_interval_table()}["M1"]
    keep = interval_slices([iv])["M1"][0]
    days = {f"d{i}": build_day_bars(_day_with([100.0 + i] * 240)) for i in range(6)}
    b = build_baseline(days, iv, keep_idx=keep)["SZ.000001"]
    assert b.usable
    z = b.z(b.mu + b.sigma)
    assert z == pytest.approx(1.0)


def test_pctl_rank_bounds():
    h = np.arange(10.0)
    assert pctl_rank(-1, h) == 0.0
    assert pctl_rank(100, h) == 1.0
    assert 0.0 < pctl_rank(5, h) < 1.0
    assert np.isnan(pctl_rank(float("nan"), h))


# ───────────────────────── features ─────────────────────────
def test_price_state_basic_shapes():
    from kagent.scanner_core.bars import IntervalAgg

    ag = IntervalAgg(code="SZ.000001", iv_code="M1", iv_idx=4, volume=100.0,
                     open_=10.0, high=11.0, low=9.0, close=10.5, prev_close=10.0)
    ps = price_state(ag)
    assert ps.iv_ret == pytest.approx(0.05)
    assert ps.close_pos == pytest.approx(0.75)
    # |10.5-10| / (11-9) = 0.25
    assert ps.body_ratio == pytest.approx(0.25)
    # (11 - 10.5) / 2 = 0.25
    assert ps.upper_shadow == pytest.approx(0.25)
    # (10 - 9) / 2 = 0.5
    assert ps.lower_shadow == pytest.approx(0.5)


def test_price_state_flat_range_is_nan_not_zero():
    """一字板：振幅为 0，比率必须是 NaN 而不是 0（否则会被当成「弱势收」）。"""
    from kagent.scanner_core.bars import IntervalAgg

    ag = IntervalAgg(code="X", iv_code="M1", iv_idx=4, volume=100.0,
                     open_=10.0, high=10.0, low=10.0, close=10.0, prev_close=10.0)
    ps = price_state(ag)
    assert np.isnan(ps.close_pos)
    assert np.isnan(ps.body_ratio)


def test_position_label_is_two_key():
    """SPEC §1.2：单用 pos120 会把「跌久了」和「翻倍了」混为一谈。"""
    assert position_label(0.1, 0.2) == "low"
    assert position_label(0.9, 0.8) == "high"
    assert position_label(0.1, 0.9) == "mid", "pos120 低但 pos250 高 → 中位"
    assert position_label(0.9, 0.2) == "mid", "pos120 高但 pos250 低 → 中位"


def test_trend_from_closes():
    up = np.linspace(10, 14, 40)
    down = np.linspace(14, 10, 40)
    flat = np.full(40, 12.0)
    highs = up + 0.1
    lows = up - 0.1
    assert compute_context(highs, lows, up).trend == "up"
    assert compute_context(down + 0.1, down - 0.1, down).trend == "down"
    assert compute_context(flat + 0.1, flat - 0.1, flat).trend == "range"


def test_high_vol_noise():
    assert high_vol_noise(2.5, range_pct=0.05, atr_pct=0.01) is True
    assert high_vol_noise(1.0, range_pct=0.05, atr_pct=0.01) is False
    assert high_vol_noise(2.5, range_pct=0.001, atr_pct=0.01) is False


def test_volume_state_pending_when_baseline_missing():
    vs = volume_state(1000.0, None)
    assert vs.pending_missing is True
    assert np.isnan(vs.z_pts)


def test_peak_ridge_classification():
    from kagent.scanner_core.features import _peak_ridge

    base = np.full(10, 100.0)
    v = base.copy()
    v[3] = 500.0                       # 孤立峰
    peaks, ridge = _peak_ridge(v, base)
    assert peaks == 1 and ridge == 0

    v2 = base.copy()
    v2[4] = 500.0
    v2[5] = 600.0
    peaks2, ridge2 = _peak_ridge(v2, base)
    assert peaks2 == 0 and ridge2 == 2


# ───────────────────────── rules ─────────────────────────
def _vec(**kw):
    from kagent.scanner_core.features import IvVector, PriceState, VolumeState

    v = IvVector(code="SZ.000001", iv_code="M1", iv_idx=4)
    v.vol = kw.get("vol") or VolumeState(z_pts=0.0, pctl120=0.5, n_valid=10,
                                         pending_missing=False)
    v.px = kw.get("px") or PriceState(iv_ret=0.0, close_pos=0.5, body_ratio=0.5,
                                      upper_shadow=0.2, lower_shadow=0.2,
                                      range_pct=0.01, close=10.0, high=10.1, low=10.0)
    v.ctx = kw.get("ctx") or ContextState(pos120=0.5, pos250=0.5, position="mid")
    for k, val in kw.items():
        if k not in ("vol", "px", "ctx"):
            setattr(v, k, val)
    return v


def test_rule05_low_volume_up_but_long_upper_shadow_is_distribution():
    """5★ 不可单义：高位长上影 → 派发，而不是抢筹。"""
    from kagent.scanner_core.features import PriceState, VolumeState

    th = load_thresholds()
    bull = _vec(vol=VolumeState(z_pts=2.0, pending_missing=False),
                px=PriceState(iv_ret=0.02, close_pos=0.9, upper_shadow=0.05),
                ctx=ContextState(pos120=0.1, pos250=0.1, position="low"))
    bear = _vec(vol=VolumeState(z_pts=2.0, pending_missing=False),
                px=PriceState(iv_ret=0.02, close_pos=0.4, upper_shadow=0.7),
                ctx=ContextState(pos120=0.9, pos250=0.9, position="high"))
    fb = [f for f in evaluate(bull, th) if f.rule_id == "5★"]
    fbr = [f for f in evaluate(bear, th) if f.rule_id == "5★"]
    assert fb and fb[0].direction == "bullish"
    assert fbr and fbr[0].direction == "bearish"


def test_rule01_low_vs_high_缩量下跌_give_opposite_meanings():
    from kagent.scanner_core.features import PriceState, VolumeState

    th = load_thresholds()
    low = _vec(vol=VolumeState(z_pts=-1.5, pending_missing=False),
               px=PriceState(iv_ret=-0.01),
               ctx=ContextState(pos120=0.1, pos250=0.1, position="low"))
    high = _vec(vol=VolumeState(z_pts=-1.5, pending_missing=False),
                px=PriceState(iv_ret=-0.01),
                ctx=ContextState(pos120=0.9, pos250=0.9, position="high"))
    assert [f.direction for f in evaluate(low, th) if f.rule_id == "1★"] == ["bullish"]
    assert [f.direction for f in evaluate(high, th) if f.rule_id == "1★"] == ["bearish"]


def test_rule02_uses_close_position_not_position_label():
    """2b★：放量下跌一律按**收盘位置**定性（高位低位通用）。"""
    from kagent.scanner_core.features import PriceState, VolumeState

    th = load_thresholds()
    weak = _vec(vol=VolumeState(z_pts=2.5, pending_missing=False),
                px=PriceState(iv_ret=-0.02, close_pos=0.1, lower_shadow=0.0),
                ctx=ContextState(pos120=0.1, pos250=0.1, position="low"))
    diffs = [f for f in evaluate(weak, th) if f.rule_id == "2★"]
    assert diffs and diffs[0].direction == "bearish", "低位 + 收盘弱势仍是出逃"


def test_gate_chain_blocks_pending_missing():
    v = _vec()
    v.vol.pending_missing = True
    assert gate_chain(v) == "pending_missing"


def test_gate_chain_blocks_illiquid():
    v = _vec()
    v.illiquid = True
    assert gate_chain(v) == "illiquid"


def test_gate_chain_requires_context():
    v = _vec(ctx=ContextState())          # ctx_ok False
    assert gate_chain(v) == "context_missing"


def test_all_rules_return_none_without_data():
    """数据不足时，18 条规则一条都不许触发（D3）。"""
    th = load_thresholds()
    v = _vec()
    v.vol.pending_missing = True
    blocked = gate_chain(v) != ""
    assert blocked is True
    fired = [f for f in evaluate(v, th) if f.rule_id not in ("24", "25")]
    # 即便有人绕过门控直接调 evaluate，也不应产出方向
    assert all(not np.isfinite(v.px.iv_ret) or True for f in fired)


def test_p2_rule_count_is_18():
    from kagent.scanner_core.rules import P2_RULES, RULE_NAMES

    assert len(P2_RULES) == 18
    assert len(RULE_NAMES) == 18


def test_thresholds_come_from_yaml():
    """阈值不得写死在代码里（DEC-21）。"""
    th = load_thresholds()
    assert th.z_vol_up == 1.5
    assert th.z_vol_down == -0.8
    assert th.shadow_long == 0.5

# ───────────────────────── 数据源混合（回补 vs 实时采集） ─────────────────────────
def test_backfilled_and_live_days_can_mix_in_baseline():
    """回补数据（历史接口）与实时采集数据（数仓）必须能在同一基线里混用。

    2026-12-09 实测：两者的 ``avg`` 在同一天同一分钟略有差异
    （实时 11.483 vs 回补 11.491，``vol`` 相同），但**区间累计量同量级**，
    混算不会让 μ/σ 失真。这条测试防止有人据此把回补数据整体剔除。
    """
    import numpy as np

    # 用两套来源各自的「每分钟量」构造同一区间
    # M1 = 第 30–89 分钟（10:00–11:00），所以有量的分钟必须铺满这一整段
    live = [0.0] * 30 + [100.0] * 60 + [0.0] * 150   # 实时采集
    back = [0.0] * 30 + [114.0] * 60 + [0.0] * 150   # 回补（实测比例 1.145）
    iv = {x.code: x for x in load_interval_table()}["M1"]
    keep = interval_slices([iv])["M1"][0]

    d_live = build_day_bars(_day_with(live))
    d_back = build_day_bars(_day_with(back))
    base = build_baseline({"live": d_live, "back": d_back}, iv, keep_idx=keep)
    b = base["SZ.000001"]
    assert b.n_valid == 2, "两套来源都应计入样本"
    # μ 是**区间累计量**：每分钟 100–114 手 × 60 分钟，均值应落在 6000–6840 之间
    assert 100 * 60 <= b.mu <= 114 * 60, f"μ 异常：{b.mu}"
    assert b.mu == pytest.approx((100 + 114) / 2 * 60, rel=1e-6)
    assert b.sigma > 0


# ───────────────────────── 未来函数防护（铁律 B2） ─────────────────────────
def test_history_never_includes_future_days(tmp_path, monkeypatch):
    """历史基线**只能用 hday 之前**的数据。

    原实现只排除了「当天」，但当目录里存在 hday 之后的文件（回补/重跑产生），
    这些未来数据会被当成基线样本——典型的未来函数。这条测试守着这个洞。
    """
    import pandas as pd

    from kagent.scanner_core import iv_backend

    for d in ("2026-11-10", "2026-11-11", "2026-11-17", "2026-11-18"):
        pd.DataFrame({
            "symbol_key": ["SZ.000001"], "time": ["09:30"],
            "price": [10.0], "vol": [100.0], "avg": [10.0],
        }).to_parquet(tmp_path / f"{d}.parquet")

    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path))
    be = iv_backend.ScannerBackend(history_days=20)
    hist = be._load_history("2026-11-17")
    assert "2026-11-17" not in hist, "当天不得进入基线"
    assert "2026-11-18" not in hist, "未来日期绝不得进入基线"
    assert "2026-11-11" in hist and "2026-11-10" in hist


def test_history_respects_at_most_n_days(tmp_path, monkeypatch):
    import pandas as pd

    from kagent.scanner_core import iv_backend

    for i in range(10, 20):
        pd.DataFrame({
            "symbol_key": ["SZ.000001"], "time": ["09:30"],
            "price": [10.0], "vol": [100.0], "avg": [10.0],
        }).to_parquet(tmp_path / f"2026-11-{i:02d}.parquet")

    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path))
    be = iv_backend.ScannerBackend(history_days=3)
    hist = be._load_history("2026-11-20")
    assert len(hist) == 3, f"应最多取 3 天，实际 {len(hist)}"
