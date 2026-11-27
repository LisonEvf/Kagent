"""A6 数据质量闸门测试（plan §12.6）。

覆盖 plan A6 验收矩阵：
- ``guard()`` 三等级 + 未知值 fail-safe；
- ``RiskAgent.check`` R10：买盘拦截 / 卖盘放行；
- ``force_pending_on_degraded()`` 强制降级 pending。
"""

from __future__ import annotations

import pytest

from kagent.agents.risk import RiskAgent
from kagent.contracts.market import MarketState
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.risk import TradeIntent
from kagent.contracts.verification import VerificationVerdict
from kagent.rules.quality_gate import (
    QualityLevel,
    force_pending_on_degraded,
    guard,
)


# ---------- guard() ----------


@pytest.mark.parametrize(
    "level,allow_pos,allow_confirm",
    [
        ("ok", True, True),
        ("degraded", False, False),
        ("missing", False, False),
        ("garbage", False, False),  # 未知值 fail-safe → missing
        (None, False, False),
    ],
)
def test_guard_matrix(level, allow_pos, allow_confirm):
    qv = guard(level)
    assert qv.allow_new_position is allow_pos
    assert qv.allow_confirm is allow_confirm
    if level == "garbage":
        assert qv.level == QualityLevel.MISSING.value


def test_guard_ok_allows():
    assert guard("ok").allow_new_position is True


# ---------- RiskAgent R10 ----------


@pytest.fixture
def risk() -> RiskAgent:
    return RiskAgent()


def _plan() -> ScenarioPlan:
    """观察池含 600000、base_position_cap=1.0、无 falsify 档（R10 专用）。"""
    return ScenarioPlan(
        base_position_cap=1.0,
        scenarios={},
        watchlist={"L1_market": ["600000"], "L2_sector_core": ["600000"]},
    )


def _market() -> MarketState:
    return MarketState(current_position=0.0, scenario="inline", trend="normal")


def _intent(falsify: str = "跌破关键位止损") -> TradeIntent:
    return TradeIntent(
        code="600000", direction="buy", size_ratio=0.1, falsify=falsify,
    )


def test_r10_buy_allowed_when_ok(risk):
    verdict = risk.check(_intent(), plan=_plan(), market=_market(), data_quality="ok")
    assert verdict.passed, verdict.reasons
    assert not any(b.rule_id == "R10" for b in verdict.blocks)


def test_r10_buy_blocked_when_degraded(risk):
    verdict = risk.check(
        _intent(), plan=_plan(), market=_market(), data_quality="degraded"
    )
    assert not verdict.passed
    ids = [b.rule_id for b in verdict.blocks]
    assert "R10" in ids


def test_r10_buy_blocked_when_missing(risk):
    verdict = risk.check(
        _intent(), plan=_plan(), market=_market(), data_quality="missing"
    )
    assert not verdict.passed
    assert any(b.rule_id == "R10" for b in verdict.blocks)


def test_r10_not_applied_to_sell(risk):
    sell = TradeIntent(code="600000", direction="sell", size_ratio=0.1)
    verdict = risk.check(sell, plan=_plan(), market=_market(), data_quality="degraded")
    assert verdict.passed
    assert not any(b.rule_id == "R10" for b in verdict.blocks)


def test_r10_does_not_suppress_other_blocks(risk):
    # 数据降级（R10）拦截；观察池空（R1 不触发）
    verdict = risk.check(
        _intent(), plan=_plan(), market=_market(), data_quality="degraded"
    )
    assert not verdict.passed
    assert any(b.rule_id == "R10" for b in verdict.blocks)


# ---------- force_pending_on_degraded ----------


def _verdict(result: str) -> VerificationVerdict:
    return VerificationVerdict(stage="open30", hypothesis_id="H-20261125", result=result)


def test_force_pending_ok_unchanged():
    v = force_pending_on_degraded(_verdict("confirmed"), "ok")
    assert v.result == "confirmed"


def test_force_pending_degraded_forced():
    v = force_pending_on_degraded(_verdict("confirmed"), "degraded")
    assert v.result == "pending"


def test_force_pending_missing_forced():
    v = force_pending_on_degraded(_verdict("falsified"), "missing")
    assert v.result == "pending"


def test_force_pending_already_pending():
    v = force_pending_on_degraded(_verdict("pending"), "degraded")
    assert v.result == "pending"
