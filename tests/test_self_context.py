"""自持上下文（D15-20）：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验 的聚合。"""

from __future__ import annotations

import math

from kagent.live import self_context as sc

SNAP = {
    "as_of": "2026-12-15",
    "sentiment": {"available": True, "phase": "overheat", "score": 75.0,
                  "description": "情绪过热，高位分歧加大。",
                  "missing": [], "degraded": ["limit_down_seal"]},
    "breadth": {"up_ratio": 0.437, "limit_up": 42, "limit_down": 3,
                "fail_rate": 40.85, "promotion_rate": 13.46,
                "loss_effect": -0.33},
    "streak_max": 3,
    "structure": {"type": "撤退", "reasons": ["炸板率 41%"]},
}


def test_sentiment_block_from_snapshot():
    b = sc.sentiment_block(SNAP)
    assert b["available"] is True
    assert b["phase"] == "overheat" and b["phase_cn"] == "过热"
    assert b["score"] == 75.0
    assert b["structure"] == "撤退"
    assert b["breadth"]["limit_up"] == 42
    assert b["degraded"] == ["limit_down_seal"]


def test_sentiment_block_unavailable_is_not_zeroed():
    b = sc.sentiment_block({})
    assert b["available"] is False
    assert b["phase"] is None
    assert b["breadth"]["limit_up"] is None


def test_strength_block_strong():
    stock = {"quote": {"pre_close": 100.0},
             "intraday": [{"t": "09:30", "p": 100.0, "avg": 100.0, "v": 1},
                          {"t": "10:00", "p": 102.0, "avg": 101.0, "v": 1},
                          {"t": "10:30", "p": 103.0, "avg": 101.5, "v": 1}]}
    b = sc.strength_block(stock)
    assert b["available"] is True
    assert b["label"] == "强"
    assert b["chg_pct"] == 3.0
    assert b["above_avg"] is True
    assert b["range_pos"] == 1.0
    assert b["above_avg_ratio"] == 1.0
    assert b["as_of_time"] == "10:30"


def test_strength_block_weak_and_empty():
    weak = {"quote": {"pre_close": 100.0},
            "intraday": [{"t": "09:30", "p": 100.0, "avg": 100.0},
                         {"t": "10:00", "p": 97.0, "avg": 99.0}]}
    assert sc.strength_block(weak)["label"] == "弱"
    assert sc.strength_block({})["available"] is False


def test_probability_block_marks_uncalibrated(monkeypatch):
    from kagent.live import iv_evidence

    monkeypatch.setattr(iv_evidence, "evidence_for_codes",
                        lambda codes, hday: {
                            "300666": {"code": "300666", "score": 0.8,
                                       "verdict": "bullish", "considered": 6,
                                       "entered": True,
                                       "hits": [{"rule_id": "5★",
                                                 "rule_name": "放量上涨",
                                                 "iv_code": "M1",
                                                 "level": "M1"}]}})
    b = sc.probability_block("300666", "2026-12-15")
    assert b["available"] is True
    assert b["calibrated"] is False
    assert b["p_bull"] == round(0.5 + 0.5 * math.tanh(0.8), 3)
    assert b["hits"][0]["rule_id"] == "5★"
    assert "未校准" in b["note"]


def test_probability_block_no_evidence(monkeypatch):
    from kagent.live import iv_evidence

    monkeypatch.setattr(iv_evidence, "evidence_for_codes", lambda codes, hday: {})
    b = sc.probability_block("300666", "2026-12-15")
    assert b["available"] is False
    assert sc.probability_block("", "2026-12-15")["available"] is False


def test_build_market_context_with_injected_snap():
    out = sc.build_market_context(SNAP)
    assert out["available"] is True and out["code"] is None
    assert out["sentiment"]["phase_cn"] == "过热"
    assert "experience" in out


def test_build_stock_context_composes_all_five(monkeypatch):
    monkeypatch.setattr(sc, "probability_block",
                        lambda code, hday: {"available": True, "hday": hday,
                                            "rule_score": 0.1, "p_bull": 0.55})
    monkeypatch.setattr(sc, "game_block",
                        lambda code, days=10: {"available": True,
                                               "intent": {"direction": "neutral"}})
    stock = {"quote": {"pre_close": 100.0},
             "intraday": [{"t": "09:30", "p": 100.0, "avg": 100.0},
                          {"t": "10:00", "p": 101.0, "avg": 100.5}]}
    out = sc.build_stock_context("300666", snap=SNAP, stock=stock)
    for k in ("sentiment", "probability", "strength", "game", "experience"):
        assert k in out
    assert out["as_of"] == "2026-12-15"
    assert out["code"] == "300666"
    assert out["strength"]["label"] in ("强", "中性/分歧", "弱")
    assert "missing" in out
