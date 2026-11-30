"""Area 10 §10.3.1：情绪周期精细指标测试。"""
from __future__ import annotations

import pytest

from kagent.analysis.sentiment_cycle import SentimentMetrics, compute_sentiment_cycle


# ---------- ice ----------

def test_ice_via_loss_effect():
    """promotion_rate < 20 AND loss_effect > 3 → ice."""
    m = SentimentMetrics(promotion_rate=10, loss_effect=5, breadth_ratio=0.4, consecutive_limit_up=3)
    r = compute_sentiment_cycle(m)
    assert r.phase == "ice"
    assert r.score == 0.0


def test_ice_via_breadth_and_height():
    """breadth_ratio < 0.3 AND consecutive_limit_up <= 2 → ice."""
    m = SentimentMetrics(promotion_rate=30, loss_effect=1, breadth_ratio=0.2, consecutive_limit_up=2)
    r = compute_sentiment_cycle(m)
    assert r.phase == "ice"


# ---------- warmup ----------

def test_warmup():
    """promotion_rate 20-40, height<=3, breadth 0.3-0.5 → warmup."""
    m = SentimentMetrics(promotion_rate=30, consecutive_limit_up=3, breadth_ratio=0.4)
    r = compute_sentiment_cycle(m)
    assert r.phase == "warmup"
    assert r.score == 25.0


# ---------- hot ----------

def test_hot():
    """promotion_rate > 50, height >= 5, breadth > 0.6 → hot."""
    m = SentimentMetrics(promotion_rate=60, consecutive_limit_up=6, breadth_ratio=0.7)
    r = compute_sentiment_cycle(m)
    assert r.phase == "hot"
    assert r.score == 50.0


# ---------- overheat ----------

def test_overheat_via_fail_rate():
    """fail_rate > 40 → overheat."""
    m = SentimentMetrics(fail_rate=50, promotion_rate=30)
    r = compute_sentiment_cycle(m)
    assert r.phase == "overheat"
    assert r.score == 75.0


def test_overheat_via_promotion_and_seal():
    """promotion_rate > 70 AND limit_down_seal > 0 → overheat."""
    m = SentimentMetrics(promotion_rate=80, limit_down_seal=2.5)
    r = compute_sentiment_cycle(m)
    assert r.phase == "overheat"


# ---------- cooling (兜底) ----------

def test_cooling_fallback():
    """不满足任何明确条件时兜底为 cooling。"""
    m = SentimentMetrics(promotion_rate=45, consecutive_limit_up=4, breadth_ratio=0.55, fail_rate=10)
    r = compute_sentiment_cycle(m)
    assert r.phase == "cooling"
    assert r.score == 40.0


def test_cooling_explicit():
    """promotion_rate < 40 AND fail_rate > 25 → cooling（显式条件）。"""
    m = SentimentMetrics(promotion_rate=35, fail_rate=30, breadth_ratio=0.55, consecutive_limit_up=4)
    r = compute_sentiment_cycle(m)
    assert r.phase == "cooling"


# ---------- 优先级 ----------

def test_priority_overheat_over_hot():
    """同时满足 overheat 和 hot 条件时，overheat 优先。"""
    m = SentimentMetrics(
        promotion_rate=80,
        consecutive_limit_up=6,
        breadth_ratio=0.7,
        limit_down_seal=1.0,
        fail_rate=50,
    )
    r = compute_sentiment_cycle(m)
    assert r.phase == "overheat"


def test_description_non_empty():
    """每个 phase 都应有非空中文描述。"""
    for phase_metrics in [
        SentimentMetrics(promotion_rate=10, loss_effect=5, breadth_ratio=0.2, consecutive_limit_up=1),
        SentimentMetrics(promotion_rate=30, consecutive_limit_up=3, breadth_ratio=0.4),
        SentimentMetrics(promotion_rate=60, consecutive_limit_up=6, breadth_ratio=0.7),
        SentimentMetrics(fail_rate=50),
        SentimentMetrics(promotion_rate=45, consecutive_limit_up=4, breadth_ratio=0.55, fail_rate=10),
    ]:
        r = compute_sentiment_cycle(phase_metrics)
        assert r.description, f"description should not be empty for phase={r.phase}"
