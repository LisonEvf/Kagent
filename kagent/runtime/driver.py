"""D3/D4 运行驱动（plan §5.4）：跑一个交易日闭环 → 记忆落库 → 发布事件到总线。

连接主链「三段验证 → 徽章回写 → 记忆落库 → SSE」：
- :func:`run_day` 跑 :func:`invoke_orchestrator` 得到当日闭环输出；
- :func:`run_day_checkpointed`（plan D4）带人工中断：在 PLAN_READY / AUCTION
  挂起等人工决策，resume 后从 checkpoint 继续（不重跑已执行节点），闭环后落库；
- 把结构化输出写记忆层（store）：review_card / structure_hypothesis /
  scenario_plan / verification / signal_event / journal / deviation；
- 把讨论流（discussion）发布到 :class:`EventBus`（供 SSE 消费）；
- 更新工作记忆（current_phase / trade_date / risk_tone / current_position）。

仅用可导入的 :class:`InMemoryMemoryStore`（psycopg2 未安装，postgres_store 经
audit 标记为 broken）；EventBus 用进程内实现（kagent.api.event_bus）。
"""

from __future__ import annotations

from collections.abc import Callable

from langgraph.types import Command

from kagent.agents.badge import STAGE_ORDER
from kagent.agents.orchestrator import (
    RECURSION_LIMIT,
    _validate_initial,
    compile_orchestrator,
    invoke_orchestrator,
)
from kagent.runtime.event_bus import EventBus
from kagent.contracts.journal import DeviationRecord, JournalEntry
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.review import ReviewCard, StructureHypothesis
from kagent.contracts.signal import SignalEvent
from kagent.contracts.verification import VerificationResult, VerificationVerdict
from kagent.memory.store import MemoryStore


async def run_day(store: MemoryStore, event_bus: EventBus,
                  initial: dict | None = None) -> dict:
    """跑一个交易日闭环并记忆落库（plan §5.4）。"""
    out = invoke_orchestrator(initial)

    # 1. 结构化输出写记忆层（plan §5.3 insert_* / append_event / record_journal）
    await _write_outputs(store, out)

    # 2. 讨论流发布到总线（供 SSE 消费）
    for d in out.get("discussion", []):
        await event_bus.publish(d)

    # 3. 更新工作记忆（供 /status 与状态条）
    await store.work_set("current_phase", out.get("phase"))
    await store.work_set("trade_date", out.get("trade_date", ""))
    await store.work_set("risk_tone", "WARN" if out.get("risk_halt") else "OK")
    if out.get("current_position") is not None:
        await store.work_set("current_position", out["current_position"])

    return out


def _interrupts(result: dict) -> bool:
    """plan D4：invoke 输出里挂起（interrupt）标记。

    langgraph 在节点内调用 ``interrupt()`` 后，``invoke()`` 返回的部分状态会带
    ``__interrupt__`` 键（list）；据此判断是否停在人工点待 resume。
    """
    return bool(result.get("__interrupt__"))


async def run_day_checkpointed(
    store: MemoryStore,
    event_bus: EventBus,
    initial: dict | None,
    *,
    checkpointer: object,
    thread_id: str,
    decision_provider: Callable[[dict], object],
) -> dict:
    """plan D4：带人工中断的交易日闭环（plan §5.4）。

    - ``checkpointer``：持久化 checkpoint（生产 PostgresSaver；测试 MemorySaver）。
      进程重启后仍可从同一 checkpointer resume（checkpoint 不落进程内存）；
    - ``thread_id``：按交易日隔离 checkpoint；
    - ``decision_provider(interrupt_value) -> resume_value``：每次 ``interrupt()``
      挂起时被调用，返回 resume value（如 PLAN_READY 处返回 ``{"confirmed": bool}``）。

    流程：编译带 checkpointer 的状态机 → invoke 到第一个人工点挂起 →
    调 ``decision_provider`` 得 resume value → ``Command(resume=...)`` 从 checkpoint
    继续（不重跑已执行节点）→ 重复直到闭环结束 → 记忆落库 + 发布事件（复用
    :func:`_write_outputs`）。返回最终闭环输出。
    """
    graph = compile_orchestrator(checkpointer=checkpointer)
    config = {
        "recursion_limit": RECURSION_LIMIT,
        "configurable": {"thread_id": thread_id, "human_in_the_loop": True},
    }

    result = graph.invoke(_validate_initial(initial or {"phase": "IDLE"}), config=config)
    while _interrupts(result):
        interrupt_value = result["__interrupt__"][0].value
        resume_value = decision_provider(interrupt_value)
        result = graph.invoke(Command(resume=resume_value), config=config)

    out = result
    await _write_outputs(store, out)

    for d in out.get("discussion", []):
        await event_bus.publish(d)

    await store.work_set("current_phase", out.get("phase"))
    await store.work_set("trade_date", out.get("trade_date", ""))
    await store.work_set("risk_tone", "WARN" if out.get("risk_halt") else "OK")
    if out.get("current_position") is not None:
        await store.work_set("current_position", out["current_position"])

    return out


async def _write_outputs(store: MemoryStore, out: dict) -> None:
    """把闭环输出写记忆层。"""
    rc_raw = out.get("review_card")
    if rc_raw:
        await store.insert_review_card(ReviewCard(**rc_raw))

    hyp_raw = out.get("structure_hypothesis")
    if hyp_raw:
        await store.insert_structure_hypothesis(StructureHypothesis(**hyp_raw))

    plan_raw = out.get("scenario_plan")
    if plan_raw:
        await store.insert_scenario_plan(ScenarioPlan(**plan_raw))

    await _write_verification(store, out)

    for e in out.get("signal_events", []):
        event = e if isinstance(e, SignalEvent) else SignalEvent(**e)
        await store.append_event(event, out.get("trade_date", ""))

    j_raw = out.get("journal_entry")
    if j_raw:
        await store.record_journal(JournalEntry(**j_raw))

    for r in out.get("deviation_records", []):
        await store.insert_deviation(DeviationRecord(**r))


async def _write_verification(store: MemoryStore, out: dict) -> None:
    """从 verification_records 构建三段汇总（plan §13.4）。

    徽章只由验证 Agent 写入（B4/002）：insert_verification 校验 written_by 白名单。
    overall 取最新 stage 的 result（与 BadgeProjection.of 同口径）。
    """
    records = out.get("verification_records") or []
    hyp_raw = out.get("structure_hypothesis") or {}
    hyp_id = hyp_raw.get("input_id") or f"H-{out.get('trade_date', 'day')}"
    structure_type = (
        hyp_raw.get("structure_type") or out.get("structure_type", "")
    )

    mine = [v for v in records if v.get("hypothesis_id") == hyp_id]
    if not mine:
        return

    result = VerificationResult(structure_type=structure_type, overall="pending")
    for v in mine:
        verdict = VerificationVerdict(**v)
        if verdict.stage == "auction":
            result.auction = verdict
        elif verdict.stage == "open30":
            result.open30 = verdict
        elif verdict.stage == "intraday":
            result.intraday = verdict

    latest = max(mine, key=lambda r: STAGE_ORDER.get(r.get("stage"), 99))
    result.overall = latest.get("result", "pending")
    await store.insert_verification(result)
