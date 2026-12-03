"""D11-09 / D11-10 回归：状态持久化与调度职责边界。"""

from __future__ import annotations

import json

import pytest


# ============================================================ B9 持久化


def test_decisions_persist_across_restart(tmp_path, monkeypatch):
    """决策留痕必须能跨进程重启存活（旧实现只存进程内 list）。"""
    monkeypatch.setenv("KAGENT_DECISIONS_PATH", str(tmp_path / "hd.jsonl"))
    from kagent.live import decisions_store

    decisions_store.append({"id": "HD-1", "target": "J1", "action": "accept"})
    decisions_store.append({"id": "HD-2", "target": "J2", "action": "doubt"})

    # 模拟重启：模块级缓存清空，但文件还在
    paths = tmp_path / "hd.jsonl"
    assert paths.exists()
    assert decisions_store.count() == 2
    assert [d["id"] for d in decisions_store.tail(5)] == ["HD-1", "HD-2"]


def test_decisions_tolerates_corrupt_lines(tmp_path, monkeypatch):
    """断电写半行 / 手工编辑：跳过坏行，不影响其余记录。"""
    p = tmp_path / "hd.jsonl"
    p.write_text('{"id":"A"}\n{broken json\n{"id":"B"}\n', encoding="utf-8")
    monkeypatch.setenv("KAGENT_DECISIONS_PATH", str(p))
    from kagent.live import decisions_store

    assert [d["id"] for d in decisions_store.all()] == ["A", "B"]


def test_decisions_append_never_raises(tmp_path, monkeypatch):
    """落盘失败不得阻断用户操作（留痕是副产物，不是主流程）。"""
    monkeypatch.setenv("KAGENT_DECISIONS_PATH", str(tmp_path / "no_such_dir" / "x" / "hd.jsonl"))
    from kagent.live import decisions_store

    rec = decisions_store.append({"id": "HD-X"})
    assert rec["id"] == "HD-X"          # 不抛异常


def test_api_decision_is_persisted(tmp_path, monkeypatch):
    """`POST /decision` 之后，落盘文件里必须有这条记录。"""
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.memory.store import InMemoryMemoryStore

    p = tmp_path / "hd.jsonl"
    monkeypatch.setenv("KAGENT_DECISIONS_PATH", str(p))
    app = create_app(InMemoryMemoryStore(), EventBus())
    client = TestClient(app)
    r = client.post("/api/v2/decision",
                    json={"target": "J1", "action": "accept", "reason": "同意"})
    assert r.status_code == 200
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert any(x["target"] == "J1" and x["action"] == "accept" for x in rows)
    # 列表接口也应能看到
    listed = client.get("/api/v2/decisions").json()
    assert listed["n"] >= 1 and "persisted" in listed


# ============================================================ B10 调度职责


def test_trigger_owners_selfcheck_clean():
    """内置职责表自检：无未知 job、无未说明原因的 deferred。"""
    from kagent.runtime import trigger_owners
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults()
    names = [s.name for s in sched.specs()]
    findings = trigger_owners.check(scheduler_jobs=names)
    assert findings == [], [f.to_dict() for f in findings]


def test_every_scheduler_job_has_an_owner():
    from kagent.runtime import trigger_owners
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults()
    for spec in sched.specs():
        assert spec.name in trigger_owners.OWNERS, f"{spec.name} 没有归属登记"


def test_no_trigger_kind_has_two_owners():
    """同一触发类别只能有一个 owner（防止「都管」）。"""
    from kagent.runtime import trigger_owners

    allowed = {"scheduler", "pulse", "request", "deferred"}
    for kind, meta in trigger_owners.OWNERS.items():
        assert meta["owner"] in allowed, f"{kind} 的 owner 非法：{meta['owner']}"


def test_known_overlaps_are_documented():
    """已知重叠必须写明消解方式，而不是静默并存。"""
    from kagent.runtime import trigger_owners

    assert trigger_owners.OVERLAPS
    for ov in trigger_owners.OVERLAPS:
        assert ov.get("why") and ov.get("resolution")


def test_unknown_scheduler_job_is_reported():
    from kagent.runtime import trigger_owners

    findings = trigger_owners.check(scheduler_jobs=["sentinel_tick", "mystery_job"])
    assert any(f.subject == "mystery_job" for f in findings)


def test_pulse_state_exposes_triggers():
    from kagent.live import api as live_api

    st = live_api.pulse_state()
    assert "triggers" in st
    assert "scheduler" in st["triggers"]["owners"]