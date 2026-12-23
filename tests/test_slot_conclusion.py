"""时段结论（slot_conclusion）验收测试。

## 守什么

用户原话：「目前项目各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况
和判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」。

所以这里锁四件事：

1. **结论化**：verdict / headline / 现在做 / 现在不做 / 依据 来自当时的
   playbook + 门控 + 结构·情绪·量能，而不是通用规则清单；
2. **按段存档并冻结**：时段切换 / 过期 → frozen，之后的观察改不动它；
3. **回看读当时那份**：``day(date).slots[slot].conclusion`` 是冻结时的那份结论；
4. **没跑过就是 unobserved**：不造假结论；缺 playbook 就如实说「数据不足」。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from kagent.live import slot_conclusion as sc

DATE = "2026-12-17"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_SLOT_CONCLUSION_DIR", str(tmp_path / "slot_conclusion"))
    sc.reset_for_tests()
    yield
    sc.reset_for_tests()


# ---------------------------------------------------------------- 造数据


def _t(h: int, m: int, s: int = 0) -> datetime:
    return datetime(2026, 12, 17, h, m, s)


def _market(**over) -> dict:
    m = {
        "structure": {
            "type": "撤退",
            "reasons": ["炸板率 38% >25%（炸板 30 家 / 触板 80 家）：盘中赚钱效应被打掉"],
        },
        "sentiment": {
            "available": True, "phase": "cooling", "score": 40.0,
            "metrics": {"promotion_rate": 22.86, "loss_effect": -2.18},
        },
        "breadth": {
            "up_ratio": 0.4884, "limit_up": 50, "limit_down": 25,
            "fail_rate": 0.375, "touched_limit": 80,
            "promotion_rate": 22.86, "loss_effect": -2.18,
        },
        "liquidity": {"ratio": 0.89, "amount_yi": 13604.1},
        "size_bias": {"spread": 0.36, "state": "BALANCED"},
    }
    m.update(over)
    return {"market": m, "as_of": DATE,
            "focus": {"items": [{"code": "300903", "name": "科翔股份"}],
                      "summary": {"n": 1}}}


def _plan(code="300620", name="光库科技", tradable=True) -> dict:
    return {
        "code": code, "name": name,
        "entry": {"zone": [207.37, 214.66]},
        "stop": {"price": 186.31},
        "target": {"t1": 250.0, "t2": 280.0},
        "rr": 2.0,
        "actionability": {"tradable": tradable,
                          "label": "可买" if tradable else "已封死涨停",
                          "reasons": [] if tradable else ["收盘封在涨停价"]},
        "kelly": {"pct": 0.2},
    }


def _payload(*, action="CONFIRM_ONLY", can_open=True, max_total=0.087,
             count=1, single=0.0609, holdings=None, plans=None,
             allocations=None, blocked=None) -> dict:
    pb = {
        "action": action,
        "action_label": {"OPEN": "开仓", "SMALL": "小仓试错", "CONFIRM_ONLY": "只做确认",
                         "HOLD_ONLY": "只处理持仓", "NO_TRADE": "不开新仓"}.get(action, action),
        "can_open_new": can_open,
        "max_total": max_total,
        "new_positions": {"count": count, "single_cap": 0.1, "single_pct": single},
        "gate": {"verdict": "CONFIRM_ONLY" if action == "CONFIRM_ONLY" else "OPEN",
                 "label": "只做确认，不开新仓", "factor": 0.35,
                 "reason": "观望卡 4/5（80% ≥ 60%）→ 只做确认"},
        "regime": {"state": "TREND", "label": "震荡 · 同步性居中",
                   "confidence": 0.585, "max_total": 0.25},
        "allocations": allocations if allocations is not None else
        [{"code": "300620", "name": "光库科技", "weight": 0.0609, "kelly_pct": 0.2}],
        "blocked": blocked if blocked is not None else
        [{"code": "002268", "name": "电科网安", "label": "已封死涨停"}],
        "why": ["市场状态：震荡 · 同步性居中"],
        "next_day_plan": ["光库科技：买点 207.37–214.66，止损 186.31"],
    }
    return {
        "as_of": DATE,
        "trading": False,
        "next_trading_day": "2026-12-18",
        "playbook": pb,
        "plans": plans if plans is not None else [_plan()],
        "holdings": holdings if holdings is not None else [],
        "windows": [],
        "candidate_radar": {},
    }


# ---------------------------------------------------------------- ① 结论化


def test_build_conclusion_grounded_in_market_and_playbook():
    c = sc.build(_payload(), _market(), slot="close", now=_t(15, 22))
    assert c["slot"] == "close" and c["slot_label"] == "收盘复盘"
    assert c["verdict"] == "只做确认" and c["tone"] == "confirm"
    assert "只做确认" in c["headline"]
    assert "总仓 ≤9%" in c["headline"] and "1 只" in c["headline"]
    assert "2026-12-18" in c["scope"]
    # 依据来自当下快照 / playbook 字段（不是写死文案）
    by = {b["k"]: b for b in c["basis"]}
    assert by["结构参考"]["v"] == "撤退"
    assert "炸板率 38%" in by["结构参考"]["note"]
    assert by["情绪"]["v"].startswith("退潮")
    assert by["量能"]["v"] == "0.89x"
    assert "涨停 50 / 跌停 25" in by["宽度"]["v"]
    assert by["门控"]["v"] == "只做确认，不开新仓"
    assert "总仓 ≤9%" in by["仓位"]["v"]
    assert c["numbers"]["fail_rate"] == 0.375
    assert c["numbers"]["max_total"] == 0.087


def test_do_and_avoid_are_current_conclusions():
    c = sc.build(_payload(), _market(), slot="close", now=_t(15, 22))
    do = "\n".join(c["do"])
    avoid = "\n".join(c["avoid"])
    assert "当前空仓" in do
    assert "光库科技" in do and "207.37–214.66" in do and "186.31" in do
    assert "6.1%" in do, "首笔仓位应读 allocations 的真实权重（不是硬编码 20%）"
    assert "电科网安" in avoid and "不接封死涨停" in avoid
    assert "总仓不超过 9%" in avoid
    assert "确认前先手开仓" in avoid
    assert "退潮" in avoid
    # 通用阈值清单的措辞不应原样出现在结论的 do 里（那是折叠的规则底稿）
    assert "高开家数 ≥50%" not in do


def test_slot_specific_line_uses_live_facts():
    c = sc.build(_payload(), _market(), slot="open30", now=_t(9, 45))
    assert any("炸板率 38% 已超 25%" in x for x in c["do"])
    c2 = sc.build(_payload(), _market(breadth={"open_ratio": 0.3}), slot="auction",
                  now=_t(9, 20))
    assert any("不足一半" in x for x in c2["do"])
    c3 = sc.build(_payload(), _market(), slot="t_window", now=_t(14, 30))
    assert any("尾盘" in x for x in c3["do"])


def test_open30_empty_holdings_never_says_reduce_position():
    """空仓时不能一边写“当前空仓”，一边写“先减仓”。"""
    c = sc.build(_payload(holdings=[]), _market(), slot="open30", now=_t(9, 45))
    do = "\n".join(c["do"])
    assert "当前空仓" in do
    assert "先减仓" not in do
    assert "停止开新仓" in do


def test_open30_with_holdings_still_says_reduce():
    holdings = [{"code": "300308", "name": "中际旭创", "action": "持有",
                 "reason": "浮盈", "stop": 480.0}]
    c = sc.build(_payload(holdings=holdings), _market(), slot="open30", now=_t(9, 45))
    assert any("先减仓" in x for x in c["do"])


def test_intraday_static_ratio_is_not_labeled_shrink_or_given_impossible_target():
    """0.17x 是累计/全天均时，标题/依据不能叫缩量。"""
    c = sc.build(_payload(), _market(liquidity={"ratio": 0.17, "amount_yi": 2405}),
                 slot="open30", now=_t(9, 45))
    assert "缩量" not in c["headline"]
    by = {b["k"]: b for b in c["basis"]}
    assert by["量能"]["v"] == "0.17x"
    assert "非同时点" in by["量能"]["note"] and "缩量" not in by["量能"]["note"]


@pytest.mark.parametrize("action,tone", [
    ("OPEN", "attack"), ("SMALL", "probe"), ("CONFIRM_ONLY", "confirm"),
    ("HOLD_ONLY", "hold"), ("NO_TRADE", "none"),
])
def test_action_maps_to_verdict_tone(action, tone):
    p = _payload(action=action, can_open=action in ("OPEN", "SMALL", "CONFIRM_ONLY"),
                 max_total=0.3 if action in ("OPEN", "SMALL") else 0,
                 allocations=[] if action != "CONFIRM_ONLY" else None,
                 plans=[] if action != "CONFIRM_ONLY" else None)
    c = sc.build(p, _market(), slot="intraday", now=_t(10, 30))
    assert c["tone"] == tone
    assert c["verdict"]
    assert c["do"] and c["avoid"]


def test_open_headline_says_can_open():
    p = _payload(action="OPEN", max_total=0.4, count=2, single=0.2)
    c = sc.build(p, _market(), slot="open30", now=_t(9, 40))
    assert "可开仓" in c["headline"]
    assert "最多 2 只" in c["headline"]


def test_hold_only_says_no_new_position():
    p = _payload(action="HOLD_ONLY", can_open=False, max_total=0, allocations=[],
                 plans=[], holdings=[{"code": "300308", "name": "中际旭创",
                                      "action": "持有", "reason": "浮盈 +5%",
                                      "stop": 480.0}])
    c = sc.build(p, _market(), slot="intraday", now=_t(11, 0))
    assert c["tone"] == "hold"
    assert "不开新仓" in c["headline"]
    assert any("不挂新单" in x for x in c["do"])
    assert any("中际旭创 止损 480" in x for x in c["do"])


def test_holdings_stop_action_is_first():
    holdings = [{"code": "300308", "name": "中际旭创", "action": "止损离场",
                 "reason": "跌破止损位 480.00", "stop": 480.0}]
    c = sc.build(_payload(holdings=holdings), _market(), slot="intraday", now=_t(10, 30))
    assert "持仓先处理" in c["do"][0]
    assert "中际旭创" in c["do"][0] and "止损离场" in c["do"][0]


def test_missing_playbook_is_honest():
    c = sc.build({"as_of": DATE}, {"market": {}}, slot="close", now=_t(15, 22))
    assert c["verdict"] == "数据不足"
    assert "数据不足" in c["headline"]
    assert c["do"] and c["avoid"]
    assert c["tone"] == "unknown"


def test_build_is_deterministic_and_marks_version():
    p, b = _payload(), _market()
    a = sc.build(p, b, slot="close", now=_t(15, 22))
    a2 = sc.build(p, b, slot="close", now=_t(15, 22))
    assert a == a2
    assert a["version"] == 1
    assert a["date"] == DATE


@pytest.mark.parametrize("slot", list(sc.SLOT_IDS))
def test_all_six_slots_have_meta_and_do(slot):
    c = sc.build(_payload(), _market(), slot=slot, now=_t(10, 0))
    assert c["slot"] == slot
    assert c["slot_label"] == sc._BY_ID[slot]["label"]
    assert c["time"]
    assert c["do"], f"{slot} 应该有可执行的结论条目"


# ---------------------------------------------------------------- ② 存档 / 冻结


def test_observe_stores_and_slot_switch_freezes_previous():
    c1 = sc.build(_payload(), _market(), slot="auction", now=_t(9, 20))
    c2 = sc.build(_payload(action="NO_TRADE", can_open=False, max_total=0,
                           allocations=[], plans=[]),
                  _market(), slot="open30", now=_t(9, 35))
    r1 = sc.observe(DATE, "auction", c1, now=_t(9, 25))
    assert r1["ignored"] is False
    r2 = sc.observe(DATE, "open30", c2, now=_t(9, 35))
    assert "auction" in r2["frozen"]
    d = sc.day(DATE, now=_t(9, 36))
    assert d["exists"] is True
    assert d["slots"]["auction"]["state"] == "frozen"
    assert d["slots"]["auction"]["frozen_at"] == "2026-12-17T09:35:00"
    assert d["slots"]["auction"]["frozen_reason"] in ("slot_expired", "slot_changed")
    # 回看读到的就是当时那份结论，而不是此刻的
    assert d["slots"]["auction"]["conclusion"]["verdict"] == "只做确认"
    assert d["slots"]["open30"]["state"] == "live"
    assert d["slots"]["open30"]["conclusion"]["verdict"] == "不开新仓"
    assert len(d["slot_status"]) == 6


def test_frozen_slot_is_immutable_and_late_old_obs_does_not_freeze_current():
    c1 = sc.build(_payload(), _market(), slot="auction", now=_t(9, 20))
    c2 = sc.build(_payload(), _market(), slot="open30", now=_t(9, 35))
    sc.observe(DATE, "auction", c1, now=_t(9, 20))
    sc.observe(DATE, "open30", c2, now=_t(9, 35))

    # 迟到的一次 auction 观察 → ignored；且不能把正在 live 的 open30 误冻掉
    r = sc.observe(DATE, "auction", c2, now=_t(9, 40))
    assert r["ignored"] is True
    d = sc.day(DATE, now=_t(9, 41))
    assert d["slots"]["auction"]["conclusion"]["verdict"] == "只做确认"
    assert d["slots"]["open30"]["state"] == "live"
    assert d["slots"]["auction"]["frozen_at"] == "2026-12-17T09:35:00"


def test_expired_live_slot_auto_frozen_on_read():
    c = sc.build(_payload(), _market(), slot="auction", now=_t(9, 20))
    sc.observe(DATE, "auction", c, now=_t(9, 20))
    d = sc.day(DATE, now=_t(9, 31))
    rec = d["slots"]["auction"]
    assert rec["state"] == "frozen" and rec["frozen_reason"] == "slot_expired"
    assert rec["conclusion"]["verdict"] == "只做确认"


def test_unobserved_slots_are_not_fake_conclusions():
    d = sc.day(DATE, now=_t(9, 20))
    assert d["exists"] is False
    assert d["slots"] == {}
    assert len(d["slot_status"]) == 6
    assert all(s["state"] == "unobserved" for s in d["slot_status"])
    assert all(s["headline"] is None for s in d["slot_status"])


def test_revisions_only_when_verdict_or_headline_changes():
    c1 = sc.build(_payload(), _market(), slot="intraday", now=_t(10, 30))
    c2 = dict(c1, at="2026-12-17T10:31:00")
    c3 = dict(c1, headline="市场变了 → 不开新仓", verdict="不开新仓", tone="none")
    sc.observe(DATE, "intraday", c1, now=_t(10, 30))
    sc.observe(DATE, "intraday", c2, now=_t(10, 31))
    sc.observe(DATE, "intraday", c3, now=_t(10, 32))
    d = sc.day(DATE, now=_t(10, 33))
    rec = d["slots"]["intraday"]
    assert rec["observations"] == 3
    assert len(rec["revisions"]) == 2
    assert rec["revisions"][0]["verdict"] == "只做确认"
    assert rec["revisions"][1]["verdict"] == "不开新仓"
    assert rec["conclusion"]["verdict"] == "不开新仓"


def test_archive_persisted_and_dates_listed():
    c = sc.build(_payload(), _market(), slot="close", now=_t(15, 5))
    sc.observe(DATE, "close", c, now=_t(15, 5))
    assert sc._path(DATE).exists()
    import json

    raw = json.loads(sc._path(DATE).read_text(encoding="utf-8"))
    assert raw["date"] == DATE and "close" in raw["slots"]
    assert sc.dates() == [DATE]
    assert sc.latest_date() == DATE


def test_observe_from_action_uses_current_slot():
    r = sc.observe_from_action(_payload(), _market(), now=_t(15, 5))
    assert r["slot"] == "close" and r["ignored"] is False
    d = sc.day(DATE, now=_t(15, 6))
    rec = d["slots"]["close"]
    assert rec["state"] == "live"
    assert rec["conclusion"]["slot"] == "close"
    assert rec["conclusion"]["verdict"] == "只做确认"
    # 存进去的结论有完整五件套
    for k in ("verdict", "headline", "do", "avoid", "basis"):
        assert rec["conclusion"][k]


def test_observe_out_of_any_slot_is_ignored():
    r = sc.observe_from_action(_payload(), _market(), now=_t(18, 0))
    assert r["ignored"] is True and r["slot"] is None
    assert sc.day(DATE)["exists"] is False


def test_manual_freeze():
    c = sc.build(_payload(), _market(), slot="close", now=_t(15, 5))
    sc.observe(DATE, "close", c, now=_t(15, 5))
    out = sc.freeze(DATE, slot="close", now=_t(15, 10))
    assert out["frozen"] == ["close"]
    d = sc.day(DATE, now=_t(15, 11))
    assert d["slots"]["close"]["state"] == "frozen"
    assert d["slots"]["close"]["frozen_reason"] == "manual"


def test_slot_of_matches_watch_archive_times():
    assert sc.slot_of(_t(8, 40)) == "premarket"
    assert sc.slot_of(_t(9, 20)) == "auction"
    assert sc.slot_of(_t(9, 45)) == "open30"
    assert sc.slot_of(_t(13, 30)) == "intraday"
    assert sc.slot_of(_t(14, 30)) == "t_window"
    assert sc.slot_of(_t(16, 0)) == "close"
    assert sc.slot_of(_t(18, 0)) is None


# ---------------------------------------------------------------- ③ 接线


def test_pulse_stage_registered_after_watch_archive():
    from kagent.live import api

    names = [s.name for s in api.PULSE_STAGES]
    assert "slot_conclusion" in names
    assert names.index("slot_conclusion") > names.index("watch_archive")
    st = next(s for s in api.PULSE_STAGES if s.name == "slot_conclusion")
    assert st.fault_scope is not None, "记录失败不应拖垮脉冲"


def test_stage_slot_conclusion_is_wired(monkeypatch):
    from kagent.live import api

    called = {}
    monkeypatch.setattr(api, "API_TEST_MODE", False)
    monkeypatch.setattr(api, "action", lambda: {"as_of": DATE, "plans": [], "holdings": []})
    monkeypatch.setattr(sc, "observe_from_action",
                        lambda payload, bootstrap=None, **kw: called.update(kw) or {"ok": True})

    ctx = api.PulseContext(phase="AUCTION", snap={}, data={}, as_of=DATE, plans=[])
    api._stage_slot_conclusion(ctx)
    assert called and called.get("date") == DATE


def test_stage_is_noop_in_api_test_mode(monkeypatch):
    from kagent.live import api

    monkeypatch.setattr(api, "API_TEST_MODE", True)
    monkeypatch.setattr(sc, "observe_from_action",
                        lambda *a, **k: pytest.fail("测试模式下不该写档案"))
    api._stage_slot_conclusion(api.PulseContext(phase="AUCTION", snap={}, data={},
                                                as_of=DATE, plans=[]))


def test_attach_slot_conclusion_helper():
    from kagent.live import api

    payload = _payload()
    api._attach_slot_conclusion(payload, _market())
    c = payload["slot_conclusion"]
    assert c["verdict"] == "只做确认"
    assert "只做确认" in c["headline"]


def test_attach_slot_conclusion_failure_is_recorded_not_raised(monkeypatch):
    from kagent.live import api
    from kagent.runtime import faults

    monkeypatch.setattr(sc, "build", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    payload = {"slot_conclusion": {"stale": True}}
    before = faults.snapshot()["total"]
    api._attach_slot_conclusion(payload, {})
    assert "slot_conclusion" not in payload
    assert faults.snapshot()["total"] > before


def test_api_routes_return_conclusion_archive():
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    c = sc.build(_payload(), _market(), slot="auction", now=_t(9, 20))
    sc.observe(DATE, "auction", c, now=_t(9, 20))

    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    r = client.get(f"/api/v2/slot-conclusion?date={DATE}")
    assert r.status_code == 200
    body = r.json()
    assert body["date"] == DATE and body["exists"] is True
    assert body["slots"]["auction"]["conclusion"]["verdict"] == "只做确认"
    assert len(body["slot_status"]) == 6

    rd = client.get("/api/v2/slot-conclusion/dates")
    assert rd.status_code == 200 and DATE in rd.json()["dates"]

    bad = client.get("/api/v2/slot-conclusion?date=bad")
    assert bad.status_code == 400

    empty = client.get("/api/v2/slot-conclusion?date=1999-01-01")
    assert empty.status_code == 200 and empty.json()["exists"] is False
