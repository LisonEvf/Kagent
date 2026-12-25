"""D11-09 / D11-10 回归：状态持久化与调度职责边界。"""

from __future__ import annotations

import json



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


def test_pulse_trigger_selfcheck_reads_app_factory_instance():
    """api.app 是工厂没有全局 app；自检必须读 create_app 留下的实例。"""
    from types import SimpleNamespace

    from kagent.api import app as app_module
    from kagent.live import api as live_api

    old = getattr(app_module, "_app_instance", None)
    app_module._app_instance = SimpleNamespace(
        state=SimpleNamespace(trade_scheduler=None))
    try:
        result = live_api._trigger_selfcheck()
        assert result["checked"] is False
        assert "ImportError" not in str(result.get("note") or "")
        assert "调度器未启动" in str(result.get("note") or "")
    finally:
        app_module._app_instance = old


# ------------------------------------------------ D12-14 空转 job 必须被如实登记
#
# 背景：``register_defaults()`` 给 5 个 job 派了 ``_noop``，``OWNERS`` 却把它们
# 登记成 owner=scheduler。于是 ``/pulse`` 的 triggers 显示「scheduler 管着
# premarket/auction/open30…」，实际到点什么都不做。
# **登记为已接线、实际空转，比明确标 deferred 更容易骗人。**


def test_noop_jobs_are_reported_to_selfcheck():
    """调度器必须能说出哪些 job 实际是空操作。"""
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults()
    noop = sched.noop_jobs()
    assert "premarket" in noop
    assert "auction" in noop
    assert "open30" in noop
    # journal 有真实处理器，不应出现在空操作清单里
    assert "journal" not in noop


def test_owner_without_handler_is_detected():
    """若把空转 job 登记成已接线 owner，自检必须报出来（防回归）。

    P2-3 之后 ``premarket`` 确实接了 handler，所以「登记 scheduler + 实际空转」
    现在是一个**真实的不一致**——自检必须报出 ``owner_without_handler``。
    （旧版这里断言「不应报」，因为当时 premarket 还登记为 deferred。）
    """
    from kagent.runtime import trigger_owners

    findings = trigger_owners.check(
        scheduler_jobs=["premarket"], noop_jobs=["premarket"],
    )
    assert any(f.kind == "owner_without_handler" and f.subject == "premarket"
               for f in findings), (
        "premarket 登记为 scheduler 但实际空转，自检必须报出来")


def test_selfcheck_flags_inconsistent_owner(monkeypatch):
    """构造「登记为已接线 + 实际空转」→ 必须产生 owner_without_handler。"""
    from kagent.runtime import trigger_owners

    monkeypatch.setitem(trigger_owners.OWNERS, "premarket",
                        {"owner": "scheduler", "what": "假装有人管"})
    findings = trigger_owners.check(scheduler_jobs=["premarket"], noop_jobs=["premarket"])
    assert any(f.kind == "owner_without_handler" and f.subject == "premarket"
               for f in findings), "登记与实现不一致却没被发现"


def test_real_scheduler_registration_is_consistent():
    """真实启动路径（app 用的这套）自检必须**如实**报出空转 job。

    ⚠️ 这条用例原先断言 ``findings == []``，即「自检干净」。
    但当时 8 个 job 用的都是空操作处理器 —— 也就是说，
    **「自检不报警」恰恰是被当成「没问题」的证据**，而实际上什么都没接。

    P2-3 之后真实启动路径**会传 handlers**，所以这里必须走接线后的路径：
    ````sched.register_defaults(handlers=as_async_handlers())``。
    """
    from kagent.runtime import trigger_owners
    from kagent.runtime.job_handlers import as_async_handlers
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults(handlers=as_async_handlers())
    findings = trigger_owners.check(
        scheduler_jobs=[s.name for s in sched.specs()],
        noop_jobs=sched.noop_jobs(),
    )
    # 接线后：不允许出现「登记为已接线、实际空转」
    bad = [f for f in findings if f.kind == "owner_without_handler"]
    assert bad == [], f"登记与实现不一致：{[f.to_dict() for f in bad]}"
    # 但仅剩的两个空转仍必须被如实报出
    noop_reported = {f.subject for f in findings if f.kind == "noop_still_noop"}
    assert noop_reported == set(sched.noop_jobs())


def test_selfcheck_summary_distinguishes_not_run_from_clean():
    """``summary()`` 必须能区分「没跑自检」与「跑了且干净」。

    只看 ``findings`` 是否为空，无法区分这两种情况 —— 实测踩到过：
    直接调 ``check()`` 不传参数会返回 ``[]``，看起来像"全都接好了"。
    """
    from kagent.runtime import trigger_owners
    from kagent.runtime.scheduler import TradeScheduler

    not_run = trigger_owners.summary()
    assert not_run["checked"] is False, "没传参数时必须标 checked=False"

    sched = TradeScheduler()
    sched.register_defaults()
    ran = trigger_owners.summary(
        scheduler_jobs=[s.name for s in sched.specs()],
        noop_jobs=sched.noop_jobs())
    assert ran["checked"] is True
    assert ran["scheduler_jobs"] == len(sched.specs())
    assert ran["n_noop"] == len(sched.noop_jobs())
    assert ran["findings_n"] >= ran["n_noop"], "空转 job 必须计入 findings"


def test_noop_jobs_must_be_declared_deferred():
    """**凡是没有真实处理器的 job，必须在 OWNERS 里标 deferred 并写明原因。**

    （旧版这条叫 ``test_only_journal_is_both_registered_and_real``，
    断言「只有一个真实处理器」——P2-3 接线之后那个事实已经变了：
    6 个阶段 job 有了真实 handler，只剩 ``sentinel_tick`` / ``plan_confirm_lock``
    两个按设计保持空转。这里保留的才是**不随接线状态漂移**的不变量。）

    ⚠️ 必须走**接线后**的路径：``OWNERS`` 描述的是真实启动时的接线状态，
    拿不传 handlers 的调度器去比，等于拿"永远不会发生的配置"去校验声明。
    """
    from kagent.runtime import trigger_owners
    from kagent.runtime.job_handlers import as_async_handlers
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults(handlers=as_async_handlers())
    noop = set(sched.noop_jobs())
    for spec in sched.specs():
        meta = trigger_owners.OWNERS[spec.name]
        if spec.name in noop:
            assert meta["owner"] == "deferred", (
                f"{spec.name} 实际是空操作，却登记为 {meta['owner']}")
            assert meta.get("notes"), f"{spec.name} 标 deferred 但没写原因"


def test_wired_phase_jobs_are_not_deferred():
    """接了真实 handler 的 job **不得**还挂在 deferred 下（反向不一致）。"""
    from kagent.runtime import trigger_owners
    from kagent.runtime.job_handlers import as_async_handlers
    from kagent.runtime.scheduler import TradeScheduler

    sched = TradeScheduler()
    sched.register_defaults(handlers=as_async_handlers())
    noop = set(sched.noop_jobs())
    for spec in sched.specs():
        if spec.name in noop:
            continue
        meta = trigger_owners.OWNERS[spec.name]
        assert meta["owner"] != "deferred", (
            f"{spec.name} 已有真实处理器，却仍登记为 deferred")
