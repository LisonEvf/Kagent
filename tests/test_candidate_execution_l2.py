"""L2：剧本允许开仓时，top 可成交入场模板候选进入策略计划池 / allocation。"""

from __future__ import annotations

from kagent.live import api as live_api
from kagent.strategy import gating, regime


def _setup(code: str, name: str, *, score: float = 80.0,
           tradable: bool = True, label: str = "可买", stop: float = 9.2) -> dict:
    return {
        "code": code, "name": name, "kind": "中军蓄势",
        "chg": 2.0, "close": 10.0,
        "entry": 10.0, "entry_zone": [9.9, 10.1],
        "stop": stop, "target": 12.0,
        "risk_reward": 2.5, "score": score,
        "reasons": ["测试候选"],
        "actionability": {
            "level": "TRADABLE" if tradable else "SEALED",
            "label": label, "tradable": tradable,
            "entry_unreachable": not tradable,
        },
    }


def _alternatives(items: list[dict]) -> dict:
    return {
        "items": [], "watch_only": True, "basis": "test",
        "setups": {
            "available": True, "items": items,
            "by_kind": {"中军蓄势": len(items)},
            "coarse_n": len(items), "scanned_n": len(items),
            "passed_n": len(items), "truncated_n": 0,
        },
    }


def test_setup_strategy_plans_filters_untradable_dedups_and_limits():
    items = [
        _setup("300001", "甲", score=99),
        _setup("300002", "乙", score=95),
        _setup("300003", "丙", score=90, tradable=False, label="已封死涨停"),
        _setup("300004", "丁", score=85),
        _setup("300005", "戊", score=80),
    ]
    got = live_api._setup_strategy_plans(
        [{"code": "300001"}], _alternatives(items),
        max_total=0.4, max_new=2, single_pct=0.1, limit=2,
    )
    assert [p["code"] for p in got] == ["300002", "300004"]
    assert all(p["source"] == "setup" for p in got)
    assert all((p.get("actionability") or {}).get("tradable") for p in got)
    assert all(p["kelly"]["pct"] == 0.1 and p["size"]["pct"] == 0.1 for p in got)


def _allowed_ctx():
    rg = regime.Regime(
        state=regime.REGIME_STRUCTURE, label="结构市", desc="测试",
        score=0.8, confidence=0.85, can_open_new=True, max_total=0.5,
    )
    cards = [{"id": "J1", "stance": "ATTACK", "confidence": 0.95, "title": "测试看多"}]
    return rg, cards


def _patch_attach(monkeypatch, alternatives: dict):
    from kagent.memory import history as memory_history
    from kagent.strategy import ledger as signal_ledger

    monkeypatch.setattr(live_api, "_alternatives_for", lambda snap, svc, **kw: alternatives)
    monkeypatch.setattr(live_api.fills_store, "list_fills", lambda: [])
    monkeypatch.setattr(live_api.holdings_store, "list_holdings", lambda: [])
    monkeypatch.setattr(signal_ledger, "freeze", lambda **kw: 0)
    monkeypatch.setattr(memory_history, "stats",
                        lambda **kw: {"kelly_inputs": {"chosen": "prior", "from_ledger": {}}})


def _relock_guard_env(monkeypatch):
    """2026-12-26 起三个分配闸默认开启；测试研究观察态时显式设 0 关回。"""
    for name in ("KAGENT_ALLOC_AUTOMATION", "KAGENT_REGIME_TRUSTED",
                 "KAGENT_SETUP_ALLOC_ENABLED"):
        monkeypatch.setenv(name, "0")
    monkeypatch.delenv("KAGENT_IV_SCORE_ENABLED", raising=False)


def _payload(as_of: str = "2099-01-02") -> dict:
    return {
        "as_of": as_of, "next_trading_day": "2099-01-03",
        "plans": [], "holdings": [], "windows": [], "summary": {},
    }


def test_attach_strategy_adds_setup_plans_and_allocates_when_allowed(monkeypatch):
    # W1 默认安全闸门关闭；这里显式打开旧路径，另见 test_strength_guardrails。
    monkeypatch.setenv("KAGENT_ALLOC_AUTOMATION", "1")
    monkeypatch.setenv("KAGENT_REGIME_TRUSTED", "1")
    monkeypatch.setenv("KAGENT_SETUP_ALLOC_ENABLED", "1")
    items = [_setup("300001", "甲", score=95), _setup("300002", "乙", score=90),
             _setup("300003", "丙", score=99, tradable=False, label="已封死涨停")]
    _patch_attach(monkeypatch, _alternatives(items))
    rg, cards = _allowed_ctx()
    out = live_api.attach_strategy(
        _payload(), {"as_of": "2099-01-02", "hot_concepts": []}, cards,
        {"regime": rg, "service": None},
    )
    pb = out["playbook"]
    codes = [p["code"] for p in out["plans"]]
    assert codes == ["300001", "300002"], codes
    assert pb["can_open_new"] is True and pb["max_total"] > 0
    assert pb["action"] in ("OPEN", "SMALL", "CONFIRM_ONLY")
    assert [a["code"] for a in pb["allocations"]] == ["300001", "300002"]
    assert pb["alternatives"]["watch_only"] is False
    # 真正的分配由 build_playbook 的 max_new/凯利归一化决定；setup 的 size 只是单票上限
    assert sum(a["weight"] for a in pb["allocations"]) <= pb["max_total"] + 1e-9
    assert all(p["playbook_action"] == pb["action"] for p in out["plans"])


def test_attach_strategy_does_not_add_setups_when_playbook_blocked(monkeypatch):
    items = [_setup("300001", "甲", score=95)]
    _patch_attach(monkeypatch, _alternatives(items))
    rg, cards = _allowed_ctx()
    rg.can_open_new = False
    rg.max_total = 0.0
    out = live_api.attach_strategy(
        _payload("2099-01-05"), {"as_of": "2099-01-05", "hot_concepts": []}, cards,
        {"regime": rg, "service": None},
    )
    pb = out["playbook"]
    assert out["plans"] == []
    assert pb["allocations"] == []
    assert pb["alternatives"]["watch_only"] is True
    assert pb["action"] in ("HOLD_ONLY", "NO_TRADE")


def test_attach_strategy_relocked_guard_blocks_everything(monkeypatch):
    """显式关回 0（研究观察态）时，即使有可买 setup，也不生成计划/分配。"""
    _relock_guard_env(monkeypatch)
    items = [_setup("300001", "甲", score=99)]
    _patch_attach(monkeypatch, _alternatives(items))
    out = live_api.attach_strategy(
        _payload(), {"as_of": "2099-01-02", "hot_concepts": []},
        _allowed_ctx()[1], {"regime": _allowed_ctx()[0], "service": None},
    )
    pb = out["playbook"]
    assert out["plans"] == []
    assert pb["allocations"] == []
    assert pb["action"] == "NO_TRADE"
    assert pb["can_open_new"] is False and pb["max_total"] == 0.0
    assert pb["method_guard"]["active"] is True
    assert pb["alternatives"]["watch_only"] is True
    assert out["method_guard"] == pb["method_guard"]


def test_attach_strategy_skips_setup_kline_scan_when_not_allowed(monkeypatch):
    """NO_TRADE/方法闸门关闭时，不能为不会进入分配的 setup 逐只补日K。"""
    from kagent.memory import history as memory_history
    from kagent.strategy import ledger as signal_ledger

    _relock_guard_env(monkeypatch)
    seen: list[bool] = []

    def fake_alternatives(snap, svc, **kw):
        seen.append(bool(kw.get("with_setups")))
        return {"items": [{"name": "候选", "chg": 2.0, "vol_ratio": 1.2}],
                "setups": {"items": []}}

    monkeypatch.setattr(live_api, "_alternatives_for", fake_alternatives)
    monkeypatch.setattr(live_api.fills_store, "list_fills", lambda: [])
    monkeypatch.setattr(live_api.holdings_store, "list_holdings", lambda: [])
    monkeypatch.setattr(signal_ledger, "freeze", lambda **kw: 0)
    monkeypatch.setattr(memory_history, "stats",
                        lambda **kw: {"kelly_inputs": {"chosen": "prior", "from_ledger": {}}})

    rg, cards = _allowed_ctx()
    live_api.attach_strategy(_payload(), {"as_of": "2099-01-03", "hot_concepts": []},
                             cards, {"regime": rg, "service": None})
    assert seen[-1] is False, "默认方法闸门关闭：不应跑模板日K扫描"

    monkeypatch.setenv("KAGENT_ALLOC_AUTOMATION", "1")
    monkeypatch.setenv("KAGENT_REGIME_TRUSTED", "1")
    monkeypatch.setenv("KAGENT_SETUP_ALLOC_ENABLED", "1")
    live_api.attach_strategy(_payload(), {"as_of": "2099-01-04", "hot_concepts": []},
                             cards, {"regime": rg, "service": None})
    assert seen[-1] is True, "开关全开且可开仓：setup 需要模板扫描"


def test_attach_strategy_master_switches_on_but_setup_switch_off_keeps_setups_out(monkeypatch):
    _relock_guard_env(monkeypatch)
    monkeypatch.setenv("KAGENT_ALLOC_AUTOMATION", "1")
    monkeypatch.setenv("KAGENT_REGIME_TRUSTED", "1")
    items = [_setup("300001", "甲", score=99)]
    _patch_attach(monkeypatch, _alternatives(items))
    rg, cards = _allowed_ctx()
    out = live_api.attach_strategy(
        _payload(), {"as_of": "2099-01-02", "hot_concepts": []}, cards,
        {"regime": rg, "service": None},
    )
    pb = out["playbook"]
    assert out["plans"] == [] and pb["allocations"] == []
    assert pb["method_guard"]["active"] is False  # 总闸开了
    assert pb["can_open_new"] is False              # 但无 plan，不能凭 setup 开


def test_apply_setup_kelly_uses_stop_width_and_regime_budget():
    items = [
        _setup("300001", "窄止损", stop=9.6),   # -4%
        _setup("300002", "宽止损", stop=8.0),   # -20%
    ]
    plans = live_api._setup_strategy_plans(
        [], _alternatives(items), max_total=0.5, max_new=2, single_pct=0.1)
    live_api._apply_setup_kelly(
        plans, p_win=0.34, samples=100, kelly_b=2.0,
        regime_budget=0.3, confidence=0.8,
    )
    narrow, wide = plans
    assert narrow["kelly"]["pct"] > 0 and wide["kelly"]["pct"] > 0
    assert narrow["kelly"]["pct"] > wide["kelly"]["pct"], (
        "窄止损应得到更大的凯利仓位；两者不能都写死 single_pct")
    assert narrow["size"]["pct"] == narrow["kelly"]["pct"]
    assert wide["size"]["pct"] == wide["kelly"]["pct"]
    assert wide["kelly"]["pct"] != 0.1
    assert any("入场模板候选" in x for x in narrow["kelly"]["reasons"])
    assert narrow["kelly"]["binding"] != "setup_budget"
