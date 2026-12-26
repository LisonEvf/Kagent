"""决策审计流与可选 LLM 反例层。"""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

from kagent.live import decision_audit as audit
from kagent.live import decision_challenge as dc
from kagent.live.judgements import build_judgements
from tests.test_live_v2 import make_snapshot


class FakeProvider:
    name = "fake"
    model = "fake-model"

    def __init__(self, payload: dict):
        self.payload = payload
        self.kwargs: dict = {}

    def complete(self, messages, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(text=json.dumps(self.payload, ensure_ascii=False))


def _payload(cards, **over):
    return {"challenges": [{
        "target_ref": cards[0]["id"],
        "challenge_type": "missing_evidence",
        "claim": "该判断没有覆盖量能收缩的反面情形。",
        "evidence_refs": ["liquidity.ratio"],
        "test_condition": "次日量能是否跌破 1.0 倍。",
        "severity": "medium",
        **over,
    }]}


def test_audit_events_are_real_and_stable():
    snap = make_snapshot()
    cards = build_judgements(snap)
    a = audit.build(snap, cards)
    assert a["mode"] == "decision_audit"
    assert a["events"]
    assert all(e["simulated"] is False for e in a["events"])
    assert all(e["at"] for e in a["events"])
    assert any(e["event_type"] == "data" and e["actor"] == "DataSteward"
               for e in a["events"])
    assert sum(e["event_type"] == "judgement" for e in a["events"]) == 5
    # 同一快照/卡片重复构建：事件 id 不随 now 变化。
    b = audit.build(snap, cards)
    assert [e["event_id"] for e in a["events"]] == [e["event_id"] for e in b["events"]]
    # 只是快照时间推进、数据与判断都没变：也应保持同一批事件，不制造“新发言”。
    snap2 = {**snap, "collected_at": "2026-11-29T18:00:30"}
    c = audit.build(snap2, cards)
    assert [e["event_id"] for e in a["events"]] == [e["event_id"] for e in c["events"]]


def test_audit_does_not_invent_missing_timestamps():
    snap = make_snapshot()
    snap.pop("collected_at", None)
    cards = build_judgements(snap)
    a = audit.build(snap, cards)
    data_events = [e for e in a["events"] if e["event_type"] == "data"]
    assert data_events and data_events[0]["at"] == ""


def test_challenge_is_advisory_only_and_does_not_mutate_cards():
    snap = make_snapshot()
    cards = build_judgements(snap)
    before = deepcopy(cards)
    res = dc.generate(snap, cards, provider=FakeProvider(_payload(cards)))
    assert res["ok"] is True
    assert res["challenges"][0]["authority"] == "advisory"
    assert res["challenges"][0]["target_ref"] == cards[0]["id"]
    assert cards == before


def test_challenge_rejects_forbidden_or_unknown_target():
    snap = make_snapshot()
    cards = build_judgements(snap)
    res = dc.generate(
        snap, cards,
        provider=FakeProvider(_payload(cards, target_ref="J-99999999-99")),
    )
    assert res["ok"] is False and res["challenges"] == []
    assert "未知 target_ref" in " ".join(res["rejected"])

    bad = dc.generate(
        snap, cards,
        provider=FakeProvider(_payload(cards, claim="买入并满仓。")),
    )
    assert bad["ok"] is False and bad["challenges"] == []


def test_challenge_uses_runtime_output_budget(monkeypatch):
    from kagent.llm import settings_store

    snap = make_snapshot()
    cards = build_judgements(snap)
    provider = FakeProvider(_payload(cards))
    monkeypatch.setattr(settings_store, "effective", lambda: SimpleNamespace(
        llm_max_output_tokens=4321, llm_reasoning_mode="off", llm_model="fake-model"))
    res = dc.generate(snap, cards, provider=provider)
    assert res["ok"] is True
    assert provider.kwargs["max_tokens"] == 4321


def test_challenge_store_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CHALLENGES_PATH", str(tmp_path / "ch.jsonl"))
    snap = make_snapshot()
    cards = build_judgements(snap)
    rec = dc.generate_and_save(snap, cards, provider=FakeProvider(_payload(cards)))
    assert rec["challenges"]
    latest = dc.latest_for(str(snap["as_of"]))
    assert latest["available"] is True
    assert latest["items"][0]["authority"] == "advisory"
    assert latest["run"]["prompt_id"] == dc.PROMPT_ID


def test_audit_exposes_latest_challenge(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CHALLENGES_PATH", str(tmp_path / "ch.jsonl"))
    snap = make_snapshot()
    cards = build_judgements(snap)
    dc.generate_and_save(snap, cards, provider=FakeProvider(_payload(cards)))
    a = audit.build(snap, cards)
    assert a["challenges"]["available"] is True
    assert a["challenges"]["items"][0]["target_ref"] == cards[0]["id"]


def test_action_playbook_and_risk_guard_are_real_events():
    snap = make_snapshot()
    action_payload = {
        "as_of": snap["as_of"],
        "generated_at": "2026-11-29T18:00:03",
        "playbook": {
            "action": "NO_TRADE", "action_label": "不交易",
            "max_total": 0.0, "can_open_new": False, "why": ["风控闸生效"],
        },
        "method_guard": {
            "active": True, "summary": "暂停自动进入新仓",
            "reason_code": "REGIME_UNTRUSTED",
            "suppressed": {"action_label": "开仓"},
        },
    }
    events = audit.build_action_events(action_payload, snap)
    assert [e["event_type"] for e in events] == ["playbook", "risk_guard"]
    assert events[0]["authority"] == "decision"
    assert events[1]["actor"] == "RiskOfficer"
    assert events[1]["at"] == "2026-11-29T18:00:03"
    assert all(e["simulated"] is False for e in events)


def test_legacy_discussion_is_not_in_live_main_exports():
    import kagent.live as live
    from kagent.live import api as live_api

    assert not hasattr(live, "build_discussion")
    assert not hasattr(live_api, "build_discussion")
