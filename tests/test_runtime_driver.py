"""D3 运行驱动（plan §5.4）：跑一个交易日闭环 → 记忆落库 → 发布事件到总线。

验证主链「三段验证 → 徽章回写 → 记忆落库 → SSE」的落库环节：
run_day 跑完整闭环后，store 应写入 review_card / structure_hypothesis /
scenario_plan / verification / journal / deviation；EventBus 应收到 discussion。
"""

from __future__ import annotations

import asyncio

from kagent.api.event_bus import EventBus
from kagent.memory.store import InMemoryMemoryStore
from kagent.runtime.driver import run_day


def _base(trade_date: str = "2026-11-25") -> dict:
    """完整交易日初始状态（A-07：默认已人工确认预案）。"""
    return {
        "phase": "IDLE",
        "trade_date": trade_date,
        "human_confirm": True,
        "market_snapshot": {},
        "holdings": [],
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
    }


def _confirmed() -> dict:
    return {
        "sector_limit_up": 9,
        "leader_board_time_ok": True,
        "fail_limit_rate": 0.10,
        "advance_non_main": 150.0,
    }


def test_run_day_writes_all_episodic():
    """情景 A：完整闭环后，store 写入全部 episodic 记录。"""
    async def _run():
        store = InMemoryMemoryStore()
        bus = EventBus()
        state = _base("2026-11-25")
        state.update(_confirmed())
        out = await run_day(store, bus, state)
        return store, out

    store, out = asyncio.run(_run())
    assert out["phase"] == "CLOSE"
    # 记忆落库：review_card / structure_hypothesis / scenario_plan
    # （ReviewCard/StructureHypothesis 的 date 由 ReviewAgent 填充，driver 原样落库）
    assert any(k.startswith("RC:") for k in store._episodic)
    assert any(k.startswith("SP:") for k in store._episodic)
    assert any(k.startswith("SH:") for k in store._episodic)
    # 日志 + 偏差（JournalAgent 每日必记）
    assert any(k.startswith("JL:") for k in store._episodic)
    assert any(k.startswith("DV:") for k in store._episodic)
    # 三段验证汇总写入
    assert any(k.startswith("VV:") for k in store._episodic)


def test_run_day_writes_verification_three_stage():
    """三段验证汇总写入：open30 写入，overall 取最新 stage。"""
    async def _run():
        store = InMemoryMemoryStore()
        bus = EventBus()
        state = _base("2026-11-25")
        state.update(_confirmed())
        out = await run_day(store, bus, state)
        return store, out

    store, out = asyncio.run(_run())
    hyp_id = out.get("structure_hypothesis", {}).get("input_id", "")
    # list_verdicts 按 hypothesis_id 过滤；三段汇总写入
    verdicts = asyncio.run(store.list_verdicts(hyp_id))
    assert verdicts
    result = verdicts[0]
    assert result["overall"] == "confirmed"
    assert result["open30"] is not None


def test_run_day_publishes_discussion_to_bus():
    """讨论流发布到 EventBus（供 SSE 消费）。"""
    async def _run():
        store = InMemoryMemoryStore()
        bus = EventBus()
        state = _base("2026-11-25")
        state.update(_confirmed())
        out = await run_day(store, bus, state)
        return bus, out

    bus, out = asyncio.run(_run())
    events = bus.get_events()
    # 至少收到 CLOSE 阶段的 badge 讨论
    kinds = {d.get("kind") for d in events}
    assert "badge" in kinds
    # 每个事件带 event_id（去重键）
    assert all(e.get("event_id") for e in events)


def test_run_day_updates_working_mem():
    """工作记忆更新：current_phase / trade_date / risk_tone。"""
    async def _run():
        store = InMemoryMemoryStore()
        bus = EventBus()
        state = _base("2026-11-25")
        state.update(_confirmed())
        await run_day(store, bus, state)
        return store

    store = asyncio.run(_run())
    assert asyncio.run(store.work_get("current_phase")) == "CLOSE"
    assert asyncio.run(store.work_get("trade_date")) == "2026-11-25"
    assert asyncio.run(store.work_get("risk_tone")) == "OK"


def test_run_day_risk_halt_sets_risk_tone():
    """情景 B：持仓 + 开盘证伪 → RISK_HALT，risk_tone=WARN。"""
    async def _run():
        store = InMemoryMemoryStore()
        bus = EventBus()
        state = _base("2026-11-26")
        state["holdings"] = [{"code": "600588", "name": "用友网络",
                              "avg_price": 40.0, "position_pct": 0.3}]
        state["sector_limit_up"] = 0
        state["fail_limit_rate"] = 0.30
        state["leader_board_time_ok"] = True
        state["advance_non_main"] = 150.0
        out = await run_day(store, bus, state)
        return store, out

    store, out = asyncio.run(_run())
    assert out.get("risk_halt") is True
    assert asyncio.run(store.work_get("risk_tone")) == "WARN"


def test_bus_dedup_same_event_id():
    """EventBus 去重：同一 event_id 二次 publish 只计一次。"""
    bus = EventBus()
    asyncio.run(bus.publish({"agent_id": "T", "event_id": "same"}))
    asyncio.run(bus.publish({"agent_id": "T", "event_id": "same"}))
    assert bus.dedup_count() == 1
    assert len(bus.get_events()) == 1


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
