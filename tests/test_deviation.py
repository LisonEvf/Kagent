"""Area 4：执行偏差核对（proxy 路径 + broker 路径）。

覆盖：
- estimate_confirmed_size：confirm/amend/reject 的规模估算。
- compute_deviation_pct：偏差率公式与边界。
- check_execution_deviation（proxy）：confirm/amend/reject、off_plan 双保险、note 标注。
- check_execution_deviation（broker）：真实回单规模覆盖。
- summarize_deviations：偏差率聚合。
"""

from __future__ import annotations

from kagent.contracts.human_decision import HumanDecision
from kagent.contracts.risk import TradeIntent
from kagent.live.deviation import (
    SOURCE_BROKER,
    SOURCE_PROXY,
    compute_deviation_pct,
    estimate_confirmed_size,
    check_execution_deviation,
    summarize_deviations,
)


def _intent(size_ratio=0.3, itype="T_SELL", direction="sell"):
    return TradeIntent(type=itype, direction=direction, size_ratio=size_ratio,
                       target={"code": "600519", "name": "贵州茅台"}, risk_precheck="PASS")


def _decision(action="confirm", approved_by="tester", reason=""):
    return HumanDecision(action=action, target="H-20261120", approved_by=approved_by, reason=reason)


# ---------------- estimate_confirmed_size ----------------

def test_confirm_keeps_size():
    assert estimate_confirmed_size(0.3, "confirm") == 0.3


def test_amend_scales_size():
    assert estimate_confirmed_size(0.3, "amend", 0.5) == 0.15


def test_reject_zero():
    assert estimate_confirmed_size(0.3, "reject") == 0.0


def test_unknown_action_confirms():
    assert estimate_confirmed_size(0.3, "noop") == 0.3


# ---------------- compute_deviation_pct ----------------

def test_deviation_positive():
    assert compute_deviation_pct(0.3, 0.45) == 0.5


def test_deviation_negative():
    assert compute_deviation_pct(0.3, 0.15) == -0.5


def test_deviation_exact_match():
    assert compute_deviation_pct(0.3, 0.3) == 0.0


def test_deviation_zero_suggested():
    assert compute_deviation_pct(0.0, 0.0) == 0.0
    assert compute_deviation_pct(0.0, 0.1) == 1.0


# ---------------- proxy 路径 ----------------

def test_proxy_confirm_no_deviation():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"))
    assert d.source == SOURCE_PROXY
    assert d.suggested_size == 0.3
    assert d.confirmed_size == 0.3
    assert d.deviation_pct == 0.0
    assert d.off_plan is False
    assert "估算" in d.note and "proxy" in d.note


def test_proxy_amend_deviation():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("amend"), amend_factor=0.5)
    assert d.confirmed_size == 0.15
    assert d.deviation_pct == -0.5
    assert d.human_decision == "amend"


def test_proxy_reject_full_deviation():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("reject"))
    assert d.confirmed_size == 0.0
    assert d.deviation_pct == -1.0


def test_proxy_off_plan_flag():
    """off_plan 双保险：不在观察池 → off_plan=True（即便 R1 已拦）。"""
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), in_pool=False)
    assert d.off_plan is True


def test_proxy_off_plan_clean_when_in_pool():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), in_pool=True)
    assert d.off_plan is False


def test_proxy_t_buy_direction():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(itype="T_BUY", direction="buy"),
                                  decision=_decision("confirm"))
    assert d.suggested_action == "T_BUY"


# ---------------- broker 路径 ----------------

def test_broker_real_fill():
    """broker 路径：confirmed_size 来自真实回单覆盖。"""
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), source=SOURCE_BROKER,
                                  confirmed_size_override=0.32)
    assert d.source == SOURCE_BROKER
    assert d.confirmed_size == 0.32
    assert "真实" in d.note
    assert d.deviation_pct == 0.0667


def test_broker_zero_fill():
    """broker 路径：成交回单为空（confirmed=0）。"""
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), source=SOURCE_BROKER,
                                  confirmed_size_override=0.0)
    assert d.confirmed_size == 0.0
    assert d.deviation_pct == -1.0


def test_broker_off_plan():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), source=SOURCE_BROKER,
                                  in_pool=False, confirmed_size_override=0.3)
    assert d.off_plan is True


# ---------------- summarize_deviations ----------------

def test_summarize_empty():
    s = summarize_deviations([])
    assert s["n"] == 0
    assert s["deviation_rate"] == 0.0
    assert s["clean"] is True


def test_summarize_mixed():
    rows = [
        check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm")),  # dev 0
        check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("amend"), amend_factor=0.5),  # dev -0.5
    ]
    s = summarize_deviations(rows)
    assert s["n"] == 2
    assert s["deviation_rate"] == 0.25  # (0 + 0.5) / 2
    assert s["off_plan"] == 0
    assert s["clean"] is False


def test_summarize_counts_off_plan():
    rows = [
        check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), in_pool=False),
        check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"), in_pool=True),
    ]
    s = summarize_deviations(rows)
    assert s["off_plan"] == 1
    assert s["clean"] is False


def test_to_dict_roundtrip():
    d = check_execution_deviation(date="2026-11-20", intent=_intent(),
                                  decision=_decision("confirm"))
    dd = d.to_dict()
    assert dd["date"] == "2026-11-20"
    assert dd["source"] == SOURCE_PROXY
    assert set(dd) == {
        "date", "suggested_action", "human_decision", "suggested_size",
        "confirmed_size", "deviation_pct", "off_plan", "source", "note",
    }
