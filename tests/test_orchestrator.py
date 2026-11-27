"""Orchestrator 状态机骨架测试（plan §5.1 + Phase 1）。

覆盖：
- 状态机编译通过，recursion_limit=50（防死循环）
- 完整交易日闭环：IDLE → AFTER_HOURS → ... → CLOSE → 终止
- OPEN_VERIFY 分支：risk_halt=True → RISK_HALT（仅减仓建议）
- B1/C1：状态通道接线（声明键不丢、未知键报错、节点产出能回读）
"""

from __future__ import annotations

import ast

import pytest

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
        # A-07：完整交易日闭环默认已人工确认预案（happy path）
        "human_confirm": True,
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


# ---------- B1/C1：状态通道接线（AUDIT 2026-11-26 §8.1）----------


def test_unknown_keys_rejected():
    """B1：未知状态键会被 LangGraph 静默丢弃，必须显式报错。"""
    from kagent.agents.state import _validate_initial
    with pytest.raises(ValueError, match="未知状态键"):
        _validate_initial({"phase": "IDLE", "not_a_real_key": 1})


def test_invoke_rejects_unknown_keys():
    """B1：invoke_orchestrator 入口拒绝未知键。"""
    with pytest.raises(ValueError):
        invoke_orchestrator({"phase": "IDLE", "bogus_key": 1})


def test_declared_keys_survive_full_cycle():
    """B1：声明的输入键在整条状态机中不被丢弃（修复前 sector_anomalies 被丢）。"""
    result = invoke_orchestrator(
        {"phase": "IDLE", "market_snapshot": {"x": 1}, "size_bias_minutes": 35}
    )
    assert result["market_snapshot"] == {"x": 1}
    assert result["size_bias_minutes"] == 35


def test_journal_entry_flows_through():
    """B1：node_close 写 journal_entry/deviation_records，修复前被 LangGraph 丢弃。"""
    result = invoke_orchestrator(
        {"phase": "IDLE", "market_snapshot": {}, "trade_date": "2026-11-25",
         "human_confirm": True}  # A-07：需人工确认预案才进入盘前
    )
    assert result["phase"] == "CLOSE"
    assert "journal_entry" in result
    assert "deviation_records" in result


def test_all_node_writes_declared_in_state():
    """B1 回归门禁：orchestrator 各节点写入的键都必须声明在 AgentState 中。

    解析 orchestrator.py 中节点输出字典 ``out["x"] = ...``（``out`` 为 Name、
    ctx=Store）的所有字符串键，断言它们都在 ``AgentState.__annotations__`` 里
    （否则会被 LangGraph 静默丢弃，回到"空转"）。只扫描该模式，避免把 PHASES
    / config 等非状态字面量误判为状态键。
    """
    import importlib

    orch_mod = importlib.import_module("kagent.agents.orchestrator")
    from kagent.agents.state import AgentState

    src = ast.parse(open(orch_mod.__file__, encoding="utf-8").read())
    declared = set(AgentState.__annotations__)
    written: set[str] = set()

    for node in ast.walk(src):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if isinstance(node.value, ast.Name) and node.value.id == "out":
                slice_ = node.slice
                if isinstance(slice_, ast.Constant) and isinstance(slice_.value, str):
                    written.add(slice_.value)

    undeclared = written - declared
    assert not undeclared, f"节点写入但 AgentState 未声明（会被丢弃）：{sorted(undeclared)}"
