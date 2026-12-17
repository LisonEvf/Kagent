"""Area 10 §10.3.1：情绪周期精细指标测试（W4：三态/unknown/stage_level）。"""
from __future__ import annotations


from kagent.analysis.sentiment_cycle import SentimentMetrics, compute_sentiment_cycle


def _m(**kw) -> SentimentMetrics:
    """完整已知基线（全部指标都有值），单测只覆盖需要变化的那个。"""
    base = {"promotion_rate": 30.0, "loss_effect": 0.0,
            "limit_down_seal": 0.0, "consecutive_limit_up": 0,
            "breadth_ratio": 0.5, "fail_rate": 0.0}
    base.update(kw)
    return SentimentMetrics(**base)


# ---------- ice ----------

def test_ice_via_loss_effect():
    """promotion_rate < 20 AND loss_effect > 3 → ice."""
    r = compute_sentiment_cycle(_m(promotion_rate=10, loss_effect=5,
                                   breadth_ratio=0.4, consecutive_limit_up=3))
    assert r.phase == "ice"
    assert r.stage_level == 0


def test_ice_via_breadth_and_height():
    """breadth_ratio < 0.3 AND consecutive_limit_up <= 2 → ice."""
    r = compute_sentiment_cycle(_m(promotion_rate=30, loss_effect=1,
                                   breadth_ratio=0.2, consecutive_limit_up=2))
    assert r.phase == "ice"


# ---------- warmup ----------

def test_warmup():
    """promotion_rate 20-40, height<=3, breadth 0.3-0.5 → warmup."""
    r = compute_sentiment_cycle(_m(promotion_rate=30, consecutive_limit_up=3,
                                   breadth_ratio=0.4))
    assert r.phase == "warmup"
    assert r.stage_level == 1


# ---------- hot ----------

def test_hot():
    """promotion_rate > 50, height >= 5, breadth > 0.6 → hot."""
    r = compute_sentiment_cycle(_m(promotion_rate=60, consecutive_limit_up=6,
                                   breadth_ratio=0.7))
    assert r.phase == "hot"
    assert r.stage_level == 2


# ---------- overheat ----------

def test_overheat_via_fail_rate():
    """fail_rate > 40 → overheat."""
    r = compute_sentiment_cycle(_m(fail_rate=50, promotion_rate=30))
    assert r.phase == "overheat"
    assert r.stage_level == 3


def test_overheat_via_promotion_and_seal():
    """promotion_rate > 70 AND limit_down_seal > 0 → overheat."""
    r = compute_sentiment_cycle(_m(promotion_rate=80, limit_down_seal=2.5))
    assert r.phase == "overheat"


def test_missing_limit_down_seal_marks_overheat_unavailable_not_false():
    """W4：缺 limit_down_seal 不能填 0；第一个 overheat 支路必须标 unavailable。"""
    m = _m(promotion_rate=80, fail_rate=0)
    m.limit_down_seal = None
    r = compute_sentiment_cycle(m)
    assert r.conditions["overheat"] == "unavailable"
    assert "overheat" in r.missing_conditions
    assert r.phase == "unknown", "潜在过热情形没有被当成确定的退潮/回暖"


# ---------- unknown（W4：不再默认 cooling） ----------

def test_no_condition_hit_is_unknown_not_cooling():
    """全部条件都 False → unknown；cooling 必须有显式条件。"""
    r = compute_sentiment_cycle(_m(promotion_rate=45, consecutive_limit_up=4,
                                   breadth_ratio=0.55, fail_rate=10))
    assert r.phase == "unknown"
    assert r.stage_level is None
    assert "退潮" not in r.description or "不按退潮处理" in r.description


def test_cooling_explicit():
    """promotion_rate < 40 AND fail_rate > 25 → cooling（显式条件）。"""
    r = compute_sentiment_cycle(_m(promotion_rate=35, fail_rate=30,
                                   breadth_ratio=0.55, consecutive_limit_up=4))
    assert r.phase == "cooling"
    assert r.stage_level == 4


# ---------- 优先级 ----------

def test_priority_overheat_over_hot():
    """同时满足 overheat 和 hot 条件时，overheat 优先。"""
    r = compute_sentiment_cycle(_m(
        promotion_rate=80, consecutive_limit_up=6, breadth_ratio=0.7,
        limit_down_seal=1.0, fail_rate=50,
    ))
    assert r.phase == "overheat"


def test_description_non_empty():
    """每个 phase（含 unknown）都应有非空中文描述。"""
    for m in [
        _m(promotion_rate=10, loss_effect=5, breadth_ratio=0.2, consecutive_limit_up=1),
        _m(promotion_rate=30, consecutive_limit_up=3, breadth_ratio=0.4),
        _m(promotion_rate=60, consecutive_limit_up=6, breadth_ratio=0.7),
        _m(fail_rate=50),
        _m(promotion_rate=35, fail_rate=30, breadth_ratio=0.55, consecutive_limit_up=4),
        _m(promotion_rate=45, fail_rate=10, breadth_ratio=0.55, consecutive_limit_up=4),
    ]:
        r = compute_sentiment_cycle(m)
        assert r.description, f"description should not be empty for phase={r.phase}"


def test_metrics_unknown_is_none_not_zero():
    m = SentimentMetrics(promotion_rate=None)
    assert m.promotion_rate is None and m.fail_rate is None and m.limit_down_seal is None
