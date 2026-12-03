"""Area 5：事实类裁决通道（conflict 模块）。

覆盖：
- :func:`resolve_fact_conflict`：双方一致 / 甲方成立 / 乙方成立 / 双方皆错 / 权威源不足。
- :func:`recheck_open30_result`：从原始输入独立重算开盘验证裁决，权威源不足抛异常。
- ``node_open_verify``：持仓存在时把裁决记录写入 ``conflict_records``。
"""

from __future__ import annotations

import importlib

import pytest

orch = importlib.import_module("kagent.agents.orchestrator")
from kagent.agents.conflict import (
    ConflictOutcome,
    resolve_fact_conflict,
    recheck_open30_result,
)


# ---------------- resolve_fact_conflict ----------------

def test_resolve_both_agree_and_match() -> None:
    """双方一致且与权威源一致 → BOTH_RIGHT。"""
    c = resolve_fact_conflict("open30_result", "confirmed", "confirmed", "confirmed")
    assert c.outcome is ConflictOutcome.BOTH_RIGHT
    assert c.cross_checked is True


def test_resolve_side_a_wins() -> None:
    """甲方与权威源一致 → SIDE_A。"""
    c = resolve_fact_conflict("open30_result", "falsified", "confirmed", "falsified")
    assert c.outcome is ConflictOutcome.SIDE_A
    assert c.side_a == "falsified"


def test_resolve_side_b_wins() -> None:
    """乙方与权威源一致 → SIDE_B。"""
    c = resolve_fact_conflict("open30_result", "confirmed", "falsified", "falsified")
    assert c.outcome is ConflictOutcome.SIDE_B


def test_resolve_both_wrong() -> None:
    """双方均与权威源不符 → BOTH_WRONG（升级风险类）。"""
    c = resolve_fact_conflict("open30_result", "confirmed", "falsified", "pending")
    assert c.outcome is ConflictOutcome.BOTH_WRONG
    assert "升级" in c.note


def test_resolve_to_dict() -> None:
    """FactConflict.to_dict 序列化完整。"""
    c = resolve_fact_conflict("open30_result", "confirmed", "confirmed", "confirmed")
    d = c.to_dict()
    assert d["outcome"] == "both_right"
    assert d["cross_checked"] is True
    assert d["field"] == "open30_result"


# ---------------- recheck_open30_result ----------------

def test_recheck_confirmed() -> None:
    """板块涨停达标 + 龙头封板达标 → confirmed。"""
    r = recheck_open30_result(
        sector_limit_up=8,
        leader_board_time_ok=True,
        fail_limit_rate=0.1,
        advance_non_main=0.0,
        structure_type="puzhang",
    )
    assert r == "confirmed"


def test_recheck_falsified_by_fail_rate() -> None:
    """炸板率>25% → 证伪。"""
    r = recheck_open30_result(
        sector_limit_up=9,
        leader_board_time_ok=True,
        fail_limit_rate=0.35,
        advance_non_main=0.0,
        structure_type="puzhang",
    )
    assert r == "falsified"


def test_recheck_speculation_skips_sector() -> None:
    """妖股（speculation）不适用板块涨停确认点。"""
    r = recheck_open30_result(
        sector_limit_up=1,
        leader_board_time_ok=True,
        fail_limit_rate=0.05,
        advance_non_main=0.0,
        structure_type="speculation",
    )
    assert r == "confirmed"


def test_recheck_unresolved_when_optional_missing() -> None:
    """板块涨停 + 非主线两个可选参数均缺失 → 抛 ValueError（权威源不足）。"""
    with pytest.raises(ValueError):
        recheck_open30_result(
            sector_limit_up=None,
            leader_board_time_ok=True,
            fail_limit_rate=0.0,
            advance_non_main=None,
            structure_type="puzhang",
        )


# ---------------- node_open_verify 接线 ----------------

def test_open_verify_records_conflict_when_holdings() -> None:
    """持仓存在且**有竞价结论（真实第二源）**时，记一条真正的交叉核验。

    D11-04：旧实现把同一个 ``verdict.result`` 同时当 side_a 与 side_b，
    结果恒为 both_right / cross_checked=True —— 是自证，不是交叉验证。
    现在 side_b 取 AuctionAgent 的竞价结论；两边一致时 outcome=both_right。
    """
    state = {
        "phase": "OPEN_VERIFY",
        "trade_date": "2026-11-25",
        "holdings": [{"code": "600519", "role": "中军"}],
        "sector_limit_up": 8,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.1,
        "advance_non_main": 0.0,
        "structure_type": "puzhang",
        # 竞价阶段也判 confirmed → 与开盘重算一致
        "auction_verdict": {"result": "confirmed"},
    }
    out = orch.node_open_verify(state)
    assert out["conflict_records"]
    rec = out["conflict_records"][0]
    assert rec["cross_checked"] is True
    assert rec["outcome"] == "both_right"


def test_open_verify_single_source_is_not_claimed_as_cross_checked() -> None:
    """无竞价结论时退化为自洽检查，**不得**谎报 cross_checked=True。"""
    state = {
        "phase": "OPEN_VERIFY",
        "trade_date": "2026-11-25",
        "holdings": [{"code": "600519", "role": "中军"}],
        "sector_limit_up": 8,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.1,
        "advance_non_main": 0.0,
        "structure_type": "puzhang",
    }
    out = orch.node_open_verify(state)
    rec = out["conflict_records"][0]
    assert rec["cross_checked"] is False
    assert "单源自洽检查" in rec["note"]


def test_auction_vs_open30_divergence_is_flagged() -> None:
    """竞价看多(confirmed)、开盘重算也 confirmed，但 Open30 判 falsified → 真实分歧。

    这是 D11-04 想要抓的场景：竞价敢做、开盘被打脸，两个 Agent 结论不一致。
    """
    from kagent.agents import conflict as cm

    rec = cm.resolve_fact_conflict(
        field="open30_result", side_a="falsified", side_b="confirmed",
        authoritative_value="confirmed",
    )
    assert rec.outcome == cm.ConflictOutcome.SIDE_B
    assert rec.cross_checked is True


def test_open_verify_unresolved_when_params_missing() -> None:
    """参数全部缺失 → 记 unresolved，不阻断状态机。"""
    state = {
        "phase": "OPEN_VERIFY",
        "trade_date": "2026-11-25",
        "holdings": [{"code": "600519", "role": "中军"}],
        "sector_limit_up": None,
        "leader_board_time_ok": False,
        "fail_limit_rate": 0.0,
        "advance_non_main": None,
        "structure_type": "puzhang",
    }
    out = orch.node_open_verify(state)
    assert out["conflict_records"]
    assert out["conflict_records"][0]["outcome"] == "unresolved"
    assert out["conflict_records"][0]["cross_checked"] is False
