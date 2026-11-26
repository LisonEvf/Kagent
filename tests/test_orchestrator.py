"""Orchestrator 状态机骨架测试（plan §5.1 + Phase 1）。

覆盖：
- 状态机编译通过，recursion_limit=50（防死循环）
- 完整交易日闭环：IDLE → AFTER_HOURS → ... → CLOSE → 终止
- OPEN_VERIFY 分支：risk_halt=True → RISK_HALT（仅减仓建议）
"""

from __future__ import annotations

from kagent.agents import PHASES, RECURSION_LIMIT, invoke_orchestrator


def _base_state() -> dict:
    return {
        "phase": "IDLE",
        "market_snapshot": {},
        "limit_up_pool": [],
        "yesterday_limit_premium": {},
        "review_card": {},
        "structure_hypothesis": {},
        "scenario_plan": {},
        "auction_verdict": {},
        "open30_verdict": {},
        "risk_verdict": {},
        "trade_intent": {},
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
        "cost_used": 0.0,
        "human_confirm": False,
    }


def test_phases_defined():
    """§5.1 全部阶段存在。"""
    for p in ["IDLE", "AFTER_HOURS", "PLAN_READY", "PREMARKET", "AUCTION",
              "OPEN_VERIFY", "INTRADAY", "T_WINDOW", "CLOSE", "RISK_HALT"]:
        assert p in PHASES


def test_recursion_limit_set():
    assert RECURSION_LIMIT == 50


def test_full_day_cycle():
    """完整交易日闭环，终止于 CLOSE。"""
    result = invoke_orchestrator(_base_state())
    assert result["phase"] == "CLOSE"


def test_risk_halt_branch():
    """OPEN_VERIFY 证伪且触发 → RISK_HALT（仅减仓建议）。"""
    from kagent.agents.orchestrator import _open_verify_branch
    state = _base_state()
    state["risk_halt"] = True
    assert _open_verify_branch(state) == "RISK_HALT"
    state["risk_halt"] = False
    assert _open_verify_branch(state) == "INTRADAY"
