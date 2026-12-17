"""W1：未经验证的方法不得自动进入新仓/模拟买入。"""

from __future__ import annotations

from kagent.strategy import method_switches as ms


_ENV = (
    "KAGENT_ALLOC_AUTOMATION", "KAGENT_REGIME_TRUSTED",
    "KAGENT_SETUP_ALLOC_ENABLED", "KAGENT_IV_SCORE_ENABLED",
    "KAGENT_STRENGTH_SHADOW",
)


def _clear(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


def _pb() -> dict:
    return {
        "action": "OPEN", "action_label": "开仓", "can_open_new": True,
        "max_total": 0.4, "mode": "MAINLINE", "mode_label": "围绕主线低吸",
        "new_positions": {"count": 2, "single_cap": 0.2, "single_pct": 0.2},
        "allocations": [{"code": "300001", "weight": 0.2}],
        "sector_trims": [{"code": "300001"}],
        "sector_exposure": [{"code": "300001"}],
        "alternatives": {"items": [{"code": "300001"}], "watch_only": False},
        "why": ["规则原有理由"], "gaps": [], "hysteresis_held": True,
        "headline": "开仓",
    }


def test_default_switches_are_safe(monkeypatch):
    _clear(monkeypatch)
    s = ms.snapshot()
    assert s == {
        "allocation_automation": False,
        "regime_trusted": False,
        "setup_alloc": False,
        "iv_score": False,
        "shadow": True,
    }
    assert ms.automation_allowed() is False


def test_guard_collapses_automatic_allocation_but_keeps_research_fields(monkeypatch):
    _clear(monkeypatch)
    pb = _pb()
    out = ms.apply_playbook_guard(pb)
    assert out["action"] == "NO_TRADE"
    assert out["can_open_new"] is False
    assert out["max_total"] == 0.0
    assert out["allocations"] == []
    assert out["sector_trims"] == [] and out["sector_exposure"] == []
    assert out["new_positions"] == {"count": 0, "single_cap": 0.0, "single_pct": 0.0}
    assert out["alternatives"]["watch_only"] is True
    assert out["method_guard"]["active"] is True
    assert out["method_guard"]["suppressed"]["action"] == "OPEN"
    assert out["method_guard"]["suppressed"]["allocations_n"] == 1
    assert "研究" in out["headline"]
    assert any("方法闸门" in x for x in out["why"])
    assert out["method_guard"]["switches"] == ms.snapshot()


def test_guard_is_active_if_either_master_switch_is_off(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("KAGENT_ALLOC_AUTOMATION", "1")
    assert ms.apply_playbook_guard(_pb())["method_guard"]["active"] is True

    _clear(monkeypatch)
    monkeypatch.setenv("KAGENT_REGIME_TRUSTED", "1")
    assert ms.apply_playbook_guard(_pb())["method_guard"]["active"] is True


def test_guard_is_noop_only_when_both_master_switches_are_on(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("KAGENT_ALLOC_AUTOMATION", "1")
    monkeypatch.setenv("KAGENT_REGIME_TRUSTED", "1")
    pb = _pb()
    out = ms.apply_playbook_guard(pb)
    assert out["action"] == "OPEN"
    assert out["allocations"] == pb["allocations"]
    assert out["method_guard"]["active"] is False


def test_iv_score_switch_default_off_blocks_even_explicit_evidence(monkeypatch):
    from kagent.strategy.entry_setups import _with_iv_evidence

    _clear(monkeypatch)
    ev = {"entered": True, "score": 5.0, "verdict": "bullish",
          "hits": [{"rule_id": "5★", "rule_name": "放量上涨"}]}
    assert _with_iv_evidence(50.0, ev) == (50.0, "")

    monkeypatch.setenv("KAGENT_IV_SCORE_ENABLED", "1")
    score, why = _with_iv_evidence(50.0, ev)
    assert score > 50.0 and "区间证据" in why


def test_candidate_radar_uses_rejection_reason_when_guard_is_active():
    from kagent.live import candidate_radar

    payload = {"playbook": {
        "action_label": "研究观察 · 自动分配暂停", "max_total": 0.0,
        "can_open_new": False, "alternatives": {"watch_only": True},
        "method_guard": {"active": True},
    }}
    watch_only, blocked, _pb, reason = candidate_radar._playbook_flags(payload)
    assert watch_only is True and blocked is True
    assert "OOS" in reason and "研究观察" in reason
