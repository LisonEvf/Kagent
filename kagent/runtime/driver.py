"""D3 运行驱动（plan §5.4）：跑一个交易日闭环 → 记忆落库 → 发布事件到总线。

连接主链「三段验证 → 徽章回写 → 记忆落库 → SSE」：
- 跑 :func:`invoke_orchestrator` 得到当日闭环输出；
- 把结构化输出写记忆层（store）：review_card / structure_hypothesis /
  scenario_plan / verification / signal_event / journal / deviation；
- 把讨论流（discussion）发布到 :class:`EventBus`（供 SSE 消费）；
- 更新工作记忆（current_phase / trade_date / risk_tone / current_position）。

仅用可导入的 :class:`InMemoryMemoryStore`（psycopg2 未安装，postgres_store 经
audit 标记为 broken）；EventBus 用进程内实现（kagent.api.event_bus）。
"""

from __future__ import annotations

from kagent.agents.badge import STAGE_ORDER
from kagent.agents.orchestrator import invoke_orchestrator
from kagent.api.event_bus import EventBus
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
        await store.append_event(event)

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
