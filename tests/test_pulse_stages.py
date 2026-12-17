"""D14-02：脉冲阶段注册表。

## 这个用例在守什么

重构前 ``_run_monitor`` 是直写代码：每接一个能力就往函数体里追加一段
``try/except``。接得越多，函数越长，而「哪些阶段在跑、谁吞了异常」
只能靠肉眼读。

重构后每个阶段是一条 ``PulseStage`` 登记。本文件锁住三件事：

1. **阶段表不被静默改掉**——少了哪个阶段，就是某个能力悄悄停了；
2. **新增阶段不必改控制流**——追加一条登记即可参与脉冲；
3. **失败归因由阶段自己声明**——不能出现「异常被吞但没人记账」。
"""

from __future__ import annotations

import pytest

from kagent.live import api


#: 重构前 ``_run_monitor`` 实际执行的阶段（顺序即执行顺序）。
EXPECTED_STAGES = [
    "action_prewarm",
    "evaluate",
    "candidate_radar",
    "watch_archive",
    "slot_conclusion",
    "invalidate_stops",
    "record_messages",
    "review_settle",
    "memory_mirror",
    "ledger_freeze",
    "paper_run",
    "analyze",
    "observe_watchlist",
]


def _ctx() -> "api.PulseContext":
    return api.PulseContext(phase="IDLE", snap={}, data={}, as_of="2026-12-14", plans=[])


def _inert(stages, ran: list[str] | None = None):
    """把阶段换成空操作（可记录执行顺序），只验证调度逻辑本身。"""
    sink = ran if ran is not None else []

    def recorder(name: str):
        def _run(_ctx):
            sink.append(name)

        return _run

    return [
        api.PulseStage(s.name, recorder(s.name),
                       s.fault_scope, s.fault_kind, s.only_when_open)
        for s in stages
    ]


def test_stage_list_is_stable():
    """阶段集合与顺序必须与重构前一致，否则某个能力会静默停摆。"""
    assert [s.name for s in api.PULSE_STAGES] == EXPECTED_STAGES


def test_every_failing_stage_declares_a_fault_scope():
    """可失败的阶段必须登记 fault_scope。

    ``fault_scope is None`` 表示「异常直接上抛」，只允许用于判断类阶段。
    名单是显式的：新增 None 必须改这里，避免有人顺手写 None 把异常吞了。
    """
    none_scoped = [s.name for s in api.PULSE_STAGES if s.fault_scope is None]
    assert none_scoped == ["evaluate", "invalidate_stops", "record_messages"]


def test_only_open_guard_matches_original_code():
    """``only_when_open`` 只能是 memory_mirror。

    旧实现里只有 memory_mirror 被 ``if market_open_now()`` 包住；
    analyze / observe_watchlist 靠各自的 llm_allowed()/due() 节流。
    给它们加开盘限制会让盘后分析静默消失——这是重构最容易走样的地方。
    """
    open_only = [s.name for s in api.PULSE_STAGES if s.only_when_open]
    assert open_only == ["memory_mirror"]


def test_stage_execution_order_and_open_guard(monkeypatch):
    """收盘时只跳过 memory_mirror，其余阶段按序照跑。"""
    ran: list[str] = []
    monkeypatch.setattr(api, "PULSE_STAGES", _inert(api.PULSE_STAGES, ran))
    got = api._run_pulse_stages(_ctx(), is_open=False)
    assert got == [n for n in EXPECTED_STAGES if n != "memory_mirror"]
    assert "memory_mirror" not in ran


def test_all_stages_run_when_open(monkeypatch):
    """开盘时全部阶段都跑，包括 memory_mirror。"""
    ran: list[str] = []
    monkeypatch.setattr(api, "PULSE_STAGES", _inert(api.PULSE_STAGES, ran))
    got = api._run_pulse_stages(_ctx(), is_open=True)
    assert got == EXPECTED_STAGES
    assert ran == EXPECTED_STAGES


def test_fault_is_recorded_not_swallowed(monkeypatch):
    """阶段失败必须记进 faults，而不是无声跳过。"""
    from kagent.runtime import faults

    before = faults.snapshot()["total"]

    def boom(_ctx):
        raise RuntimeError("stage blew up")

    inert = _inert(api.PULSE_STAGES)
    inert.append(api.PulseStage("boom", boom, "test.pulse.boom"))
    monkeypatch.setattr(api, "PULSE_STAGES", inert)

    ran = api._run_pulse_stages(_ctx(), is_open=False)

    assert "boom" not in ran, "失败阶段不应算作跑过"
    after = faults.snapshot()
    assert after["total"] > before, "失败没有被记账——这正是重构要消灭的问题"
    assert "test.pulse.boom" in (after.get("by_scope") or {})


def test_failing_stage_does_not_stop_later_stages(monkeypatch):
    """一个可失败阶段挂掉，后续阶段仍要执行（监控不能因副产物停摆）。"""
    ran: list[str] = []

    def boom(_ctx):
        raise RuntimeError("early failure")

    inert = _inert(api.PULSE_STAGES, ran)
    inert.insert(0, api.PulseStage("early_boom", boom, "test.pulse.early"))
    monkeypatch.setattr(api, "PULSE_STAGES", inert)

    api._run_pulse_stages(_ctx(), is_open=True)
    assert ran == EXPECTED_STAGES, "后续阶段被一个副产物失败打断了"


def test_unscoped_stage_propagates(monkeypatch):
    """fault_scope=None 的阶段异常必须上抛，不能被吞。"""

    def boom(_ctx):
        raise RuntimeError("critical")

    inert = _inert(api.PULSE_STAGES)
    inert.insert(1, api.PulseStage("critical_boom", boom, None))
    monkeypatch.setattr(api, "PULSE_STAGES", inert)

    with pytest.raises(RuntimeError, match="critical"):
        api._run_pulse_stages(_ctx(), is_open=False)


def test_new_stage_needs_no_control_flow_change(monkeypatch):
    """新增阶段只追加一条登记即可参与脉冲——这是重构的核心收益。"""
    seen: list[str] = []
    inert = _inert(api.PULSE_STAGES)
    inert.append(api.PulseStage("new_capability", lambda _c: seen.append("ran"),
                                "test.pulse.new"))
    monkeypatch.setattr(api, "PULSE_STAGES", inert)

    ran = api._run_pulse_stages(_ctx(), is_open=True)
    assert "new_capability" in ran
    assert seen == ["ran"]


def test_pulse_stages_endpoint_shape():
    """``/pulse`` 用的描述必须与阶段表一致，且带**本轮运行状态**。"""
    described = api.pulse_stages()
    assert [d["name"] for d in described] == EXPECTED_STAGES
    for d in described:
        assert set(d) == {"name", "fault_scope", "only_when_open", "state"}
        # 还没跑过任何一轮时如实给 unknown，不能假装 ran
        assert d["state"] == "unknown"


def test_pulse_stages_state_reflects_actual_run():
    """``ran`` 与开盘条件要合成三态：ran / skipped_closed / failed。

    只给静态登记表时，「这个阶段今天到底跑没跑」在运行期不可见——
    用户分不清「没触发」和「坏了」。
    """
    only_open = next(s.name for s in api.PULSE_STAGES if s.only_when_open)

    # 开盘 + 只跑了非 only_when_open 的阶段 → 该阶段记为 failed（不是 skipped）
    ran_all_but_one = [s.name for s in api.PULSE_STAGES if s.name != only_open]
    rows = {d["name"]: d for d in api.pulse_stages(ran_all_but_one, is_open=True)}
    assert rows[only_open]["state"] == "failed"
    assert all(v["state"] == "ran" for k, v in rows.items() if k != only_open)

    # 非开盘 → 该阶段是 skipped_closed（被开盘条件跳过），不是失败
    rows = {d["name"]: d for d in api.pulse_stages(ran_all_but_one, is_open=False)}
    assert rows[only_open]["state"] == "skipped_closed"

    # 不做开盘判断的阶段在非开盘时没跑 → 才是真的 failed
    always = [s for s in api.PULSE_STAGES if not s.only_when_open]
    rows = {d["name"]: d for d in api.pulse_stages([], is_open=False)}
    assert rows[always[0].name]["state"] == "failed"
