"""阶段关注档案（watch_archive）的验收测试。

## 守什么

用户原话：「各个时间段关注的标的——比如建仓观察，在时间段过了之后要固定，
而不是跟着新的观察持续变化；曾经观察过的也要记录为什么纳入关注、为什么退出关注」。

所以这里锁四件事：

1. **冻结**：时段切换后上一时段变成 frozen，之后的观察**改不动它**（即使同 slot 再观察）。
2. **进出留痕**：每只曾关注过的标的都有「为什么纳入」；退出时有「为什么退出」。
3. **曾经观察过的也在**：当日 ``items`` 账本保留已退出的条目与多段 episode。
4. **不把「没跑」说成「没关注」**：slot_status 有 unobserved 态。
"""

from __future__ import annotations

import copy
import json
from datetime import datetime

import pytest

from kagent.live import watch_archive as wa

DATE = "2026-12-17"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_WATCH_ARCHIVE_DIR", str(tmp_path / "watch_archive"))
    wa.reset_for_tests()
    yield
    wa.reset_for_tests()


# ---------------------------------------------------------------- 造数据


def _plan(code="300638", name="广和通", tradable=False):
    return {
        "code": code, "name": name, "close": 21.25, "chg": 19.99,
        "stance": "只做竞价确认",
        "stance_reason": "今日已涨停，次日开盘价决定一切，不追高开",
        "entry": {"zone": [21.14, 21.89]}, "stop": {"price": 19.75},
        "target": {"t1": 25.06, "t2": 26.83}, "rr": 2.0,
        "size": {"pct": 0.122}, "window": "auction → open30",
        "actionability": {
            "tradable": tradable,
            "label": "可买" if tradable else "已封死涨停",
            "reasons": [] if tradable else ["收盘封在涨停价 21.25（+19.99%）"],
        },
    }


def _cand(code="688519", name="南亚新材", zone_state="in_zone"):
    return {
        "code": code, "name": name, "kind": "中军蓄势", "score": 99.1,
        "risk_reward": 2.54, "close": 190.33, "chg": 4.11,
        "entry_zone": [188.43, 192.23], "stop": 178.91, "target": 219.38,
        "zone_state": zone_state, "zone_label": "买点区内",
        "tradable": True, "blocked": True,
        "blocked_reason": "剧本「不开新仓」 · 总仓 0% → 仅观察，不可买",
        "reasons": ["主线中军：市值 454 亿、当日 +4.11% 未涨停"],
    }


def _payload(plans=(), candidates=()):
    return {
        "as_of": DATE,
        "plans": list(plans), "holdings": [],
        "playbook": {"can_open_new": False, "max_total": 0,
                     "action": "NO_TRADE", "action_label": "不开新仓"},
        "candidate_radar": {"items": list(candidates), "events": []},
    }


def _boot():
    return {"watchlist": {"L2": [
        {"code": "300638", "name": "广和通", "role": "龙头",
         "role_reason": "涨停中连板最高（2 连板）", "sector": "人形机器人",
         "amount_yi": 22.5, "main_net_yi": 7.68},
    ]}}


def _t(h, m, s=0):
    return datetime(2026, 12, 17, h, m, s)


# ---------------------------------------------------------------- ① 时段判定


@pytest.mark.parametrize("hm,expected", [
    ((8, 40), "premarket"), ((9, 20), "auction"), ((9, 45), "open30"),
    ((10, 30), "intraday"), ((13, 30), "intraday"), ((14, 30), "t_window"),
    ((16, 0), "close"), ((18, 0), None),
])
def test_slot_of_matches_session_phase(hm, expected):
    assert wa.slot_of(_t(*hm)) == expected


def test_slot_ids_match_timeline_ids():
    """档案时段 id 与看板时间轴（api._timeline）一致，避免两套时段表打架。"""
    from kagent.live.api import _timeline

    ids = [n["id"] for n in _timeline({"as_of": DATE})]
    assert set(wa.SLOT_IDS) <= set(ids)


# ---------------------------------------------------------------- ② 建项 / 理由


def test_build_items_merges_plan_and_pool_and_keeps_why():
    payload = _payload(plans=[_plan()], candidates=[_cand()])
    items = wa.build_watch_items(payload, _boot())
    by = {x["code"]: x for x in items}
    assert set(by) == {"300638", "688519"}

    plan_item = by["300638"]
    assert plan_item["kind"] == "plan"
    assert plan_item["kinds"] == ["plan", "pool"]
    assert plan_item["label"] == "建仓观察"
    why = " ".join(plan_item["why"])
    assert "只做竞价确认" in why                  # 计划立场
    assert "已封死涨停" in why                    # 可买性（不可成交）
    assert "观察池：龙头" in why                  # 另一来源的理由也要在

    cand = by["688519"]
    assert cand["kind"] == "candidate"
    assert cand["label"] == "中军蓄势"
    assert any("模板理由" in w for w in cand["why"])


def test_tradable_plan_with_open_permission_is_jiance():
    payload = _payload(plans=[_plan(tradable=True)])
    payload["playbook"] = {"can_open_new": True, "max_total": 0.3}
    items = wa.build_watch_items(payload)
    assert items[0]["label"] == "建仓建议"


# ---------------------------------------------------------------- ③ 观察 / 进入


def test_first_observe_records_enter_with_reason():
    items = wa.build_watch_items(_payload(plans=[_plan()], candidates=[_cand()]), _boot())
    r = wa.observe(DATE, "auction", items, now=_t(9, 20))
    assert r["ignored"] is False
    assert "300638" in r["entered"] and "688519" in r["entered"]

    d = wa.day(DATE, now=_t(9, 21))
    rec = d["items"]["300638"]
    assert rec["still_watched"] is True
    assert len(rec["episodes"]) == 1
    ep = rec["episodes"][0]
    assert ep["entered_slot"] == "auction"
    assert ep["entered_label"] == "建仓观察"
    assert any("只做竞价确认" in w for w in ep["entered_why"])
    assert ep["exited_at"] is None


def test_state_change_emits_change_not_reentry():
    """同一只候选从 in_zone → above_zone：记 change，不记退出/重新进入。"""
    c1 = _cand()
    items1 = wa.build_watch_items(_payload(candidates=[c1]))
    wa.observe(DATE, "auction", items1, now=_t(9, 20))

    c2 = _cand(zone_state="above_zone")
    items2 = wa.build_watch_items(_payload(candidates=[c2]))
    r = wa.observe(DATE, "auction", items2, now=_t(9, 21))
    assert r["changed"], "zone_state 变了应当有 change 事件"
    assert r["exited"] == []

    rec = wa.day(DATE, now=_t(9, 22))["items"]["688519"]
    assert len(rec["episodes"]) == 1
    assert rec["still_watched"] is True


# ---------------------------------------------------------------- ④ 冻结


def test_slot_switch_freezes_previous_and_is_immutable():
    a = wa.build_watch_items(_payload(plans=[_plan()]), _boot())
    wa.observe(DATE, "auction", a, now=_t(9, 25))

    b = wa.build_watch_items(_payload(plans=[_plan()], candidates=[_cand()]))
    r = wa.observe(DATE, "open30", b, now=_t(9, 35))
    assert r["frozen"] == ["auction"]

    d = wa.day(DATE, now=_t(9, 36))
    assert d["slots"]["auction"]["state"] == "frozen"
    assert d["slots"]["auction"]["frozen_at"] == "2026-12-17T09:35:00"
    # 时间已过 09:30 → 读时先补冻结，原因是 slot_expired（点已到）
    assert d["slots"]["auction"]["frozen_reason"] in ("slot_expired", "slot_changed")
    assert len(d["slots"]["auction"]["items"]) == 1   # 竞价时只有 plan
    assert d["slots"]["open30"]["state"] == "live"

    # 迟到的观察改不动已冻结的时段
    r2 = wa.observe(DATE, "auction", b, now=_t(9, 40))
    assert r2["ignored"] is True
    frozen_now = wa.day(DATE, now=_t(9, 41))["slots"]["auction"]
    assert len(frozen_now["items"]) == 1
    assert frozen_now["frozen_at"] == "2026-12-17T09:35:00"


def test_frozen_snapshot_does_not_change_with_new_observations():
    """在 open30 继续观察改变候选 → auction 那份冻结名单不受影响。"""
    b = wa.build_watch_items(_payload(candidates=[_cand()]))
    wa.observe(DATE, "auction", b, now=_t(9, 20))
    wa.observe(DATE, "open30", b, now=_t(9, 35))
    before = copy.deepcopy(wa.day(DATE, now=_t(9, 36))["slots"]["auction"])

    # open30 里候选变了（zone_state 变 → 触发 change）
    b2 = wa.build_watch_items(_payload(candidates=[_cand(zone_state="above_zone")]))
    wa.observe(DATE, "open30", b2, now=_t(9, 40))
    after = wa.day(DATE, now=_t(9, 41))["slots"]["auction"]
    assert after["items"] == before["items"]
    assert after["frozen_at"] == before["frozen_at"]


def test_expired_live_slot_is_auto_frozen_on_read():
    items = wa.build_watch_items(_payload(plans=[_plan()]))
    wa.observe(DATE, "auction", items, now=_t(9, 20))
    # 没再观察，但时间已过 09:30 → 读时补冻结
    d = wa.day(DATE, now=_t(9, 31))
    rec = d["slots"]["auction"]
    assert rec["state"] == "frozen"
    assert rec["frozen_reason"] == "slot_expired"


def test_slot_status_shows_unobserved_not_as_empty():
    """没观察过的时段必须显示 unobserved，不能算成「关注 0 只」。"""
    d = wa.day(DATE, now=_t(9, 20))
    assert d["exists"] is False
    st = {s["id"]: s for s in d["slot_status"]}
    assert len(st) == 6
    assert all(s["state"] == "unobserved" for s in st.values())


# ---------------------------------------------------------------- ⑤ 退出原因


def test_exit_uses_radar_left_zone_message():
    items = wa.build_watch_items(_payload(candidates=[_cand()]))
    wa.observe(DATE, "auction", items, now=_t(9, 20))

    ev = [{"at": "09:21:00", "kind": "left_zone", "code": "688519",
           "message": "离开买点区（高于买点区）"}]
    r = wa.observe(DATE, "auction", [], now=_t(9, 21), radar_events=ev)
    assert [e["code"] for e in r["exited"]] == ["688519"]
    assert r["exited"][0]["reason_code"] == wa.EXIT_LEFT_ZONE
    assert "离开买点区" in r["exited"][0]["reason"]

    d = wa.day(DATE, now=_t(9, 22))
    rec = d["items"]["688519"]
    assert rec["still_watched"] is False
    ep = rec["episodes"][0]
    assert ep["exit_reason_code"] == wa.EXIT_LEFT_ZONE
    assert ep["exited_at"] == "2026-12-17T09:21:00"
    assert any(e["kind"] == "exit" and e["code"] == "688519" for e in d["events"])


def test_exit_reason_for_dropped_plan():
    items = wa.build_watch_items(_payload(plans=[_plan()]), _boot())
    wa.observe(DATE, "auction", items, now=_t(9, 20))
    r = wa.observe(DATE, "auction", [], now=_t(9, 21))
    assert r["exited"][0]["reason_code"] == wa.EXIT_DROPPED_PLAN
    assert "计划" in r["exited"][0]["reason"]


def test_exit_reason_for_pool_only():
    items = wa.build_watch_items(_payload(), _boot())
    assert items[0]["kind"] == "pool"
    wa.observe(DATE, "auction", items, now=_t(9, 20))
    r = wa.observe(DATE, "auction", [], now=_t(9, 21))
    assert r["exited"][0]["reason_code"] == wa.EXIT_DROPPED_POOL


def test_exit_not_recorded_without_previous_presence():
    items = wa.build_watch_items(_payload(plans=[_plan()]))
    wa.observe(DATE, "auction", items, now=_t(9, 20))
    # 换成另一只票 → 旧的退出，新的进入
    other = wa.build_watch_items(_payload(plans=[_plan(code="000678", name="襄阳轴承")]))
    r = wa.observe(DATE, "auction", other, now=_t(9, 21))
    assert [e["code"] for e in r["exited"]] == ["300638"]
    assert [e["code"] for e in r["exited"] if e["code"] == "000678"] == []
    assert r["entered"] == ["000678"]


# ---------------------------------------------------------------- ⑥ 曾经关注过


def test_reentry_creates_new_episode():
    p = wa.build_watch_items(_payload(plans=[_plan()]))
    wa.observe(DATE, "auction", p, now=_t(9, 20))
    wa.observe(DATE, "auction", [], now=_t(9, 21))
    wa.observe(DATE, "auction", p, now=_t(9, 22))
    rec = wa.day(DATE, now=_t(9, 23))["items"]["300638"]
    eps = rec["episodes"]
    assert len(eps) == 2
    assert eps[0]["exited_at"] and eps[1]["exited_at"] is None
    assert rec["still_watched"] is True
    assert rec["episodes"][1]["entered_at"] == "2026-12-17T09:22:00"


def test_ever_watched_items_still_listed_after_exit():
    p = wa.build_watch_items(_payload(plans=[_plan()]))
    wa.observe(DATE, "auction", p, now=_t(9, 20))
    wa.observe(DATE, "auction", [], now=_t(9, 21))
    d = wa.day(DATE, now=_t(9, 22))
    assert "300638" in d["items"]           # 曾经观察过的仍在账本
    assert d["items"]["300638"]["still_watched"] is False
    assert d["summary"]["n_exited"] == 1
    assert d["summary"]["exit_reason_counts"].get(wa.EXIT_DROPPED_PLAN) == 1
    # 但当前冻结快照（auction 仍是 live 这次）的最后一份名单里没有它
    assert d["slots"]["auction"]["items"] == []


# ---------------------------------------------------------------- ⑦ 持久化 / 汇总


def test_archive_persisted_to_disk_and_reloaded():
    items = wa.build_watch_items(_payload(plans=[_plan()]), _boot())
    wa.observe(DATE, "auction", items, now=_t(9, 20))
    p = wa._path(DATE)
    assert p.exists()
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["date"] == DATE and "auction" in raw["slots"]
    # day() 会重新从磁盘读（等价于新进程）
    d = wa.day(DATE, now=_t(9, 21))
    assert d["exists"] is True
    assert d["slots"]["auction"]["observations"] == 1
    assert wa.dates() and wa.dates()[0] == DATE
    assert wa.latest_date() == DATE


def test_summary_counts_appear_and_disappear():
    p = wa.build_watch_items(_payload(plans=[_plan()], candidates=[_cand()]), _boot())
    wa.observe(DATE, "auction", p, now=_t(9, 20))
    d = wa.day(DATE, now=_t(9, 21))
    s = d["summary"]
    assert s["n_items"] == 2
    assert s["n_still_watched"] == 2
    assert s["n_exited"] == 0
    assert s["n_slots_observed"] == 1 and s["n_slots_frozen"] == 0

    wa.observe(DATE, "open30", [], now=_t(9, 35))
    d2 = wa.day(DATE, now=_t(9, 36))
    s2 = d2["summary"]
    assert s2["n_exited"] == 2
    assert s2["n_still_watched"] == 0
    assert s2["n_slots_frozen"] == 1


def test_ignored_when_not_in_any_slot():
    p = wa.build_watch_items(_payload(plans=[_plan()]))
    r = wa.observe_from_payload(_payload(plans=[_plan()]), _boot(),
                                date=DATE, now=_t(18, 0))
    assert r["ignored"] is True and r["slot"] is None
    assert wa.day(DATE)["exists"] is False


# ---------------------------------------------------------------- ⑧ 接线


def test_pulse_stage_registered_after_candidate_radar():
    from kagent.live import api

    names = [s.name for s in api.PULSE_STAGES]
    assert "watch_archive" in names
    assert names.index("watch_archive") > names.index("candidate_radar")
    st = next(s for s in api.PULSE_STAGES if s.name == "watch_archive")
    assert st.fault_scope is not None, "记录失败不应拖垮脉冲"


def test_stage_observe_is_wired(monkeypatch):
    """_stage_watch_archive 真的会调用 watch_archive.observe_from_payload。"""
    from kagent.live import api

    called = {}
    monkeypatch.setattr(api, "API_TEST_MODE", False)   # conftest 默认是测试模式
    monkeypatch.setattr(api, "action", lambda: {"as_of": DATE, "plans": [], "holdings": []})
    monkeypatch.setattr(wa, "observe_from_payload",
                        lambda payload, bootstrap=None, **kw: called.update(kw) or {"ok": True})

    ctx = api.PulseContext(phase="AUCTION", snap={}, data={"watchlist": {}},
                           as_of=DATE, plans=[])
    api._stage_watch_archive(ctx)
    assert called, "stage 没有调用 observe_from_payload"
    assert called.get("date") == DATE


def test_stage_is_noop_in_api_test_mode(monkeypatch):
    """conftest 的测试模式下 stage 不落盘——夹具日期不能伪造生产档案。"""
    from kagent.live import api

    monkeypatch.setattr(api, "API_TEST_MODE", True)
    monkeypatch.setattr(wa, "observe_from_payload",
                        lambda *a, **k: pytest.fail("测试模式下不该写档案"))
    api._stage_watch_archive(api.PulseContext(phase="AUCTION", snap={}, data={},
                                               as_of=DATE, plans=[]))


def test_api_routes_return_archive():
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    items = wa.build_watch_items(_payload(plans=[_plan()], candidates=[_cand()]), _boot())
    wa.observe(DATE, "auction", items, now=_t(9, 20))

    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    r = client.get(f"/api/v2/watch-archive?date={DATE}")
    assert r.status_code == 200
    body = r.json()
    assert body["date"] == DATE and body["exists"] is True
    assert len(body["slot_status"]) == 6
    # day() 用真实当前时间读 → 09:30 已过，auction 会被读时补冻结
    assert body["slots"]["auction"]["state"] in ("live", "frozen")

    rd = client.get("/api/v2/watch-archive/dates")
    assert rd.status_code == 200 and DATE in rd.json()["dates"]

    bad = client.get("/api/v2/watch-archive?date=bad")
    assert bad.status_code == 400
