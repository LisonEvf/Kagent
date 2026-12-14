"""炸板率（seal_stats）与封板时间的回归测试。

背景：``breadth["fail_limit"]`` 曾因上游从未赋值而恒为 0，导致规则引擎里
「撤退 / 情绪高潮 / 混沌」三条判据全部失去炸板率这一维。这里锁死口径，
避免再次退化。
"""
from __future__ import annotations

import pytest

from kagent.contracts.market import MarketSnapshot
from kagent.live import seal_stats
from kagent.rules.engine import RuleEngine


# ---------------------------------------------------------------- 个股判定

def test_classify_sealed_touched_and_failed():
    # 涨停价 11.00：收盘 == 涨停价 → 封住
    assert seal_stats.classify_seal(limit_up_price=11.0, high=11.0, close=11.0) == "SEALED"
    # 摸到 11.00 但收 10.90 → 炸板
    assert seal_stats.classify_seal(limit_up_price=11.0, high=11.0, close=10.90) == "FAILED"
    # 没摸到板
    assert seal_stats.classify_seal(limit_up_price=11.0, high=10.95, close=10.80) == "NONE"
    # 触板但没有收盘价 → 未知（不猜成炸板，也不猜成封住）
    assert seal_stats.classify_seal(limit_up_price=11.0, high=11.0, close=None) == "TOUCHED"


def test_classify_handles_missing_and_zero_inputs():
    assert seal_stats.classify_seal(limit_up_price=0, high=11.0, close=11.0) == "NONE"
    assert seal_stats.classify_seal(limit_up_price=11.0, high=None, close=11.0) == "NONE"


def test_classify_tolerance_is_half_cent():
    # 差 1 分钱（0.005 容差内）仍算在涨停价上
    assert seal_stats.classify_seal(limit_up_price=11.0, high=11.0, close=10.996) == "SEALED"


# ---------------------------------------------------------------- 市场合计

def test_summarize_denominator_is_touch_only():
    """炸板率分母只含触板样本，不是全市场。"""
    rows = [
        {"limit_up_price": 11.0, "high": 11.0, "close": 11.0},    # 封住
        {"limit_up_price": 11.0, "high": 11.0, "close": 10.9},    # 炸板
        {"limit_up_price": 11.0, "high": 11.0, "close": 10.8},    # 炸板
        {"limit_up_price": 11.0, "high": 10.9, "close": 10.7},    # 没触板，不进分母
    ]
    s = seal_stats.summarize(rows)
    assert s["sealed"] == 1
    assert s["failed"] == 2
    assert s["fail_limit"] == 2
    assert s["fail_rate"] == pytest.approx(2 / 3, abs=1e-4)


def test_summarize_no_sample_is_none_not_zero():
    """无触板样本必须给 None：0% 炸板是「极强」的证据，不能被「没样本」冒充。"""
    s = seal_stats.summarize([{"limit_up_price": 11.0, "high": 10.0, "close": 10.0}])
    assert s["failed"] == 0
    assert s["fail_rate"] is None
    assert s["basis"] == "no_sample"


def test_summarize_ignores_untouched_stocks_in_denominator():
    rows = [{"limit_up_price": 11.0, "high": 11.0, "close": 11.0}] + [
        {"limit_up_price": 11.0, "high": 10.5, "close": 10.5} for _ in range(50)
    ]
    s = seal_stats.summarize(rows)
    assert s["fail_rate"] == 0.0          # 有样本、且全部封住 → 真 0%
    assert s["basis"] == "touch_denom"


# ---------------------------------------------------------------- 封板时间

def test_seal_time_finds_first_touch():
    pts = [
        {"time": "09:30:00", "price": 10.5},
        {"time": "09:31:00", "price": 10.8},
        {"time": "09:32:00", "price": 11.0},   # ← 首次触及涨停
        {"time": "13:00:00", "price": 11.0},
    ]
    assert seal_stats.seal_time_from_minutes(pts, 11.0) == "09:32"


def test_seal_time_returns_empty_when_never_touched():
    pts = [{"time": "09:30:00", "price": 10.5}, {"time": "09:31:00", "price": 10.6}]
    assert seal_stats.seal_time_from_minutes(pts, 11.0) == ""


def test_seal_time_skips_bad_points():
    pts = [
        {"time": "09:30:00", "price": None},
        {"time": "09:31:00", "price": 0},
        {"time": "09:40:00", "price": 11.01},
    ]
    assert seal_stats.seal_time_from_minutes(pts, 11.0) == "09:40"


def test_seal_time_accepts_datetime_time_objects():
    """opentdx 的 ``time`` 字段是 ``datetime.time`` 而不是字符串（实测）。

    旧假设「str 切片」在 datetime.time 上会变成 "09:32:00" 没错，但这里锁死
    两种输入都能用，避免换数据源时静默返回空。
    """
    from datetime import time as dtime

    pts = [{"time": dtime(9, 30), "price": 10.5},
           {"time": dtime(9, 32), "price": 11.0}]
    assert seal_stats.seal_time_from_minutes(pts, 11.0) == "09:32"


def test_seal_time_never_touched_with_datetime_objects():
    from datetime import time as dtime

    pts = [{"time": dtime(9, 30), "price": 10.5}]
    assert seal_stats.seal_time_from_minutes(pts, 11.0) == ""


# ---------------------------------------------------------------- 规则引擎联动

def _snap(limit_up: int, fail_limit: int, advance: int = 3000,
          limit_down: int = 2, total: int = 5500) -> MarketSnapshot:
    return MarketSnapshot(
        as_of="2026-12-11", limit_up=limit_up, limit_down=limit_down,
        fail_limit=fail_limit, advance_count=advance, decline_count=total - advance,
        total_count=total,
    )


def test_high_fail_rate_triggers_reversal():
    """真实炸板率 33.7% 必须命中撤退——这正是修复前漏掉的那一类日子。"""
    res = RuleEngine().evaluate_all(_snap(limit_up=61, fail_limit=31), max_boards=2)
    assert "reversal" in res.matched


def test_zero_fail_limit_no_longer_always_euphoric():
    """fail_limit 恒为 0 时，情绪高潮的「炸板率<20%」曾恒真。"""
    engine = RuleEngine()
    # 涨停够、连板够，但炸板率低 → 高潮成立
    ok = engine.evaluate_all(_snap(limit_up=90, fail_limit=5), max_boards=6)
    assert "euphoria" in ok.matched
    # 同样涨停/连板，但炸板率高 → 不应再判高潮
    bad = engine.evaluate_all(_snap(limit_up=90, fail_limit=40), max_boards=6)
    assert "euphoria" not in bad.matched


def test_no_touch_sample_does_not_count_as_low_fail_rate():
    """一个板都没摸到的冷清日，不能被判成「情绪高潮」。"""
    res = RuleEngine().evaluate_all(_snap(limit_up=0, fail_limit=0, advance=2000),
                                    max_boards=6)
    assert "euphoria" not in res.matched
    assert "chaos" not in res.matched


def test_reasoning_chain_renders_no_sample_without_crashing():
    res = RuleEngine().evaluate_all(_snap(limit_up=0, fail_limit=0, advance=2000))
    text = " ".join(h.detail for h in res.rule_hits)
    assert "无样本" in text or res.structure_type == "range_bound"