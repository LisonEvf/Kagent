"""D4 人工中断 + resume（plan §5.4）：checkpoint / interrupt / resume 语义。

验证 langgraph checkpoint 驱动的「人工点挂起 → 人工确认 → resume 闭环」：
- 默认路径（human_in_the_loop 关闭）不挂起，完整闭环；
- 人工路径在 PLAN_READY 挂起，resume 后从 checkpoint 继续（不重跑已执行节点）；
- AUCTION 第二个人工点挂起；
- checkpoint 跨图实例持久化（模拟进程重启后可 resume）；
- 默认单例无 checkpointer（全自动路径不挂起）。
"""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from kagent.agents import compile_orchestrator
from kagent.agents.orchestrator import _validate_initial

DATE = "2026-11-25"


def _base() -> dict:
    """完整交易日初始状态（A-07：默认已人工确认预案）。"""
    return {
        "phase": "IDLE",
        "trade_date": DATE,
        "human_confirm": True,
        "market_snapshot": {},
        "holdings": [],
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
    }


def _hil_config(thread_id: str = DATE) -> dict:
    """人工路径 config：recursion_limit + configurable.human_in_the_loop。"""
    return {
        "recursion_limit": 50,
        "configurable": {"thread_id": thread_id, "human_in_the_loop": True},
    }


def _confirm(interrupt_value: dict) -> dict:
    """默认人工决策：PLAN_READY 确认、AUCTION 确认。"""
    return {"confirmed": True}


# ---------- 默认路径（plan D4 关闭）----------


def test_default_singleton_has_no_checkpointer():
    """默认单例不带 checkpointer → 全自动路径不挂起。"""
    from kagent.agents.orchestrator import orchestrator

    assert orchestrator.checkpointer is None


def test_default_path_no_interrupt():
    """human_in_the_loop 默认关闭：完整闭环，无 __interrupt__ 挂起。"""
    graph = compile_orchestrator()  # 无 checkpointer
    result = graph.invoke(_validate_initial(_base()), config={"recursion_limit": 50})
    assert result["phase"] == "CLOSE"
    assert not result.get("__interrupt__")


# ---------- 人工点挂起 ----------


def test_interrupt_fires_at_plan_ready():
    """PLAN_READY 挂起：invoke 返回部分状态带 __interrupt__，next=PLAN_READY。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    result = graph.invoke(_validate_initial(_base()), config=_hil_config())
    assert result.get("__interrupt__"), "应在 PLAN_READY 挂起"
    assert result["__interrupt__"][0].value["phase"] == "PLAN_READY"
    snap = next(iter(graph.get_state_history(_hil_config())))
    assert snap.next == ("PLAN_READY",)


def test_auction_is_second_interrupt():
    """AUCTION 是第二个人工点：resume PLAN_READY 后挂死于 AUCTION。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _hil_config()
    graph.invoke(_validate_initial(_base()), config=cfg)  # 挂 PLAN_READY
    graph.invoke(Command(resume=_confirm({})), config=cfg)  # resume -> AUCTION
    result = graph.get_state(cfg)
    assert result.interrupts, "AUCTION 应再次挂起"
    assert result.interrupts[0].value["phase"] == "AUCTION"


def test_resume_completes_cycle():
    """resume 两次（PLAN_READY + AUCTION）后闭环于 CLOSE。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _hil_config()
    graph.invoke(_validate_initial(_base()), config=cfg)  # PLAN_READY
    graph.invoke(Command(resume=_confirm({})), config=cfg)  # AUCTION
    result = graph.invoke(Command(resume=_confirm({})), config=cfg)  # CLOSE
    assert result["phase"] == "CLOSE"
    assert not result.get("__interrupt__")


def test_resume_does_not_rerun_executed_nodes():
    """D4 验收：resume 从 checkpoint 继续，已执行节点（AFTER_HOURS）不重跑。

    整条链的 `next` 目标中 AFTER_HOURS 只出现一次（首次执行）；若重跑会出现两次。
    """
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _hil_config()
    graph.invoke(_validate_initial(_base()), config=cfg)  # PLAN_READY
    # 第一次挂起后 next 就是 PLAN_READY：证明 IDLE/AFTER_HOURS 已完成、未重跑
    first = next(iter(graph.get_state_history(cfg)))
    assert first.next == ("PLAN_READY",)
    graph.invoke(Command(resume=_confirm({})), config=cfg)  # AUCTION
    graph.invoke(Command(resume=_confirm({})), config=cfg)  # CLOSE

    next_targets = []
    for snap in graph.get_state_history(cfg):
        next_targets.extend(snap.next)
    assert next_targets.count("AFTER_HOURS") == 1, next_targets


def test_human_reject_blocks_premarket():
    """PLAN_READY 拒绝确认（confirmed=False）→ 走 A-07 阻塞 PLAN_READY_BLOCKED。"""
    graph = compile_orchestrator(checkpointer=MemorySaver())
    cfg = _hil_config()
    graph.invoke(_validate_initial(_base()), config=cfg)  # PLAN_READY
    graph.invoke(Command(resume={"confirmed": False}), config=cfg)  # 拒绝
    result = graph.get_state(cfg)
    # A-07：未确认预案 → 阻塞于 PLAN_READY_BLOCKED（terminal），phase=PLAN_READY
    assert result.values.get("phase") in ("PLAN_READY", "PLAN_READY_BLOCKED")
    assert not result.interrupts  # 阻塞点不挂起，正常终止


# ---------- checkpoint 持久化（模拟进程重启）----------


def test_restart_persistence_resume_after_new_graph():
    """D4 验收：同一 checkpointer 跨新图实例仍可 resume。

    MemorySaver 模拟外部持久化 checkpoint（生产用 PostgresSaver）：
    第一个图实例在 PLAN_READY 挂起，"进程重启"（丢弃 graph、保留 saver）后用
    新图实例 + 同一 thread_id  resume。
    """
    saver = MemorySaver()
    cfg = _hil_config()

    # 进程 1：跑到 PLAN_READY 挂起
    graph1 = compile_orchestrator(checkpointer=saver)
    graph1.invoke(_validate_initial(_base()), config=cfg)
    assert graph1.get_state(cfg).interrupts

    # 进程 1 终止（graph1 不再使用）；saver 保留（checkpoint 已落）
    del graph1

    # 进程 2：新图实例 + 同一 checkpointer/thread_id，resume 到 CLOSE
    graph2 = compile_orchestrator(checkpointer=saver)
    graph2.invoke(Command(resume=_confirm({})), config=cfg)  # PLAN_READY -> AUCTION
    result = graph2.invoke(Command(resume=_confirm({})), config=cfg)  # CLOSE
    assert result["phase"] == "CLOSE"
    assert not result.get("__interrupt__")


def test_thread_ids_isolated():
    """不同 thread_id（交易日）checkpoint 隔离：互不干扰。"""
    saver = MemorySaver()
    cfg_a = _hil_config("2026-11-25")
    cfg_b = _hil_config("2026-11-26")

    graph = compile_orchestrator(checkpointer=saver)
    graph.invoke(_validate_initial(_base()), config=cfg_a)  # A PLAN_READY
    # B 独立：A 的挂起不影响 B
    assert graph.get_state(cfg_b).interrupts == ()
    graph.invoke(Command(resume=_confirm({})), config=cfg_a)
    assert graph.get_state(cfg_a).interrupts  # A 仍在 AUCTION


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
