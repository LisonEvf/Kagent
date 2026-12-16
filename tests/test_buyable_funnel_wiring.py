"""D15-30 可买标的漏斗接线回归。

覆盖 2026-12-16 评估里确认的 P0 断点：
1. ``selection.build_candidates`` 不再按输入顺序截断前 60 只（全量 229/1873 都要打分）；
2. ``chg_5d/chg_20d`` 进入候选字段，``MAX_GAIN_5D`` 追高过滤真正生效；
3. 模板粗筛拆开：回踩（量比 ≤0.8、chg 允许 > -6%）能经 ``_alternatives_for`` 到
   ``evaluate_setup`` 而不再被 selection 的 ``vol_ratio ≥ 1`` 卡死；
4. ``_setups_for`` 不再按成交额只取前 24，也不再只输出前 5；
5. ``playbook_action`` 写到 plan 上、``watch_only`` 标记、setup 候选进入 monitor。
"""
from __future__ import annotations

from types import SimpleNamespace

from kagent.live import api as live_api
from kagent.live import monitor
from kagent.live.service import _CANDIDATE_FIELDS
from kagent.strategy import entry_setups as es
from kagent.strategy import gating, history_data, playbook, regime, selection

TODAY = "2099-01-02"


def _row(code: str, *, kind: str = "zj", **over) -> dict:
    """构造一只可供 selection / entry_setups 使用的完整候选行。"""
    if kind == "zj":
        base = {
            "code": code, "name": f"中军{code}", "pre_close": 10.0, "close": 10.5,
            "open": 10.1, "high": 10.6, "low": 10.2, "chg": 5.0,
            "amount": 3e8, "amount_yi": 3.0, "vol_ratio": 1.5,
            "turnover": 3.0, "main_net": 1e7, "main_net_yi": 0.1, "mv_yi": 100.0,
            "limit_up_price": 12.0, "chg_5d": 3.0, "chg_20d": 8.0,
        }
    else:
        base = {
            "code": code, "name": f"回踩{code}", "pre_close": 10.1, "close": 10.0,
            "open": 10.05, "high": 10.1, "low": 9.9, "chg": -0.99,
            "amount": 3e8, "amount_yi": 3.0, "vol_ratio": 0.6,
            "turnover": 1.0, "main_net": 2e6, "main_net_yi": 0.02, "mv_yi": 60.0,
            "limit_up_price": 12.1, "chg_5d": -2.0, "chg_20d": 4.0,
        }
    base.update(over)
    return base


def _bars(high: float, *, n: int = 20) -> list[dict]:
    """过去 n 根日 K（不含 today）；enrich_with_kline 只用 high。"""
    return [{"d": f"2098-12-{i + 1:02d}", "h": high} for i in range(n)]


class _FakeClient:
    def __init__(self, klines: dict[str, list[dict]] | None = None) -> None:
        self.klines = klines or {}
        self.calls: list[str] = []

    def stock_kline(self, market, code, period, start=0, count=30):
        self.calls.append(code)
        return self.klines.get(code) or []


class _FakeSvc:
    def __init__(self, klines: dict[str, list[dict]] | None = None,
                 members: list[dict] | None = None) -> None:
        self._client = _FakeClient(klines)
        self._members = members or []
        self.board_calls: list[tuple[str, int]] = []

    def client(self):
        return self._client

    def board_members(self, code, count=500):
        self.board_calls.append((code, count))
        return list(self._members)


# ---------------------------------------------------------------- 1. 不截断

def test_selection_scans_all_rows_and_scoring_beyond_60():
    rows = [_row(f"30{i:04d}", chg_5d=5.0, main_net_yi=0.1 + i * 0.001) for i in range(75)]
    out = selection.build_candidates(rows)
    assert out["scanned_n"] == 75, "前 60 只截断又回来了"
    assert out["passed_n"] == 75
    assert out["rejected_n"] == 0
    assert out["truncated_n"] == 0
    # 展示条数默认仍 5，但 output_truncated_n 明确写出未展示的数量
    assert len(out["items"]) == 5
    assert out["output_truncated_n"] == 70
    # 第 75 只（旧实现看不到）如果改成最高分，应出现在输出里
    rows2 = [dict(r) for r in rows]
    rows2[-1] = _row("300074", main_net_yi=5.0, chg_20d=0.0)
    out2 = selection.build_candidates(rows2)
    assert out2["items"][0]["code"] == "300074"


def test_selection_chg_5d_filter_is_live():
    """chg_5d ≥ 20% 必须被淘汰（此前字段缺 → 规则永不触发）。"""
    out = selection.build_candidates([_row("300010", chg_5d=25.0)])
    assert out["items"] == []
    assert out["rejected_n"] == 1
    assert "涨透" in out["rejected_sample"][0]


# ---------------------------------------------------------------- 2. 候选字段

def test_candidate_rows_carry_chg_5d_20d():
    cands = live_api.candidate_rows([_row("300010")])
    assert cands[0]["chg_5d"] == 3.0
    assert cands[0]["chg_20d"] == 8.0
    assert "chg_5d" in _CANDIDATE_FIELDS and "chg_20d" in _CANDIDATE_FIELDS


def test_batch_change_parses_and_chunks():
    class _QC:
        def __init__(self):
            self.calls = 0

        def stock_quotes_fields(self, pairs, fields):
            self.calls += 1
            return [{"code": c, "change_5d_pct": 1.25, "change_20d_pct": -2.5}
                    for _m, c in pairs]

    c = _QC()
    got = history_data.batch_change([f"{i:06d}" for i in range(81)], c)
    assert c.calls == 2
    assert got["000000"] == {"chg_5d": 1.25, "chg_20d": -2.5}
    assert len(got) == 81
    assert history_data.batch_change(["000001"], None) == {}


# ---------------------------------------------------------------- 3. 粗筛拆分

def test_cheap_setup_candidate_accepts_pullback_and_rejects_non_template():
    assert es.cheap_setup_candidate(_row("300020", kind="pb")) is True
    assert es.cheap_setup_candidate(_row("300021")) is True
    # 缩量 0.6 仍可能是回踩；但若 chg 跌超 -6% 则两个模板都不成立
    assert es.cheap_setup_candidate(
        _row("300022", kind="pb", close=9.3, low=9.2, high=9.5, chg=-7.9)) is False
    # 涨停 / 成交额不足 / 量比缺失 → 不做无谓的日 K
    assert es.cheap_setup_candidate(_row("300023", close=12.0, chg=20.0)) is False
    assert es.cheap_setup_candidate(_row("300024", amount_yi=1.0, amount=1e8)) is False
    assert es.cheap_setup_candidate(_row("300025", vol_ratio=0.0)) is False


def test_setups_for_pullback_is_reachable_without_selection_gate():
    """回踩（vol_ratio=0.6）不能再被 selection 的 vol_ratio≥1 过滤在门外。"""
    rows = [_row("300030", kind="pb")]
    svc = _FakeSvc({"300030": _bars(10.7)})
    out = live_api._setups_for(rows, svc, [{"limit_ups": 3}], today=TODAY)
    assert out["available"] is True
    assert out["passed_n"] == 1, out
    assert out["by_kind"] == {es.PULLBACK: 1}
    assert out["items"][0]["code"] == "300030"
    assert out["items"][0]["kind"] == es.PULLBACK
    assert out["items"][0]["risk_reward"] >= es.MIN_RR


def test_setups_for_removes_24_and_output5_caps():
    rows = [_row(f"30{i:04d}") for i in range(30)]
    svc = _FakeSvc({r["code"]: _bars(11.9) for r in rows})
    out = live_api._setups_for(rows, svc, [{"limit_ups": 5}], today=TODAY)
    assert out["coarse_n"] == 30 and out["scanned_n"] == 30
    assert out["passed_n"] == 30
    assert len(out["items"]) == 30, "rank(limit=5) 仍把命中截成 5 只"
    assert out["output_truncated_n"] == 0
    assert out["truncated_n"] == 0
    assert len(svc.client().calls) == 30


def test_alternatives_for_passes_pullback_through_and_uses_full_member_count():
    """端到端：_alternatives_for 的 rows 不再先过 selection；回踩可进 setups。"""
    rows = [_row("300040", kind="pb")] + [_row(f"30{i:04d}") for i in range(50, 56)]
    snap = {
        "as_of": TODAY,
        "hot_concepts": [{"name": "测试概念", "code": "880001", "limit_ups": 5}],
        "_candidates": rows,
    }
    svc = _FakeSvc(
        {r["code"]: _bars(10.7 if r["code"] == "300040" else 11.9) for r in rows},
        members=[{"code": r["code"]} for r in rows],
    )
    out = live_api._alternatives_for(snap, svc)
    assert svc.board_calls and svc.board_calls[0][1] == live_api.HOT_CONCEPT_MEMBERS
    assert out["hot_members_n"] == len(rows)
    assert out["scanned_n"] == len(rows), "alternatives 的 60 截断应已去掉"
    # 回踩不在 selection 的替代 items 里，但必须在 setups 里
    assert all(x["code"] != "300040" for x in out["items"])
    assert out["setups"]["by_kind"].get(es.PULLBACK) == 1
    assert any(x["code"] == "300040" for x in out["setups"]["items"])
    # 至少有一只旧 24 截断之外的 300055 命中
    assert len(out["setups"]["items"]) >= 7


# ---------------------------------------------------------------- 4. 剧本/观察态

def _card(cid, stance, conf, title="t"):
    return {"id": cid, "stance": stance, "confidence": conf, "title": title}


def _plan(code="300001", *, tradable=True, pct=0.08) -> dict:
    return {
        "code": code, "name": "测试计划", "chg": 3.0, "close": 10.0,
        "entry": {"zone": [9.9, 10.3]}, "stop": {"price": 9.2, "pct": -7.0}, "rr": 2.0,
        "actionability": {"tradable": tradable, "entry_unreachable": not tradable,
                          "level": "TRADABLE" if tradable else "SEALED",
                          "label": "可买" if tradable else "已封死涨停",
                          "reasons": [], "next_day_note": ""},
        "kelly": {"pct": pct, "kelly_raw": 0.2, "binding": "kelly"},
    }


def _alt_item() -> dict:
    return {"name": "候选甲", "chg": 4.0, "vol_ratio": 1.8, "chg_5d": 3.0}


def test_playbook_marks_alternatives_watch_only_when_no_budget():
    rg_def = regime.Regime(state=regime.REGIME_DEFENSE, label="防御", desc="", score=-0.2,
                           confidence=0.7, can_open_new=False, max_total=0.0)
    gate_def = gating.gate([_card("J1", "OBSERVE", 0.3)])
    pb = playbook.build_playbook(
        regime_obj=rg_def, gate_obj=gate_def, plans=[_plan()],
        holdings=[], alternatives={"items": [_alt_item()]},
    )
    d = pb.to_dict()
    assert d["action"] in (playbook.ACTION_HOLD, playbook.ACTION_NONE)
    assert d["can_open_new"] is False and d["max_total"] == 0.0
    assert d["alternatives"]["watch_only"] is True

    rg_ok = regime.Regime(state=regime.REGIME_STRUCTURE, label="结构市", desc="", score=0.8,
                          confidence=0.8, can_open_new=True, max_total=0.6)
    gate_ok = gating.gate([_card("J1", "ATTACK", 0.9)])
    pb2 = playbook.build_playbook(
        regime_obj=rg_ok, gate_obj=gate_ok, plans=[_plan()],
        holdings=[], alternatives={"items": [_alt_item()]},
    )
    d2 = pb2.to_dict()
    assert d2["action"] == playbook.ACTION_OPEN
    assert d2["can_open_new"] is True and d2["max_total"] > 0
    assert d2["alternatives"]["watch_only"] is False


# ---------------------------------------------------------------- 5. monitor 接线

def _setup_item(code: str = "300060") -> dict:
    return {
        "code": code, "name": "模板候选", "kind": es.ZHONGJUN,
        "chg": 4.0, "close": 10.5, "amount_yi": 5.0, "vol_ratio": 1.5,
        "main_net_yi": 0.2, "entry": 10.5, "stop": 9.9, "target": 12.0,
        "risk_reward": 2.5, "score": 88.0, "reasons": [],
        "entry_zone": [10.4, 10.6],
        "actionability": {"tradable": True, "entry_unreachable": False,
                          "level": "TRADABLE", "label": "可买", "reasons": []},
    }


def test_setup_plans_from_payload_shape():
    payload = {"playbook": {
        "action": "SMALL", "can_open_new": True, "max_total": 0.3,
        "new_positions": {"count": 2, "single_cap": 0.1, "single_pct": 0.08},
        "alternatives": {"setups": {"items": [_setup_item()]}},
    }}
    plans = live_api._setup_plans_from_payload(payload, limit=10)
    assert len(plans) == 1
    p = plans[0]
    assert p["code"] == "300060" and p["source"] == "setup"
    assert p["playbook_action"] == "SMALL"
    assert p["entry"]["zone"] == [10.4, 10.6]
    assert p["stop"]["price"] == 9.9 and p["target"]["t1"] == 12.0
    assert p["actionability"]["tradable"] is True


def test_prewarm_adds_setups_only_when_can_open(monkeypatch):
    def payload(action: str, can_open: bool, max_total: float) -> dict:
        return {
            "plans": [_plan("300001")],
            "playbook": {
                "action": action, "can_open_new": can_open, "max_total": max_total,
                "new_positions": {"count": 2, "single_cap": 0.1, "single_pct": 0.08},
                "alternatives": {"setups": {"items": [_setup_item("300060")]}},
            },
        }

    # HOLD_ONLY：只留龙头计划（模板候选只是观察，不进 monitor 逐只拉 svc.stock）
    monkeypatch.setattr(live_api, "action", lambda: payload("HOLD_ONLY", False, 0.0))
    ctx = SimpleNamespace(phase="INTRADAY_MONITOR", plans=[])
    live_api._stage_action_prewarm(ctx)
    assert [p["code"] for p in ctx.plans] == ["300001"]

    # 允许开仓：追加 setup 候选 → 会走 entry_gate 的 7 闸/连续站稳
    monkeypatch.setattr(live_api, "action", lambda: payload("SMALL", True, 0.3))
    ctx2 = SimpleNamespace(phase="INTRADAY_MONITOR", plans=[])
    live_api._stage_action_prewarm(ctx2)
    assert [p["code"] for p in ctx2.plans] == ["300001", "300060"]
    assert ctx2.plans[1]["playbook_action"] == "SMALL"


def test_playbook_action_hold_only_blocks_entry_gate():
    """monitor 以前读到的 playbook_action 永远是 None → ⑦闸门空转；现在能拦住。"""
    from tests.test_monitor import _snap_as_of, _tracker, kinds

    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}, "playbook_action": "HOLD_ONLY"}
    s = monitor_stock(210.0)

    alerts = monitor.evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan],
                              as_of="2026-11-30", entry_tracker=_tracker(3))
    ks = kinds(alerts)
    assert "PLAN_ENTRY" not in ks, "HOLD_ONLY 下不得发可建仓"
    assert "PLAN_BLOCKED" in ks
    blocked = next(a for a in alerts if a["kind"] == "PLAN_BLOCKED")
    assert any("HOLD_ONLY" in w for w in blocked["why"])


def monitor_stock(close: float):
    from tests.test_monitor import make_stock

    s = make_stock(close=close, pre_close=216.0)
    s["quote"].update({"open": 216.0, "close": close})
    return s
