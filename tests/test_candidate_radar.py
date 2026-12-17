"""候选雷达（L1，只读观察层）的纯函数测试。"""

from __future__ import annotations

import pytest

from kagent.live import candidate_radar as cr


@pytest.fixture(autouse=True)
def _clean_state():
    cr.reset()
    yield
    cr.reset()


def _setup(code: str, name: str, *, close: float, zone: tuple[float, float],
           stop: float = 8.0, tradable: bool = True, label: str = "可买",
           score: float = 80.0, rr: float = 2.5, kind: str = "中军蓄势") -> dict:
    return {
        "code": code, "name": name, "kind": kind,
        "chg": 1.2, "close": close,
        "entry": (zone[0] + zone[1]) / 2, "entry_zone": list(zone),
        "stop": stop, "target": close * 1.2,
        "risk_reward": rr, "score": score,
        "reasons": [f"{name} 规则理由 1", f"{name} 规则理由 2"],
        "actionability": {
            "level": "TRADABLE" if tradable else "SEALED",
            "label": label, "tradable": tradable,
            "entry_unreachable": not tradable,
        },
    }


def _payload(items: list[dict], *, watch_only: bool = True,
             action: str = "NO_TRADE", action_label: str = "不开新仓",
             can_open: bool = False, max_total: float = 0.0,
             as_of: str = "2026-12-17",
             generated_at: str = "2026-12-17T10:00:00",
             phase: str = "INTRADAY_MONITOR") -> dict:
    return {
        "as_of": as_of, "generated_at": generated_at, "phase": phase,
        "playbook": {
            "action": action, "action_label": action_label,
            "can_open_new": can_open, "max_total": max_total,
            "alternatives": {
                "watch_only": watch_only,
                "setups": {"items": items, "passed_n": len(items)},
            },
        },
    }


def test_view_zone_states_and_playbook_block():
    items = [
        _setup("000001", "区间内", close=10.0, zone=(9.8, 10.2), stop=9.0),
        _setup("000002", "接近", close=10.3, zone=(9.8, 10.2), stop=9.0),
        _setup("000003", "高于", close=10.7, zone=(9.8, 10.2), stop=9.0),
        _setup("000004", "低于区间", close=9.7, zone=(9.8, 10.2), stop=9.0),
        _setup("000005", "跌破止损", close=8.9, zone=(9.8, 10.2), stop=9.0),
        _setup("000006", "封板", close=10.0, zone=(9.8, 10.2), stop=9.0,
               tradable=False, label="已封死涨停"),
    ]
    snap = cr.view(_payload(items))
    assert [x["zone_state"] for x in snap["items"]] == [
        "in_zone", "near_zone", "above_zone", "below_zone", "below_stop", "untradable",
    ]
    assert snap["blocked"] is True
    assert snap["watch_only"] is True
    assert snap["summary"]["n"] == 6
    assert snap["summary"]["n_in_zone"] == 1
    assert snap["summary"]["n_near_zone"] == 1
    assert all(x["blocked"] for x in snap["items"])
    assert "仅观察" in snap["blocked_reason"]
    assert "不可买" in snap["blocked_reason"]
    assert snap["events"] == []
    assert "不是买入建议" in snap["note"]


def test_observe_baseline_silent_then_new_and_enter_zone():
    # 首轮基线：区间内 + 高于区间，不补发事件
    base = _payload([
        _setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
        _setup("000002", "乙", close=10.7, zone=(9.8, 10.2)),
    ])
    snap, alerts = cr.observe(base)
    assert snap["baseline_only"] is True
    assert snap["events"] == [] and alerts == []
    assert snap["summary"]["n_in_zone"] == 1

    # 第二轮：甲离开区间；乙进入区间；新增丙
    nxt = _payload([
        _setup("000001", "甲", close=10.6, zone=(9.8, 10.2)),
        _setup("000002", "乙", close=10.0, zone=(9.8, 10.2)),
        _setup("000003", "丙", close=10.0, zone=(9.8, 10.2), score=91.0),
    ], generated_at="2026-12-17T10:00:30")
    snap2, alerts2 = cr.observe(nxt)
    assert snap2["baseline_only"] is False
    kinds = [e["kind"] for e in snap2["events"]]
    assert "left_zone" in kinds and "entered_zone" in kinds and "new" in kinds
    by_code = {a["code"]: a for a in alerts2}
    assert set(by_code) == {"000002", "000003"}
    assert by_code["000002"]["kind"] == "CANDIDATE_ENTER_ZONE"
    assert by_code["000003"]["kind"] == "CANDIDATE_NEW"
    assert all(a["level"] == "info" and a["need_confirm"] is False for a in alerts2)
    assert all("候选雷达" in a["title"] for a in alerts2)
    assert all("不是买入指令" in "".join(a["why"]) for a in alerts2)
    assert "仅观察" in by_code["000002"]["why"][2]
    assert "不可买" in by_code["000002"]["why"][2]
    assert snap2["summary"]["n_new_today"] == 1
    assert next(x for x in snap2["items"] if x["code"] == "000003")["is_new_today"] is True
    # 甲的首次观察时间保留；基线内的甲不算「新」
    assert next(x for x in snap2["items"] if x["code"] == "000001")["is_new_today"] is False


def test_allowed_playbook_is_not_blocked_and_still_requires_gate():
    payload = _payload([
        _setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
    ], watch_only=False, action="SMALL", action_label="轻仓试错",
        can_open=True, max_total=0.3)
    snap, alerts = cr.observe(payload)
    assert snap["blocked"] is False
    assert snap["items"][0]["blocked"] is False
    assert "仍需盘中 7 闸确认" in snap["blocked_reason"]
    assert "仍需盘中 7 闸确认" in snap["items"][0]["blocked_reason"]
    assert alerts == []  # 基线
    # 新候选进来：告警仍不叫可买，强调需盘中确认
    payload2 = _payload([
        _setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
        _setup("000002", "乙", close=10.0, zone=(9.8, 10.2)),
    ], watch_only=False, action="SMALL", action_label="轻仓试错",
        can_open=True, max_total=0.3, generated_at="2026-12-17T10:01:00")
    _, alerts2 = cr.observe(payload2)
    assert len(alerts2) == 1 and alerts2[0]["code"] == "000002"
    assert "仍需盘中 7 闸确认" in alerts2[0]["why"][2]
    assert "不可买" not in alerts2[0]["why"][2]


def test_new_day_resets_baseline():
    cr.observe(_payload([_setup("000001", "甲", close=10.0, zone=(9.8, 10.2))]))
    _, alerts = cr.observe(_payload(
        [_setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
         _setup("000002", "乙", close=10.0, zone=(9.8, 10.2))],
        generated_at="2026-12-17T10:00:30"))
    assert [a["code"] for a in alerts] == ["000002"]
    snap, _new_alerts = cr.observe(_payload(
        [_setup("000001", "甲", close=10.0, zone=(9.8, 10.2))],
        as_of="2026-12-18", generated_at="2026-12-18T09:40:00"))
    assert snap["day"] == "2026-12-18"
    assert snap["baseline_only"] is True
    assert snap["events"] == []
    assert snap["items"][0]["is_new_today"] is False


def test_view_uses_observed_snapshot_when_generated_at_matches():
    payload = _payload([_setup("000001", "甲", close=10.0, zone=(9.8, 10.2))])
    assert cr.view(payload)["baseline_only"] is True
    snap, _ = cr.observe(payload)
    assert cr.view(payload) is snap
    other = _payload([_setup("000001", "甲", close=10.0, zone=(9.8, 10.2))],
                     generated_at="2026-12-17T10:05:00")
    assert cr.view(other)["observed_at"] == ""
    assert cr.view(other)["baseline_only"] is True


def test_pulse_stage_appends_candidate_info_alerts(monkeypatch):
    """接入 PulseContext 后：首轮基线不告警，新候选产生 info 告警并写回 payload。"""
    from kagent.live import api

    base = _payload([_setup("000001", "甲", close=10.0, zone=(9.8, 10.2))])
    monkeypatch.setattr(api, "action", lambda: base)
    ctx = api.PulseContext(phase="INTRADAY_MONITOR", snap={}, data={}, as_of="2026-12-17", plans=[])
    api._stage_candidate_radar(ctx)
    assert ctx.alerts == []
    assert base["candidate_radar"]["baseline_only"] is True

    nxt = _payload([
        _setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
        _setup("000002", "乙", close=10.0, zone=(9.8, 10.2)),
    ], generated_at="2026-12-17T10:01:00")
    monkeypatch.setattr(api, "action", lambda: nxt)
    ctx2 = api.PulseContext(phase="INTRADAY_MONITOR", snap={}, data={}, as_of="2026-12-17", plans=[])
    api._stage_candidate_radar(ctx2)
    assert [a["kind"] for a in ctx2.alerts] == ["CANDIDATE_NEW"]
    assert ctx2.alerts[0]["code"] == "000002"
    assert ctx2.alerts[0]["need_confirm"] is False
    assert nxt["candidate_radar"]["events"][-1]["kind"] == "new"


def test_view_marks_real_allocations_from_playbook():
    p = _payload([
        _setup("000001", "甲", close=10.0, zone=(9.8, 10.2)),
        _setup("000002", "乙", close=10.0, zone=(9.8, 10.2)),
    ], watch_only=False, action="SMALL", action_label="轻仓试错",
        can_open=True, max_total=0.3)
    p["playbook"]["allocations"] = [{"code": "000001", "weight": 0.12}]
    snap = cr.view(p)
    a = next(x for x in snap["items"] if x["code"] == "000001")
    b = next(x for x in snap["items"] if x["code"] == "000002")
    assert a["allocated"] is True and a["allocation_weight"] == 0.12
    assert b["allocated"] is False and b["allocation_weight"] == 0.0
    assert snap["summary"]["n_allocated"] == 1
    assert snap["summary"]["allocated_weight"] == 0.12
