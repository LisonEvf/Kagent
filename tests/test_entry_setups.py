"""入场模板（中军蓄势 / 回踩确认）的回归测试。

核心断言是**两类模板互斥且各自正确**，以及赔率是硬闸门——
原 `selection.py` 完全没有赔率维度，会选出「买得到但没空间」的票。
"""
from __future__ import annotations

import pytest

from kagent.strategy import entry_setups as es


def _row(code="600001", name="测试中军", *, pre=10.0, close=10.5, high=10.6, low=10.2,
         amount_yi=10.0, vol_ratio=1.5, main_net_yi=0.5, mv_ab=1e10,
         dd_20d=None, high_20d=None, buy_price_limit=None):
    r = {
        "code": code, "name": name, "pre_close": pre, "close": close,
        "high": high, "low": low, "open": pre,
        "amount_yi": amount_yi, "amount": amount_yi * 1e8,
        "vol_ratio": vol_ratio, "main_net_yi": main_net_yi,
        "main_net_amount": main_net_yi * 1e8,
        "total_market_cap_ab": mv_ab,
    }
    if dd_20d is not None:
        r["dd_20d"] = dd_20d
    if high_20d is not None:
        r["high_20d"] = high_20d
    if buy_price_limit is not None:
        r["buy_price_limit"] = buy_price_limit
    return r


# ---------------------------------------------------------------- 硬闸门

def test_sealed_limit_up_is_rejected():
    """涨停股永远不是入场候选——这正是「龙头买不到」的根因。"""
    r = _row(pre=10.0, close=11.0, high=11.0, low=10.9)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "涨停" in why


def test_limit_up_open_after_touch_is_rejected():
    r = _row(pre=10.0, close=10.6, high=11.0, low=10.1)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "开板" in why


def test_st_and_bj_rejected():
    s, why = es.evaluate_setup(_row(name="*ST某某"))
    assert s is None and "ST" in why
    s, why = es.evaluate_setup(_row(code="830001", name="北交所票"))
    assert s is None and "北交所" in why


# ---------------------------------------------------------------- 中军蓄势

def test_zhongjun_matches_big_cap_non_limit_up():
    """主线中军：大市值、当日温和上涨、放量、主力净流入、未涨停。"""
    # high 不能触到涨停价（20cm 票留足空间），否则会被判成「涨停后开板」
    r = _row(code="300001", name="测试中军", pre=10.0, close=10.5, high=10.7, low=10.15,
             amount_yi=20.0, vol_ratio=1.8, main_net_yi=1.2, mv_ab=8e10,
             buy_price_limit=12.0)
    s, why = es.evaluate_setup(r)
    assert s is not None, why
    assert s.kind == es.ZHONGJUN
    assert s.risk_reward >= es.MIN_RR
    assert s.stop < s.close < s.target


def test_small_cap_is_not_zhongjun():
    """市值太小不是中军——中军要能承接大资金。"""
    r = _row(pre=10.0, close=10.5, high=10.7, low=10.15, vol_ratio=1.8,
             main_net_yi=1.2, mv_ab=1e9, buy_price_limit=11.0)   # 10 亿
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "不是中军" in why


def test_no_fund_inflow_is_rejected():
    r = _row(pre=10.0, close=10.5, high=10.7, low=10.15, vol_ratio=1.8,
             main_net_yi=-0.5, mv_ab=8e10, buy_price_limit=11.0)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "净流出" in why


def test_emotional_volume_spike_is_rejected():
    """量比过大多是情绪化爆量，不是承接。"""
    r = _row(pre=10.0, close=10.5, high=10.7, low=10.15, vol_ratio=5.0,
             main_net_yi=1.2, mv_ab=8e10, buy_price_limit=11.0)
    s, why = es.evaluate_setup(r)
    assert s is None
    # 足够大的涨停价空间，确保不是先被「开板」分支拦掉
    assert "爆量" in why


def test_chasing_near_limit_is_rejected():
    """当日涨幅接近涨停幅 → 追高。"""
    r = _row(pre=10.0, close=10.9, high=10.95, low=10.1, vol_ratio=1.8,
             main_net_yi=1.2, mv_ab=8e10, buy_price_limit=11.0)
    s, why = es.evaluate_setup(r)
    assert s is None


# ---------------------------------------------------------------- 回踩确认

def test_pullback_matches_shrinking_retrace():
    """回踩 6%、缩量、不破位；目标为 20 日高点，赔率要够 2R。"""
    # close 10.2，止损 close*0.94=9.59，风险 0.61 → 目标需 ≥ 11.42 才够 2R
    r = _row(pre=10.4, close=10.2, high=10.45, low=9.7,
             vol_ratio=0.6, dd_20d=6.0, high_20d=11.6, mv_ab=2e10)
    s, why = es.evaluate_setup(r)
    assert s is not None, why
    assert s.kind == es.PULLBACK
    assert s.target == pytest.approx(11.6)
    assert s.risk_reward >= es.MIN_RR


def test_pullback_requires_dd_data_not_guessed():
    """缺 20 日高点 → 如实淘汰，不拿中性值糊弄。"""
    r = _row(pre=10.4, close=10.2, high=10.45, low=10.1, vol_ratio=0.6)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "缺 20 日高点" in why


def test_volume_down_retrace_is_not_pullback():
    """放量下跌是出货，不是回踩。"""
    r = _row(pre=10.4, close=10.2, high=10.45, low=10.1,
             vol_ratio=1.5, dd_20d=6.0, high_20d=10.85)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "放量下跌" in why


def test_too_deep_retrace_is_breakdown():
    r = _row(pre=10.0, close=8.0, high=10.05, low=7.9,
             vol_ratio=0.6, dd_20d=20.0, high_20d=10.0)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "破位" in why


def test_shallow_retrace_is_not_pullback():
    r = _row(pre=10.4, close=10.35, high=10.45, low=10.3,
             vol_ratio=0.6, dd_20d=1.0, high_20d=10.45)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "还没回踩" in why


# ---------------------------------------------------------------- 赔率硬闸门

def test_poor_risk_reward_is_rejected():
    """买得到但没空间 = 不买（原 selection 缺这一维）。"""
    # 止损很远（low 很低）→ 风险大；目标很近 → 赔率 < 2
    r = _row(pre=10.4, close=10.2, high=10.25, low=9.0,
             vol_ratio=0.6, dd_20d=5.0, high_20d=10.30)
    s, why = es.evaluate_setup(r)
    assert s is None
    assert "盈亏比" in why


def test_zhongjun_and_pullback_are_mutually_exclusive():
    """两类模板对量比的要求天然互斥，同一只票不会同时命中。

    中军要 1.2 ≤ 量比 ≤ 3.0（放量承接），回踩要 量比 ≤ 0.8（缩量）。
    这不是遗漏，而是两类机会的定义本身不同——所以 `evaluate_setup`
    里「取 rr 更高者」的分支在实盘几乎不会触发，只作为防御。
    """
    base = dict(code="300001", name="x", pre=10.0, close=10.5, high=10.7, low=10.15,
                main_net_yi=1.5, mv_ab=8e10, dd_20d=6.0, high_20d=11.18,
                buy_price_limit=13.0)
    # 放量 → 只可能是中军（回踩被量比挡掉）。
    # 注意阻力取「前高 11.18 与涨停价 13.0 中更近者」= 11.18，
    # 风险 10.5-9.87=0.63 → RR = 0.68/0.63 ≈ 1.08 不够 2R，
    # 所以这里换一个更远的前高，让中军这条路真的成立。
    zj, why = es.evaluate_setup(_row(vol_ratio=1.8, **{**base, "high_20d": 12.2}))
    assert zj is not None, why
    assert zj.kind == es.ZHONGJUN
    # 缩量 → 只可能是回踩（中军被量比挡掉）。
    # 用 3% 止损时，2R 目标需 dd≥5.7%；这里给 8.7% 稳稳落在可行区间内。
    pb, why = es.evaluate_setup(_row(vol_ratio=0.6, **{**base, "high_20d": 11.5}))
    assert pb is not None, why
    assert pb.kind == es.PULLBACK


def test_pullback_has_a_feasible_window():
    """回踩模板的 2R 要求不能把可行区间压成空集。

    实测教训：中军与回踩共用 6% 止损时，2R 要求目标比现价高 12%，
    而回撤上限也是 12% → 只有 dd≈11~12% 那一丁点能过，模板等于空集。
    改用 3% 止损后可行区间是 dd∈[5.7%, 12%]，这个测试锁死它不为空。
    """
    oks = []
    for dd in (3.0, 5.0, 6.0, 8.0, 10.0, 12.0):
        hi = round(10.2 / (1 - dd / 100), 2)
        # low 贴近现价（回踩日尾盘收在低位附近）→ 止损由 3% 地板决定，
        # 而不是被一个很远的日内低点撑开
        r = _row(pre=10.4, close=10.2, high=10.45, low=10.05, vol_ratio=0.6,
                 dd_20d=dd, high_20d=hi)
        s, _why = es.evaluate_setup(r)
        if s is not None:
            oks.append(dd)
    assert len(oks) >= 3, f"回踩模板可行区间过窄，只通过 {oks}"


def test_rank_orders_by_score_not_raw_rr():
    """跨模板排序**按得分**，不按 RR（P0-1b 修的口径）。

    旧口径按 RR 降序，这里 RR 4.0 的中军会排在 RR 3.4 的回踩前面。
    但两类模板止损不同（中军 6% / 回踩 3%），RR 的分母不同，**跨模板不可比**。
    实测后果：回踩 RR 动辄 4.6 但得分只有 5.7，把得分 40.9 的中军全挤掉，
    整体胜率从 46.9% 掉到 38.8%。

    新口径：先按得分（同尺度），同分再按 RR。
    """
    zj = es.Setup("A", "中军", es.ZHONGJUN, 3.0, 10.0, 10.0, 1.5, 1.0,
                  10.0, 9.4, 12.0, 4.0, 60.0)
    pb = es.Setup("B", "回踩", es.PULLBACK, 1.0, 10.0, 10.0, 0.6, 0.0,
                  10.0, 9.5, 11.2, 3.4, 70.0)
    out = es.rank([pb, zj])
    assert [x.code for x in out] == ["B", "A"], "应按得分排序（B=70 > A=60）"

    # 同分时才用 RR 决胜负（同模板内 RR 仍有意义）
    a = es.Setup("A", "a", es.ZHONGJUN, 3.0, 10.0, 10.0, 1.5, 1.0,
                 10.0, 9.4, 12.0, 3.0, 50.0)
    b = es.Setup("B", "b", es.ZHONGJUN, 3.0, 10.0, 10.0, 1.5, 1.0,
                 10.0, 9.4, 12.0, 4.0, 50.0)
    assert [x.code for x in es.rank([a, b])] == ["B", "A"], "同分时 RR 高者在前"


def test_stop_covers_at_least_stop_pct_of_volatility():
    """止损不能贴着现价：日内低点很近时，风险至少要覆盖 STOP_PCT%。"""
    r = _row(code="300001", name="x", pre=10.0, close=10.5, high=10.7, low=10.49,
             vol_ratio=1.8, main_net_yi=1.2, mv_ab=8e10, buy_price_limit=12.0)
    s, why = es.evaluate_setup(r)
    assert s is not None, why
    # 止损应取 min(close*0.94, low) = close*0.94，而不是贴着现价的 low
    assert s.stop == pytest.approx(round(10.5 * 0.94, 2))
    assert (s.close - s.stop) / s.close >= 0.05


# ---------------------------------------------------------------- 日 K 补字段

def test_enrich_excludes_today_from_high():
    """今日创新高时，20 日高点要排除今日，否则 dd_20d 恒为 0/负。"""
    row = {"code": "600001", "name": "x", "close": 12.0}
    kline = [{"high": 10.0}, {"high": 11.0}, {"high": 9.0}, {"high": 12.0}]  # 末根是今日
    out = es.enrich_with_kline(row, kline)
    assert out["high_20d"] == 11.0
    assert out["dd_20d"] == pytest.approx((11.0 - 12.0) / 11.0 * 100, abs=0.01)


def test_enrich_excludes_today_by_date_when_given():
    """给了 today 就按日期排除——日 K 末根**就是当日**（实测）。

    旧实现一律 ``bars[:-1]``：当日若不在末根，就会把「今天」当成历史，
    于是上涨日算出的 dd_20d 为负（实测石头科技 +4.72% → dd=-2.76%），
    回踩模板永远判「还没回踩」。
    """
    row = {"code": "600001", "name": "x", "close": 10.5}
    kline = [
        {"datetime": "2026-12-09", "high": 11.0},
        {"datetime": "2026-12-10", "high": 11.6},
        {"datetime": "2026-12-11", "high": 12.0},   # 今日（创新高）
    ]
    out = es.enrich_with_kline(row, kline, today="2026-12-11")
    # 前高应取 11.6（今日 12.0 不计入），回撤 = (11.6-10.5)/11.6
    assert out["high_20d"] == 11.6
    assert out["dd_20d"] == pytest.approx(round((11.6 - 10.5) / 11.6 * 100, 2), abs=0.02)
    assert out["dd_20d"] > 0, "上涨日的回撤不应为负"


def test_enrich_leaves_fields_absent_when_no_kline():
    """取不到日 K 就不写这两个键（保持「缺数据」语义）。"""
    out = es.enrich_with_kline({"code": "600001", "close": 10.0}, [])
    assert "dd_20d" not in out and "high_20d" not in out


def test_rank_dedups_and_sorts_by_rr():
    a = es.Setup("A", "甲", es.ZHONGJUN, 3.0, 10.0, 10.0, 1.5, 1.0,
                 10.0, 9.4, 11.0, 2.5, 60.0)
    b = es.Setup("B", "乙", es.PULLBACK, 1.0, 10.0, 10.0, 0.6, 0.0,
                 10.0, 9.5, 11.2, 3.4, 70.0)
    c = es.Setup("A", "甲重复", es.ZHONGJUN, 3.0, 10.0, 10.0, 1.5, 1.0,
                 10.0, 9.4, 11.0, 2.5, 60.0)
    out = es.rank([a, b, c])
    assert [x.code for x in out] == ["B", "A"]
