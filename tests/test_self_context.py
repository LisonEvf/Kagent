"""自持上下文（D15-20）：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验 的聚合。"""

from __future__ import annotations

import math

from kagent.live import self_context as sc

SNAP = {
    "as_of": "2026-12-15",
    "sentiment": {"available": True, "phase": "overheat", "stage_level": 3,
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
    assert b["stage_level"] == 3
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


# ---------------------------------------------------------------- 接入 LLM 事实表

def _full_ctx():
    return {
        "sentiment": {"available": True, "phase": "overheat", "phase_cn": "过热",
                      "stage_level": 3, "structure": "撤退",
                      "structure_reasons": ["炸板率 41%"],
                      "breadth": {"limit_up": 42, "limit_down": 3,
                                  "up_ratio": 0.42, "fail_rate": 40.85}},
        "probability": {"available": True, "rule_score": 0.8, "verdict": "bullish",
                        "p_bull": 0.66, "calibrated": False,
                        "hits": [{"rule_id": "5★", "rule_name": "放量上涨"}]},
        "strength": {"available": True, "label": "强", "p": 243.4, "avg": 237.5,
                     "chg_pct": 4.52, "above_avg_ratio": 0.936,
                     "range_pos": 0.914, "as_of_time": "14:23"},
        "game": {"available": True, "intent": {"label": "中位整理",
                                               "direction": "neutral",
                                               "summary": "缩量整理"},
                 "position": {"label": "中位 · 上升趋势"},
                 "battle": {"available": True, "pivot": 240.0, "support": 226.5,
                            "resistance": 256.88, "invalidate_long": 220.0},
                 "falsify": ["跌破 226.5"]},
        "experience": {"judgement": {"confirmed": 21, "falsified": 5, "decided": 26,
                                     "confirmed_rate": 0.808},
                       "verdict_ledger": {"settled": 26, "hit_rate": 0.6538},
                       "lessons": [], "stock": {"n": 2, "recent": []}},
    }


def test_to_fact_lines_renders_five_blocks():
    lines = sc.to_fact_lines(_full_ctx())
    text = "\n".join(lines)
    assert "自持上下文" in text
    assert "情绪：过热" in text and "撤退" in text
    assert "规则概率" in text and "未校准" in text and "放量上涨" in text
    assert "分时强弱：强" in text and "4.52" in text
    assert "多日博弈：中位整理" in text and "pivot 240.0" in text
    assert "经验：判断卡" in text and "21" in text and "5" in text
    assert "买卖信号" in text


def test_to_fact_lines_unavailable_blocks_dont_crash():
    lines = sc.to_fact_lines({"sentiment": {"available": False},
                              "probability": {"available": False,
                                              "note": "当日没有入证据的区间命中"},
                              "strength": {"available": False},
                              "game": {"available": False},
                              "experience": {}})
    text = "\n".join(lines)
    assert "无数据" in text and "当日没有入证据" in text


def test_build_facts_appends_self_context(monkeypatch):
    from kagent.live import self_context as _sc
    from kagent.live.stock_analyst import StockAnalyst
    from tests.test_live_v2 import STOCK, make_snapshot

    monkeypatch.setattr(_sc, "build_stock_context",
                        lambda code, **kw: _full_ctx())
    sheet = StockAnalyst._build_facts(STOCK, make_snapshot(), None)
    assert "自持上下文" in sheet.text
    assert "分时强弱：强" in sheet.text


def test_build_facts_survives_self_context_failure(monkeypatch):
    from kagent.live import self_context as _sc
    from kagent.live.stock_analyst import StockAnalyst
    from tests.test_live_v2 import STOCK, make_snapshot

    def _boom(*a, **k):
        raise RuntimeError("自持上下文炸了")

    monkeypatch.setattr(_sc, "build_stock_context", _boom)
    sheet = StockAnalyst._build_facts(STOCK, make_snapshot(), None)
    assert sheet.text, "自持上下文失败不能影响分析事实表"
    assert "自持上下文" not in sheet.text
