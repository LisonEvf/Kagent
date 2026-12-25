"""验证合同的方向、到期、状态继承与语义约束（防“看起来有验证”）。"""

from __future__ import annotations

import json
from datetime import datetime

from kagent.live.verify import VerificationEngine, evaluate_check
from kagent.live.judgements_parts.counterparts import _build_checks
from kagent.live.narrator import JudgementNarrator


SNAP = {
    "breadth": {"limit_up": 80, "limit_down": 2, "up_ratio": 0.6,
                "median": 0.2, "fail_rate": 0.1},
    "liquidity": {"ratio": 1.2},
    "indexes": [{"code": "000688", "chg": 1.6}],
    "rotation": {"available": False},
}


def test_j1_bull_gets_bullish_checks_not_bearish_text():
    card = {"seq": 1, "title": "主线抱团：芯片", "stance": "ATTACK",
            "next_check": "2026-12-28 09:15"}
    checks = _build_checks(card, SNAP)
    assert checks and all(c["text"].startswith("2026-12-28 09:15") for c in checks)
    assert not any(c["kind"] == "confirm" and "转弱" in c["text"] for c in checks)
    assert {c["key"] for c in checks if c["kind"] == "confirm"} == {
        "j1_tech_hold", "j1_breadth_hold"}


def test_j2_overheat_uses_fail_rate_not_ebb_checks():
    card = {"seq": 2, "title": "情绪过热：高潮", "stance": "DEFEND",
            "next_check": "2026-12-28 10:00"}
    checks = _build_checks(card, SNAP)
    assert any(c["kind"] == "confirm" and c["key"] == "j2_overheat_confirm"
               for c in checks)
    assert not any("跌停" in c["text"] for c in checks)


def test_j2_ebb_checks_are_single_composite_and_resolvable():
    """退潮确认不能要求跌停同时≥40与≥97；应只留一个可判读的复合确认点。"""
    from kagent.live.verify import CONFIRMED, FALSIFIED, verdict_of

    card = {"seq": 2, "title": "情绪退潮：高位兑现", "stance": "DEFEND",
            "next_check": "2026-12-28 10:00"}
    snap = {"breadth": {"limit_up": 29, "limit_down": 94, "median": -1.2,
                        "up_ratio": 0.2, "fail_rate": 0.4},
            "liquidity": {"ratio": 0.92}}
    checks = _build_checks(card, snap)
    assert [c["kind"] for c in checks].count("confirm") == 1
    assert [c["kind"] for c in checks].count("falsify") == 1
    assert "j2_limit_down_heavy" in {c["key"] for c in checks}

    def points(day_snap):
        return [
            {**evaluate_check(c["expr"], day_snap), "kind": c["kind"]}
            for c in checks
        ]

    # 跌停 65 家（不到 97）但中位数仍负 → 应确认，而不是挂起/过期。
    mid = {"breadth": {"limit_up": 40, "limit_down": 65, "median": -0.5},
           "liquidity": {"ratio": 0.9}}
    assert verdict_of(points(mid)) == CONFIRMED
    # 任一缓解事实（跌停腰斩或量能回到 1.0x）→ 证伪。
    calm = {"breadth": {"limit_up": 50, "limit_down": 30, "median": -0.2},
            "liquidity": {"ratio": 1.05}}
    assert verdict_of(points(calm)) == FALSIFIED


def test_j3_intraday_uncomparable_volume_has_no_direction_checks():
    card = {"seq": 3, "title": "盘中量能口径待归一（累计/全天均 0.40x），暂不作方向",
            "stance": "OBSERVE", "next_check": "2026-12-28 10:30"}
    snap = {**SNAP, "liquidity": {"ratio": 0.4,
                                  "ratio_same_time": None}}
    assert _build_checks(card, snap) == []


def test_j3_same_time_volume_uses_same_time_path():
    card = {"seq": 3, "title": "两市同时点收缩 0.60x，降低进攻预期",
            "stance": "DEFEND", "next_check": "2026-12-28 10:30"}
    snap = {**SNAP, "liquidity": {"ratio": 0.4, "ratio_same_time": 0.6}}
    checks = _build_checks(card, snap)
    assert any(c["kind"] == "confirm" and c["expr"].get("path") ==
               "liquidity.ratio_same_time" for c in checks)


def test_any_all_subs_and_unknown_do_not_false_hit_or_miss():
    # 旧生成器写 subs、求值器只读 items → any 静默 miss、all 静默 hit。
    assert evaluate_check({"op": "any", "subs": [
        {"op": "gte", "path": "breadth.limit_up", "value": 10},
        {"op": "gte", "path": "breadth.limit_up", "value": 1000},
    ]}, SNAP)["result"] == "hit"
    assert evaluate_check({"op": "all", "subs": [
        {"op": "gte", "path": "nope.x", "value": 10},
        {"op": "gte", "path": "breadth.limit_up", "value": 10},
    ]}, SNAP)["result"] == "unknown"
    assert evaluate_check({"op": "any", "subs": [
        {"op": "gte", "path": "nope.x", "value": 10},
        {"op": "gte", "path": "breadth.limit_up", "value": 1000},
    ]}, SNAP)["result"] == "unknown"


def test_same_card_direction_change_resets_status(monkeypatch, tmp_path):
    monkeypatch.setenv("KAGENT_VERIFY_STATE", str(tmp_path / "verify.json"))
    eng = VerificationEngine()
    base = {"id": "J-20261225-01", "seq": 1, "confidence": 0.6,
            "checks": [{"kind": "confirm", "key": "x",
                        "text": "2026-12-28 09:15 涨停 ≥10",
                        "expr": {"op": "gte", "path": "breadth.limit_up", "value": 10}}]}
    bear = {**base, "title": "主线转弱", "stance": "DEFEND"}
    snap = {"as_of": "2026-12-28", "breadth": {"limit_up": 20}}
    eng.run(snap, [bear], now=datetime(2026, 12, 28, 9, 20))
    eng.run(snap, [bear], now=datetime(2026, 12, 28, 9, 21))
    assert eng._state["J-20261225-01"]["status"] == "CONFIRMED"

    # 同一 ID 变成相反方向：必须重建基线，不能继承 CONFIRMED。
    bull = {**base, "title": "主线抱团", "stance": "ATTACK",
            "checks": [{"kind": "confirm", "key": "y",
                        "text": "2026-12-28 09:15 涨停 ≥10",
                        "expr": {"op": "gte", "path": "breadth.limit_up", "value": 10}}]}
    eng.run(snap, [bull], now=datetime(2026, 12, 28, 9, 22))
    st = eng._state["J-20261225-01"]
    assert st["status"] == "SUSPENDED"
    assert st["hypothesis_key"] == "1:bull"
    assert st["basis_title"] == "主线抱团"


def test_narrator_rejects_direction_flip_with_valid_numbers():
    card = {"id": "J-20261225-01", "seq": 1, "title": "主线转弱",
            "stance": "DEFEND", "confidence": 0.4}
    fields = {
        "title": "主线转弱：芯片走弱", "claim": "主线转弱，等待确认。",
        "when_trigger": "09:45 看科创50 是否继续走弱。",
        "why": "宽度在收缩，主线转弱。", "how": "次日 09:15 复核宽度。",
    }

    def raw(title):
        return json.dumps({"judgements": [{**fields, "id": card["id"],
                                           "title": title}]}, ensure_ascii=False)

    facts = ["科创50 +15.07%"]
    ok, _, why = JudgementNarrator._validate(None, raw("主线转弱：芯片走弱"),
                                             [card], facts=facts)
    assert ok is True, why
    ok2, _, why2 = JudgementNarrator._validate(None, raw("主线抱团：芯片走强"),
                                               [card], facts=facts)
    assert ok2 is False and why2.startswith("direction:")
