"""策略层测试（kagent.strategy）：状态判定 / 可执行性 / 凯利 / 门控 / 剧本 / API 接入。

全部离线纯函数，不依赖 opentdx 连接。数值取自 2026-12-02 的真实盘面（已在
DECISIONS D8-01 记录），因此这些用例同时充当「回归护栏」：
一旦有人把「混沌 → 照给买点」的旧行为改回来，这里会直接红。
"""

from __future__ import annotations

import pytest

from kagent.strategy import actionability, gating, kelly, playbook, regime, selection

# ---------------------------------------------------------------- 2026-12-02 真实盘面

BREADTH_1202 = {
    "n": 5580, "up": 3803, "down": 1598, "flat": 179,
    "limit_up": 107, "limit_down": 8, "up_ratio": 0.6815, "limit_up_ratio": 0.0192,
    "amount_yi": 18348.7,
}
BREADTH_CRASH = {
    "n": 5580, "up": 1200, "down": 4200, "flat": 180,
    "limit_up": 18, "limit_down": 45, "up_ratio": 0.215,
    "amount_yi": 15000.0,
}


# ---------------------------------------------------------------- 状态判定

def test_regime_rotation_on_real_1202_data():
    """四因子齐、今日强概念过去 5 日几乎没进过强榜 → 无主线轮动（不是「混沌」）。"""
    rg = regime.classify_regime(
        BREADTH_1202,
        persist_ratio=0.021,
        concentration=0.30,
        streak_max=1,          # 最高 2 连板
        dominance=0.05,
        structure_type="混沌",
    )
    assert rg.state == regime.REGIME_ROTATION
    assert rg.score <= regime.SCORE_ROTATION
    assert rg.can_open_new is True
    assert rg.max_total == regime.REGIME_MAX_TOTAL[regime.REGIME_ROTATION]
    assert any("天数占比 2%" in e for e in rg.evidence)


def test_regime_structure_when_persistent_with_ladder():
    rg = regime.classify_regime(
        BREADTH_1202,
        persist_ratio=0.80,
        concentration=0.75,
        streak_max=4,          # 5 连板
        dominance=0.45,
    )
    assert rg.state == regime.REGIME_STRUCTURE
    assert rg.score >= regime.SCORE_STRUCT
    assert rg.max_total == regime.REGIME_MAX_TOTAL[regime.REGIME_STRUCTURE]


def test_regime_missing_factors_downgrades_not_guesses():
    """一个因子都给不出 → DATA_MISSING，且不许开新仓、总仓压到最小。"""
    rg = regime.classify_regime(BREADTH_1202)
    assert rg.state == regime.REGIME_DATA_MISSING
    assert rg.can_open_new is False
    assert rg.max_total <= 0.15
    assert rg.fallback is True
    assert len(rg.warnings) == 4
    assert rg.confidence <= 0.35


def test_regime_partial_factors_still_decides_but_flags_fallback():
    """只有两个因子时仍能定性，但要标 fallback（仓位由上层降档）。"""
    rg = regime.classify_regime(BREADTH_1202, persist_ratio=0.02, concentration=0.2)
    assert rg.state == regime.REGIME_ROTATION
    assert rg.fallback is True
    assert rg.confidence < 0.75


def test_regime_defense_wins_over_structure():
    """赚钱效应消失时，结构因子再好也不开新仓（防御优先）。"""
    rg = regime.classify_regime(
        BREADTH_CRASH,
        persist_ratio=0.9, concentration=0.9, streak_max=5, dominance=0.5,
        prev_limit_up=120,
    )
    assert rg.state == regime.REGIME_DEFENSE
    assert rg.can_open_new is False
    assert rg.max_total == 0.0


def test_regime_middle_band_uses_breadth():
    """综合分居中时由宽度定性：下跌 → 不开新仓，上涨 → 可做。"""
    down = dict(BREADTH_1202, up=1800, up_ratio=0.323)
    rg_down = regime.classify_regime(down, persist_ratio=0.4, concentration=0.4,
                                    streak_max=1, dominance=0.25)
    assert rg_down.state == regime.REGIME_TREND
    assert rg_down.can_open_new is False
    assert rg_down.max_total <= 0.15

    up = dict(BREADTH_1202, up=4500, up_ratio=0.81)
    rg_up = regime.classify_regime(up, persist_ratio=0.4, concentration=0.4,
                                   streak_max=1, dominance=0.25)
    assert rg_up.state == regime.REGIME_TREND
    assert rg_up.can_open_new is True
    assert rg_up.max_total >= 0.4


# ---------------------------------------------------------------- 可执行性

def test_sealed_limit_up_is_not_tradable():
    ex = actionability.classify_execution(
        code="600410", name="华胜天成", close=26.18, pre_close=23.80,
        high=26.18, open_=24.87, low=23.86, chg=10.0,
        bid_volume=150006, bid_price=26.18, amount=9.6e9,
        entry_zone=(26.05, 26.97),
    )
    assert ex.level == actionability.SEALED
    assert ex.tradable is False
    assert ex.entry_unreachable is True
    assert ex.seal_ratio == pytest.approx(150006 * 26.18 / 9.6e9, rel=1e-2)
    assert "回踩" in ex.next_day_note   # 不追一字，只等开板回踩


def test_sealed_with_capital_outflow_warns_of_bull_trap():
    """封死涨停 + 主力净流出（价涨钱走）→ 次日冲高回落提示（2026-12-02 华胜天成）。"""
    ex = actionability.classify_execution(
        code="600410", name="华胜天成", close=26.18, pre_close=23.80,
        high=26.18, chg=10.0, main_net_yi=-2.04,
    )
    assert ex.level == actionability.SEALED
    assert "-2.04" in ex.next_day_note and "不追" in ex.next_day_note


def test_one_word_board_detected():
    ex = actionability.classify_execution(
        code="002261", name="拓维信息", close=30.70, pre_close=27.91,
        open_=30.70, high=30.70, low=30.70, chg=10.0,
    )
    assert ex.level == actionability.ONE_WORD
    assert ex.tradable is False


def test_limit_up_then_opened_is_tradable_but_flagged():
    ex = actionability.classify_execution(
        code="300339", name="润和软件", close=43.96, pre_close=39.71,
        high=47.65, open_=40.18, low=39.90, chg=10.7,
    )
    assert ex.level == actionability.LIMIT_UP_OPEN
    assert ex.tradable is True


def test_extended_uses_board_cap():
    """创业板 20cm 的延伸线是 14%，主板 10cm 是 7%——同一涨幅在两个板块结论不同。"""
    main = actionability.classify_execution(
        code="600001", name="某主板", close=10.8, pre_close=10.0, high=10.8, chg=8.0)
    gem = actionability.classify_execution(
        code="300001", name="某创业", close=10.8, pre_close=10.0, high=10.8, chg=8.0)
    assert main.level == actionability.EXTENDED      # 8% ≥ 7%
    assert gem.level == actionability.TRADABLE       # 8% < 14%


def test_tradable_plan_with_unreachable_zone():
    """买点上沿高于涨停价 = 该价位不存在 → 即使没封板也算买不到。"""
    ex = actionability.classify_execution(
        code="600001", name="某主板", close=10.2, pre_close=10.0,
        high=10.5, chg=2.0, entry_zone=(10.1, 11.5),
    )
    assert ex.level == actionability.TRADABLE
    assert ex.entry_unreachable is True
    assert ex.tradable is False


def test_missing_quote_is_unknown_not_guessed():
    ex = actionability.classify_execution(
        code="600001", name="x", close=0.0, pre_close=0.0)
    assert ex.level == actionability.UNKNOWN
    assert ex.reasons


# ---------------------------------------------------------------- 凯利

def test_kelly_negative_edge_means_no_trade():
    """p=30%、b=2 → 期望 −0.1R，凯利 ≤ 0 → 仓位 0（不是「小仓」）。"""
    k = kelly.compute(stop_pct=0.08, b=2.0, p_win=0.30, samples=100)
    assert k.edge < 0
    assert k.pct == 0.0
    assert k.binding == "none"


def test_kelly_breakeven_is_no_trade():
    """p=35%、b=2 恰好盈亏平衡（1/(1+b)）→ 也不下注。"""
    k = kelly.compute(stop_pct=0.08, b=2.0, p_win=kelly.min_win_rate(2.0), samples=100)
    assert abs(k.edge) < 1e-9
    assert k.pct == 0.0


def test_kelly_positive_edge_scales_with_win_rate():
    """全凯利随胜率单调递增（硬顶截断后两者可能同为上限，所以比较 kelly_raw）。"""
    weak = kelly.compute(stop_pct=0.08, b=2.0, p_win=0.45, samples=100)
    strong = kelly.compute(stop_pct=0.08, b=2.0, p_win=0.60, samples=100)
    assert weak.edge > 0 and strong.edge > weak.edge
    assert strong.kelly_raw > weak.kelly_raw


def test_kelly_full_formula_recomputable():
    """公式可复算：f* = (b·p − q)/b，仓位 = f*/RR × 折扣，并受上限截断。

    取 b=3、p=0.6 → f*=0.467、RR=10% → 全凯利 467%，用 cap=0.9 观察未截断的折扣结果。
    """
    k = kelly.compute(stop_pct=0.10, b=3.0, p_win=0.60, samples=50,
                      confidence=1.0, fraction=0.5, cap=1.0)
    f_star = (3.0 * 0.6 - 0.4) / 3.0
    assert k.kelly_raw == pytest.approx(f_star / 0.10, rel=1e-3)
    # 硬顶 20% 生效：折扣后的 233% 必须被截断
    assert k.pct == pytest.approx(kelly.MAX_SINGLE_ABS)
    assert k.binding == "cap"


def test_kelly_insufficient_samples_shrinks_to_prior():
    k = kelly.compute(stop_pct=0.08, b=2.0, p_win=0.9, samples=2)
    assert k.sample == "insufficient"
    assert k.p_win < 0.9


def test_kelly_capped_by_single_cap_and_regime_budget():
    k = kelly.compute(stop_pct=0.02, b=3.0, p_win=0.6, samples=100, cap=0.2,
                      regime_budget=0.05)
    assert k.pct <= 0.05
    assert k.binding == "cap"


def test_kelly_hard_ceiling_on_tiny_stop():
    """止损极窄（2.5%）时凯利会放大到几百 %，必须被硬顶截断。"""
    k = kelly.compute(stop_pct=0.005, b=2.0, p_win=0.6, samples=100, cap=0.2)
    assert k.pct <= kelly.MAX_SINGLE_ABS
    assert k.kelly_raw > 1.0          # 原始凯利确实离谱，说明截断真的生效了


def test_kelly_zero_or_negative_stop():
    k = kelly.compute(stop_pct=0.0)
    assert k.pct == 0.0 and k.binding == "none"


def test_estimate_win_rate_from_fills():
    """D11-02：胜率口径统一为 history_stats 的 FIFO 逐笔配对。"""
    fills = [
        {"code": "A", "side": "buy", "price": 10, "shares": 100, "date": "2026-11-20"},
        {"code": "A", "side": "sell", "price": 11, "shares": 100, "date": "2026-11-21"},  # 赢
        {"code": "B", "side": "buy", "price": 10, "shares": 100, "date": "2026-11-20"},
        {"code": "B", "side": "sell", "price": 9, "shares": 100, "date": "2026-11-21"},   # 输
        {"code": "C", "side": "buy", "price": 10, "shares": 100, "date": "2026-11-21"},   # 未平仓
    ]
    p, n = kelly.estimate_win_rate(fills)
    assert p == 0.5 and n == 2
    assert kelly.estimate_win_rate([]) == (None, 0)


def test_estimate_win_rate_uses_fifo_not_average_price():
    """D11-02 回归：旧口径「全历史买入均价 vs 每次卖出」会把下面这笔判错。

    先 10 元买 100 股、再 20 元买 100 股，15 元卖出 100 股：
    - 旧口径：均价 (10+20)/2 = 15 → 卖出 15 元 ≠ 15 元 → 记「输」，且 n 计错；
    - FIFO 口径：先卖最早那批 10 元买入 → (15/10−1) = +50% → 记「赢」。
    """
    fills = [
        {"code": "X", "side": "buy", "price": 10, "shares": 100, "date": "2026-11-18"},
        {"code": "X", "side": "buy", "price": 20, "shares": 100, "date": "2026-11-19"},
        {"code": "X", "side": "sell", "price": 15, "shares": 100, "date": "2026-11-20"},
    ]
    from kagent.strategy.history_stats import pair_fifo

    trades, open_buys = pair_fifo(fills)
    assert len(trades) == 1
    assert trades[0].buy_price == 10.0, "FIFO 必须先配最早那批"
    assert trades[0].ret_pct == pytest.approx(50.0)
    assert open_buys == 1

    p, n = kelly.estimate_win_rate(fills)
    assert p == 1.0 and n == 1


def test_estimate_win_rate_delegates_to_history_stats():
    """确保只剩一个实现：两条路径给出同样的数。"""
    from kagent.strategy.history_stats import trade_stats

    fills = [
        {"code": "A", "side": "buy", "price": 10, "shares": 100, "date": "2026-11-20"},
        {"code": "A", "side": "sell", "price": 12, "shares": 100, "date": "2026-11-21"},
    ]
    st = trade_stats(fills)
    assert kelly.estimate_win_rate(fills) == (st.win_rate, st.paired)


def test_min_win_rate_matches_breakeven():
    assert kelly.min_win_rate(2.0) == pytest.approx(1 / 3)
    assert kelly.min_win_rate(1.0) == pytest.approx(0.5)


# ---------------------------------------------------------------- 门控

def _card(cid, stance, conf, title="t"):
    return {"id": cid, "stance": stance, "confidence": conf, "title": title}


def test_gate_four_observe_one_attack_is_confirm_only():
    """2026-12-02 的真实形态：4 张观望 + 1 张高分看多 → 只做确认。"""
    gate = gating.gate([
        _card("J1", "OBSERVE", 0.372), _card("J2", "OBSERVE", 0.381),
        _card("J3", "OBSERVE", 0.356), _card("J4", "OBSERVE", 0.430),
        _card("J5", "ATTACK", 0.900),
    ])
    assert gate.verdict == gating.VERDICT_CONFIRM_ONLY
    assert gate.factor < 1.0
    assert "4/5" in gate.reason


def test_gate_defend_has_veto():
    """看空卡更确定 → 直接否决，即使同时有看多卡（不看多 ≠ 分歧）。"""
    gate = gating.gate([_card("J1", "DEFEND", 0.85), _card("J2", "ATTACK", 0.70)])
    assert gate.verdict == gating.VERDICT_HOLD_ONLY
    assert gate.factor == 0.0
    assert gate.veto_card == "J1"


def test_gate_conflict_discounts():
    """看多更确定、看空也够强 → 分歧（CONFLICT），仓打折而不是一刀切否决。"""
    gate = gating.gate([_card("J1", "ATTACK", 0.80), _card("J2", "DEFEND", 0.70),
                        _card("J3", "OBSERVE", 0.3)])
    assert gate.verdict == gating.VERDICT_CONFLICT
    assert gate.factor == gating.CONFLICT_DISCOUNT


def test_gate_single_side_defend_holds():
    """只有看空、没有看多 → 只处理持仓。"""
    gate = gating.gate([_card("J1", "DEFEND", 0.70), _card("J2", "OBSERVE", 0.3)])
    assert gate.verdict == gating.VERDICT_HOLD_ONLY


def test_gate_opens_when_consensus():
    gate = gating.gate([_card("J1", "ATTACK", 0.80), _card("J2", "ATTACK", 0.70),
                        _card("J3", "OBSERVE", 0.3)])
    assert gate.verdict == gating.VERDICT_OPEN
    assert gate.factor == 1.0


def test_gate_empty_cards_confirm_only():
    gate = gating.gate([])
    assert gate.verdict == gating.VERDICT_CONFIRM_ONLY


# ---------------------------------------------------------------- 选股

def _member(code="300001", name="测试A", chg=4.0, close=10.4, pre=10.0, **kw):
    row = {"code": code, "name": name, "pre_close": pre, "close": close,
           "open": pre, "high": close, "low": pre, "chg": chg,
           "amount_yi": 8.0, "vol_ratio": 1.8, "main_net_yi": 0.8,
           "chg_5d": 3.0, "chg_20d": 10.0}
    row.update(kw)
    return row


def test_selection_rejects_sealed_and_extended():
    out = selection.build_candidates([
        _member(code="600410", name="华胜天成", chg=10.0, close=26.18, pre=23.80),  # 封板
        _member(code="300002", name="追高票", chg=18.0, close=23.6, pre=20.0),       # 20cm 的 18%
        _member(code="300003", name="好票", chg=4.0, close=10.4, pre=10.0),
    ])
    names = [x["name"] for x in out["items"]]
    assert names == ["好票"]
    assert out["rejected_n"] == 2
    assert any("买不到" in s for s in out["rejected_sample"])


def test_selection_filters_illiquid_and_thin_volume():
    out = selection.build_candidates([
        _member(code="300010", name="没量", amount_yi=0.5),
        _member(code="300011", name="缩量", vol_ratio=0.6),
        _member(code="300012", name="涨透", chg_5d=25.0),
    ])
    assert out["items"] == []
    assert out["rejected_n"] == 3


def test_selection_scoring_prefers_inflow_low_position():
    out = selection.build_candidates([
        _member(code="300020", name="强势高位", main_net_yi=0.9, chg_20d=38.0),
        _member(code="300021", name="低位流入", main_net_yi=0.9, chg_20d=2.0),
    ])
    assert [x["name"] for x in out["items"]] == ["低位流入", "强势高位"]


# ---------------------------------------------------------------- 剧本

def _plan(code, name, *, tradable=True, level="TRADABLE", pct=0.08, kelly_raw=0.2, binding="kelly"):
    return {
        "code": code, "name": name, "chg": 3.0, "close": 10.0,
        "entry": {"zone": [9.9, 10.3]}, "stop": {"price": 9.2, "pct": -7.0}, "rr": 2.0,
        "actionability": {"tradable": tradable, "entry_unreachable": not tradable,
                          "level": level, "label": "已封死涨停" if not tradable else "可买",
                          "reasons": ["收盘封在涨停价"], "next_day_note": "不追"},
        "kelly": {"pct": pct, "kelly_raw": kelly_raw, "binding": binding},
    }


def test_playbook_empty_when_nothing_tradable():
    rg = regime.Regime(state=regime.REGIME_ROTATION, label="无主线轮动", desc="", score=-0.3,
                       confidence=0.7, can_open_new=True, max_total=0.2)
    gate = gating.gate([_card("J1", "ATTACK", 0.9)])
    pb = playbook.build_playbook(
        regime_obj=rg, gate_obj=gate,
        plans=[_plan("600410", "华胜天成", tradable=False, level="SEALED")],
        alternatives={"items": [{"name": "低位流入", "chg": 4.0, "vol_ratio": 1.8}]},
    )
    d = pb.to_dict()
    assert d["action"] == playbook.ACTION_CONFIRM
    assert d["can_open_new"] is False
    assert d["max_total"] == pytest.approx(0.2)
    assert len(d["blocked"]) == 1
    assert any("低位流入" in x for x in d["next_day_plan"])
    assert d["checklist"]


def test_playbook_opens_with_tradable_plan_and_consensus():
    rg = regime.Regime(state=regime.REGIME_STRUCTURE, label="结构市", desc="", score=0.5,
                       confidence=0.8, can_open_new=True, max_total=0.6)
    gate = gating.gate([_card("J1", "ATTACK", 0.8), _card("J2", "ATTACK", 0.75)])
    pb = playbook.build_playbook(
        regime_obj=rg, gate_obj=gate,
        plans=[_plan("300001", "可买票", pct=0.12)],
    )
    d = pb.to_dict()
    assert d["action"] == playbook.ACTION_OPEN
    assert d["can_open_new"] is True
    assert d["max_total"] == pytest.approx(0.6)
    assert any("可买票" in x for x in d["next_day_plan"])


def test_playbook_max_total_never_exceeds_regime_budget():
    """门控折扣只能往下打，不能放大（总仓永远 ≤ 市场状态预算）。"""
    rg = regime.Regime(state=regime.REGIME_ROTATION, label="轮动", desc="", score=-0.3,
                       confidence=0.7, can_open_new=True, max_total=0.2)
    gate = gating.gate([_card("J1", "ATTACK", 0.9)])
    assert gate.factor == 1.0
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gate, plans=[_plan("300001", "x")])
    assert pb.max_total <= rg.max_total


def test_playbook_defense_forbids_open():
    rg = regime.Regime(state=regime.REGIME_DEFENSE, label="防御", desc="", score=-0.5,
                       confidence=0.8, can_open_new=False, max_total=0.0)
    gate = gating.gate([_card("J1", "ATTACK", 0.9)])
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gate,
                                 plans=[_plan("300001", "x")],
                                 holdings=[{"code": "A", "action": "止损离场"}])
    d = pb.to_dict()
    assert d["can_open_new"] is False
    assert d["max_total"] == 0.0
    assert d["action"] in (playbook.ACTION_HOLD, playbook.ACTION_NONE)
    assert any("持仓" in x for x in d["next_day_plan"])


# ---------------------------------------------------------------- API 接入（2026-12-02 真实快照）

def _stub_service():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    snap_path = root / "data" / "cache" / "live" / "market_snapshot.json"
    if not snap_path.exists():
        return None
    snap = json.loads(snap_path.read_text(encoding="utf-8"))

    class Stub:
        def client(self):
            return None   # 无实时连接 → 走「因子缺失降级」路径

        def market_snapshot(self, force: bool = False):
            return snap

        def stock(self, code: str):
            p = root / "data" / "cache" / "live" / f"stock_{code}.json"
            if not p.exists():
                raise FileNotFoundError(code)
            return json.loads(p.read_text(encoding="utf-8"))

        def board_members(self, code: str, count: int = 200):
            return []

    return Stub()


def test_api_action_has_playbook_and_zero_size_for_sealed(monkeypatch):
    stub = _stub_service()
    if stub is None:
        pytest.skip("缺少 2026-12-02 离线快照")
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore

    monkeypatch.setattr(live_api, "_service", stub)
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))

    body = client.get("/api/v2/action").json()
    pb = body["playbook"]
    assert pb["action"] in (playbook.ACTION_CONFIRM, playbook.ACTION_HOLD, playbook.ACTION_NONE)
    assert pb["can_open_new"] is False
    assert pb["max_total"] < 0.30
    assert pb["why"] and pb["gate"]["verdict"]

    sealed = [p for p in body["plans"] if not p["actionability"]["tradable"]]
    assert sealed, "2026-12-02 三只计划标的里应有封板票"
    for p in sealed:
        assert p["kelly"]["pct"] == 0.0
        assert p["kelly"]["binding"] == "untradable"
    # 内部字段必须被剥离，不污染对外契约
    assert all("_stock" not in p for p in body["plans"])
    assert "_rows" not in body

    assert client.get("/api/v2/regime").status_code == 200
    assert client.get("/api/v2/playbook").json()["playbook"]["action"] == pb["action"]