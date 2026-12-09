"""盘内验证点 + 证实后证伪的成因判定。

## 这组测试在保护什么

用户要求：判断卡「尽量符合时间阶段，尽可能在当前阶段可以验证，而不是都要等到第二天」，
并且「一旦盘面提前证实证伪也要及时更新」；
出现「证实后又证伪」时「要分清是市场发生了变化还是盘中的欺骗」。

原来的问题是所有 ``next_check`` 都指向次日（09:15/10:00/10:30/14:00），
导致今天上午就能证伪的判断硬等到明天。而"证实后反转"如果只记最终证伪，
会丢掉最有价值的信息——**它曾经看起来成立过**。

两个判定必须钉死：
1. 盘内点未到时间/缺数据 → ``pending``/``skipped``，**绝不能算证伪**；
2. 成因判定**先看环境有没有变，再谈是不是被骗**——反过来会习惯性自我安慰。
"""

from __future__ import annotations

import pytest

from kagent.live import intraday_check as ic
from kagent.live import judgement_flips as jf

# ---------------------------------------------------------------- 盘内阶段


def _t(hh, mm):
    from datetime import datetime

    return datetime(2026, 12, 9, hh, mm)


@pytest.mark.parametrize("hh,mm,expect", [
    (9, 20, "auction"),
    (9, 30, "open"),
    (9, 59, "open"),
    (10, 0, "intraday"),
    (12, 0, ""),          # 午休，无阶段
    (13, 0, "intraday"),
    (14, 0, "tail"),
    (8, 0, ""),           # 盘前
    (16, 0, ""),          # 盘后
])
def test_phase_of(hh, mm, expect):
    assert ic.phase_of(_t(hh, mm)) == expect


def test_phase_label_human_readable():
    assert "竞价" in ic.phase_label("auction")
    assert "尾盘" in ic.phase_label("tail")


# ---------------------------------------------------------------- 建点


def test_build_points_covers_every_trading_phase():
    facts = {"limit_up": 100, "ratio": 0.9, "up_ratio": 0.6, "kc_chg": 1.0}
    pts = [p.to_dict() for p in ic.build_points("intraday", facts)]
    phases = {p["phase"] for p in pts}
    assert "auction" in phases
    assert "open" in phases
    assert "intraday" in phases
    assert "tail" in phases


def test_every_point_has_fixed_time_and_refs():
    """每个点必须有明确时刻 + 判据 + 证据字段，否则"当前阶段可验证"是空话。"""
    pts = [p.to_dict() for p in ic.build_points("open", {"limit_up": 100})]
    for p in pts:
        assert p["at"] and ":" in p["at"]
        assert p["criterion"]
        assert p["refs"]


def test_due_points_only_returns_passed_ones():
    pts = [p.to_dict() for p in ic.build_points("open", {"limit_up": 1})]
    due = ic.due_points(pts, _t(10, 0))
    ats = {p["at"] for p in due}
    assert "09:26" in ats and "10:00" in ats
    assert "13:30" not in ats and "14:45" not in ats


# ---------------------------------------------------------------- 求值：不能误判


def test_future_point_is_skipped_not_falsified():
    """**未到时间绝不能算证伪** —— 这是最危险的误判。"""
    p = {"at": "14:45", "phase": "tail", "label": "尾盘"}
    r = ic.evaluate(p, {"limit_up": 100, "limit_up_close": 100}, _t(10, 0))
    assert r["result"] == ic.SKIPPED


def test_missing_data_is_pending_not_miss():
    p = {"at": "10:00", "phase": "open", "label": "动能"}
    r = ic.evaluate(p, {}, _t(10, 30))
    assert r["result"] == ic.PENDING
    assert "缺" in r["note"]


def test_open_point_hit_when_limit_up_holds():
    p = {"at": "10:00", "phase": "open", "label": "动能"}
    r = ic.evaluate(p, {"limit_up": 95, "prev_limit_up": 100}, _t(10, 30))
    assert r["result"] == ic.HIT


def test_open_point_miss_when_volume_dries():
    p = {"at": "10:00", "phase": "open", "label": "动能"}
    r = ic.evaluate(p, {"limit_up": 40, "prev_limit_up": 100}, _t(10, 30))
    assert r["result"] == ic.MISS


def test_tail_point_hit_within_tolerance():
    p = {"at": "14:45", "phase": "tail", "label": "尾盘"}
    r = ic.evaluate(p, {"limit_up": 105, "limit_up_close": 100}, _t(14, 50))
    assert r["result"] == ic.HIT


def test_tail_point_miss_when_far_off():
    p = {"at": "14:45", "phase": "tail", "label": "尾盘"}
    r = ic.evaluate(p, {"limit_up": 40, "limit_up_close": 100}, _t(14, 50))
    assert r["result"] == ic.MISS


def test_unknown_phase_stays_pending():
    p = {"at": "09:26", "phase": "auction", "label": "竞价"}
    r = ic.evaluate(p, {}, _t(9, 40))
    assert r["result"] == ic.PENDING


# ---------------------------------------------------------------- 成因判定


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_FLIPS_PATH", str(tmp_path / "flips.jsonl"))
    yield


def test_structure_change_is_market_shift():
    cause, ev = jf.diagnose({"structure_changed": True,
                             "structure_before": "情绪高潮",
                             "structure_after": "撤退"})
    assert cause == jf.CAUSE_MARKET_SHIFT
    assert "情绪高潮" in ev[0]


def test_limit_up_surge_is_market_shift():
    cause, _ = jf.diagnose({"limit_up_before": 45, "limit_up_after": 91})
    assert cause == jf.CAUSE_MARKET_SHIFT


def test_up_ratio_collapse_is_market_shift():
    cause, _ = jf.diagnose({"up_ratio_before": 0.9, "up_ratio_after": 0.5})
    assert cause == jf.CAUSE_MARKET_SHIFT


def test_amount_collapse_is_market_shift():
    cause, _ = jf.diagnose({"amount_before": 15000, "amount_after": 6000})
    assert cause == jf.CAUSE_MARKET_SHIFT


def test_index_range_is_market_shift():
    cause, _ = jf.diagnose({"index_range_pct": 4.2})
    assert cause == jf.CAUSE_MARKET_SHIFT


def test_no_env_change_is_deception():
    """环境没变却反转 → 诱骗。措辞要如实：说"未观察到换挡级变化"，不是"一定被骗"。"""
    cause, ev = jf.diagnose({"limit_up_before": 100, "limit_up_after": 95,
                             "up_ratio_before": 0.6, "up_ratio_after": 0.58})
    assert cause == jf.CAUSE_DECEPTION
    assert "未观察到" in ev[0]


def test_missing_env_data_is_indeterminate():
    cause, _ = jf.diagnose(None)
    assert cause == jf.CAUSE_INDETERMINATE


def test_market_shift_checked_before_deception():
    """**先看环境，再谈被骗** —— 顺序反了会习惯性把所有反转归为"被骗"。"""
    # 同时具备结构变化与小幅价格回落 → 必须判 market_shift
    cause, _ = jf.diagnose({"structure_changed": True,
                            "limit_up_before": 100, "limit_up_after": 99})
    assert cause == jf.CAUSE_MARKET_SHIFT


def test_lesson_differs_by_cause():
    shift = jf.lesson_for(jf.CAUSE_MARKET_SHIFT)
    dec = jf.lesson_for(jf.CAUSE_DECEPTION)
    assert "加严" not in shift        # 市场变了不该收严判据
    assert "确认条件" in dec          # 被骗才该加确认
    assert shift != dec


# ---------------------------------------------------------------- 记录


def test_record_flip_persists_with_cause():
    row = jf.record_flip("J-20261209-01", as_of="2026-12-09",
                         title="主线抱团", confirmed_at="2026-12-09T10:05:00",
                         confirmed_by=["开盘动能"], falsified_at="2026-12-09T13:40:00",
                         falsified_by=["主线换人"],
                         env_change={"limit_up_before": 100, "limit_up_after": 35})
    assert row["cause"] == jf.CAUSE_MARKET_SHIFT
    assert row["cause_label"] == "市场变了"
    assert row["lesson"]
    assert jf.stats()["total"] == 1


def test_history_filters_by_card():
    jf.record_flip("A", as_of="2026-12-09")
    jf.record_flip("B", as_of="2026-12-09")
    assert len(jf.history("A")) == 1


def test_stats_breakdown_by_cause():
    jf.record_flip("A", as_of="2026-12-09",
                   env_change={"structure_changed": True})
    jf.record_flip("B", as_of="2026-12-09",
                   env_change={"limit_up_before": 100, "limit_up_after": 99})
    st = jf.stats()
    assert st["by_cause"][jf.CAUSE_MARKET_SHIFT] == 1
    assert st["by_cause"][jf.CAUSE_DECEPTION] == 1


# ---------------------------------------------------------------- 时间线检测


def test_detect_from_timeline_finds_confirm_then_falsify():
    tl = [
        {"card_id": "J1", "from": "SUSPENDED", "to": "CONFIRMED", "at": "10:05"},
        {"card_id": "J1", "from": "CONFIRMED", "to": "FALSIFIED", "at": "13:40"},
    ]
    flips = jf.detect_from_timeline(tl)
    assert len(flips) == 1
    assert flips[0]["confirmed_at"] == "10:05"
    assert flips[0]["falsified_at"] == "13:40"


def test_detect_ignores_plain_falsify():
    """一开始就证伪（没有先采信）不算"证实后证伪"。"""
    tl = [{"card_id": "J1", "from": "SUSPENDED", "to": "FALSIFIED", "at": "11:00"}]
    assert jf.detect_from_timeline(tl) == []


def test_detect_handles_multiple_flips():
    tl = [
        {"card_id": "J1", "from": "SUSPENDED", "to": "CONFIRMED", "at": "10:05"},
        {"card_id": "J1", "from": "CONFIRMED", "to": "FALSIFIED", "at": "11:00"},
        {"card_id": "J1", "from": "FALSIFIED", "to": "CONFIRMED", "at": "14:00"},
        {"card_id": "J1", "from": "CONFIRMED", "to": "FALSIFIED", "at": "14:50"},
    ]
    assert len(jf.detect_from_timeline(tl)) == 2