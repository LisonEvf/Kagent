"""W4：统一市场读数 / 旧结构标签降级 / 证据分与门控口径。"""
from __future__ import annotations

import pytest

from kagent.live.market_read import build_market_read
from kagent.live.service import legacy_breadth_label
from kagent.live.judgements_parts.counterparts import _attach_counterparts
from kagent.rules.engine import RuleEngine
from kagent.rules.thresholds import (
    reset_threshold_config,
    upsert_threshold_config,
)
from kagent.strategy import gating


def _snap(**kw):
    base = {
        "as_of": "2026-12-17 15:05:00",
        "breadth": {"n": 5500, "up": 3850, "down": 1500, "flat": 150,
                    "up_ratio": 0.70, "limit_up": 70, "limit_down": 5,
                    "fail_rate": 0.12, "streak_max": 5, "touched_limit": 80},
        "sentiment": {"available": True, "phase": "hot", "stage_level": 2,
                      "description": "情绪高涨，赚钱效应扩散。",
                      "metrics": {"promotion_rate": 55.0, "fail_rate": 25.0},
                      "conditions": {"overheat": "not_matched", "hot": "matched"},
                      "missing": [], "degraded": ["limit_down_seal"]},
        "liquidity": {"amount_yi": 18000.0, "ratio": 1.25,
                      "state": "EXPANDING", "main_net_yi": 0.0},
        "size_bias": {"spread": 1.5, "state": "SMALL_HOT", "small": 2.0, "large": 0.5},
        "theme_lines": {"available": True, "lines": [{
            "line_id": "TL-01", "name": "算力", "kind": "concept", "chg": 3.2,
            "limit_up_n": 3, "low_confidence": False,
            "leaders": [{"name": "甲"}, {"name": "乙"}],
        }]},
    }
    base.update(kw)
    return base


def test_market_read_is_four_parallel_dimensions_without_composite_score():
    out = build_market_read(_snap())
    assert set(out["dimensions"]) == {"breadth", "sentiment", "liquidity", "mainline_style"}
    assert out["version"] == "market-read-v1"
    assert out["decision_entry"] == "playbook"
    assert out["is_decision"] is False
    assert out["no_composite_score"] is True
    assert "score" not in out
    assert out["dimensions"]["breadth"]["state"] == "broad"
    assert out["dimensions"]["breadth"]["label"] == "宽度偏强"
    assert out["dimensions"]["sentiment"]["state"] == "hot"
    assert out["dimensions"]["sentiment"]["label"] == "火热"
    assert out["dimensions"]["liquidity"]["state"] == "expanding"
    assert out["dimensions"]["mainline_style"]["facts"]["mainline"]["state"] == "observed"
    assert out["dimensions"]["mainline_style"]["facts"]["style"]["state"] == "small_hot"


def test_intraday_static_amount_ratio_cannot_be_contraction():
    """盘中累计/前5日全天均不是同时点量能比：四维量能不能判收缩。"""
    out = build_market_read(_snap(
        _intraday_partial=True,
        liquidity={"amount_yi": 2405.0, "ratio": 0.17,
                   "state": "CONTRACTING", "main_net_yi": 0.0},
    ))
    liq = out["dimensions"]["liquidity"]
    assert liq["state"] == "unknown"
    assert "待归一" in liq["label"]
    assert liq["facts"]["ratio_basis"] == "full_day_static"
    assert "非同时点" in liq["note"]
    assert "不能据此判缩量/放量" in liq["note"]


def test_market_read_empty_data_is_unknown_not_weak_or_cooling():
    out = build_market_read({"as_of": "2026-12-17 15:05:00"})
    assert out["available"] is False
    assert out["dimensions"]["breadth"]["state"] == "unknown"
    assert out["dimensions"]["sentiment"]["state"] == "unknown"
    assert out["dimensions"]["liquidity"]["state"] == "unknown"
    assert out["dimensions"]["mainline_style"]["state"] == "unknown"
    assert out["no_composite_score"] is True


def test_market_read_reference_only_is_not_decision():
    out = build_market_read(
        _snap(), structure_ref={"code": "reversal", "reference_only": True},
        legacy_ref={"label": "撤退"},
    )
    ref = out["reference_only"]
    assert ref["structure"]["reference_only"] is True
    assert ref["legacy_breadth_label"]["reference_only"] is True
    assert out["decision_entry"] == "playbook"


def test_legacy_breadth_label_default_is_range_not_chaos():
    """W4：无强烈信号 + 无炸板率 → 震荡；混沌只有明确命中才可。"""
    b = {"n": 5500, "up": 2700, "down": 2600, "flat": 200,
         "limit_up": 30, "limit_down": 10, "up_ratio": 0.49}
    assert legacy_breadth_label(b, 1.0, 0.0)[0] == "震荡"
    b2 = dict(b, fail_rate=0.10, touched_limit=100, fail_limit=10)
    assert legacy_breadth_label(b2, 1.0, 0.0)[0] == "震荡"
    # 明确命中：涨停少 + 炸板率到达 chaos 下限（尚未触发 >25% 撤退）
    b3 = dict(b2, fail_rate=0.22, fail_limit=22)
    assert legacy_breadth_label(b3, 1.0, 0.0)[0] == "混沌"


def test_legacy_breadth_thresholds_are_config_driven_and_restore_after():
    reset_threshold_config()
    b = {"n": 5500, "up": 5300, "down": 150, "flat": 50,
         "limit_up": 85, "limit_down": 3, "up_ratio": 0.96}
    assert legacy_breadth_label(b, 1.2, 4.0)[0] == "情绪高潮"
    upsert_threshold_config("legacy_structure.euphoria_limit_up", 1000)
    try:
        assert legacy_breadth_label(b, 1.2, 4.0)[0] != "情绪高潮"
    finally:
        reset_threshold_config()
    assert legacy_breadth_label(b, 1.2, 4.0)[0] == "情绪高潮"


def test_rule_engine_thresholds_are_config_driven():
    from kagent.contracts.market import MarketSnapshot

    reset_threshold_config()
    snap = MarketSnapshot(as_of="2026-12-17", advance_count=3500, decline_count=1800,
                          limit_up=62, limit_down=3, fail_limit=8)
    assert RuleEngine().evaluate_all(snap).structure_type == "trend_continuation"
    upsert_threshold_config("rule.structure.puzhang_advance", 5000)
    try:
        assert RuleEngine().evaluate_all(snap).structure_type != "trend_continuation"
    finally:
        reset_threshold_config()


def test_rule_engine_empty_snapshot_is_unavailable_and_not_reversal():
    from kagent.contracts.market import MarketSnapshot

    r = RuleEngine().evaluate_all(MarketSnapshot(as_of="2026-12-17"))
    assert r.available is False
    assert r.structure_type == "range_bound"
    assert r.evidence_strength == 0.0
    assert r.confidence == r.evidence_strength  # deprecated alias, same evidence


def test_gate_reads_evidence_strength_and_declares_risk_rule():
    gt = gating.gate([{"id": "J1", "stance": "ATTACK",
                       "evidence_strength": 0.9, "title": "t"}])
    assert gt.verdict == gating.VERDICT_OPEN
    d = gt.to_dict()
    assert d["rule_nature"] == "risk_preference_rule"
    assert d["statistical_probability"] is False
    assert "不是独立投票" in d["note"]


def _mread_dims(states: dict[str, str]) -> dict:
    return {"dimensions": {k: {"state": v, "label": v}
                           for k, v in states.items()}}


def test_history_compare_now_includes_market_read_and_unknown_is_incomparable():
    from kagent.live import review_digest as rd

    base = {"as_of": "2026-12-16", "structure": "撤退",
            "market_read": _mread_dims({"breadth": "mixed", "sentiment": "cooling",
                                        "liquidity": "neutral", "mainline_style": "observed"})}
    today = {"as_of": "2026-12-17", "structure": "撤退",
             "market_read": _mread_dims({"breadth": "broad", "sentiment": "unknown",
                                         "liquidity": "neutral", "mainline_style": "observed"})}
    out = rd.compare(today, [base])
    by_dim = {c["dim"]: c for c in out["changes"]}
    assert by_dim["market_read.breadth"]["changed"] is True
    assert by_dim["market_read.liquidity"]["changed"] is False
    assert by_dim["market_read.sentiment"]["incomparable"] is True
    assert by_dim["market_read.sentiment"]["changed"] is False


def test_archive_keeps_market_read_for_history_comparison(tmp_path, monkeypatch):
    from datetime import datetime

    from kagent.live import archive

    monkeypatch.setattr(archive, "DIR", tmp_path)
    snap = _snap()
    snap["market_read"] = build_market_read(snap)
    snap["legacy_breadth_label"] = {"type": "震荡", "reference_only": True}
    assert archive.save(
        "2026-12-17", snap, [{"id": "J1", "title": "t", "stance": "OBSERVE",
                              "confidence": 0.4, "evidence_strength": 0.4}],
        now=datetime(2026, 12, 17, 15, 10),
    ) is True
    loaded = archive.load("2026-12-17")
    assert loaded["market_read"]["dimensions"]["breadth"]["state"] == "broad"
    assert loaded["sentiment"]["stage_level"] == 2
    assert loaded["judgements"][0]["evidence_strength"] == 0.4
    assert loaded["legacy_breadth_label"]["reference_only"] is True


def test_counterpart_no_longer_carries_a_confidence_probability():
    cards = [{"seq": 1, "id": "J1", "title": "t", "confidence": 0.73,
              "evidence_strength": 0.73, "concepts": []}]
    out = _attach_counterparts(cards)[0]
    cp = out["counterpart"]
    assert "confidence" not in cp
    assert cp["display_only"] is True
    assert cp["display_complement"] == pytest.approx(0.27)
    assert "不参与门控" in cp["rule"]
