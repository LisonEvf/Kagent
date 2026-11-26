"""记忆层四层读写（plan §13.9 / §13.10 + Phase 0 DoD：表创建且情景表只追加）。

用 InMemoryMemoryStore 覆盖：情景（只追加）/ 工作（TTL）/ 语义（版本化）/ 程序。
契约字段以真实 Schema 为准（ReviewCard 内含 StructureHypothesis）。
"""

from __future__ import annotations

import pytest

from kagent.memory import InMemoryMemoryStore
from kagent.contracts import (
    ReviewCard, StructureHypothesis, ScenarioPlan, Scenario,
    ScenarioPlanThreeGears, VerificationResult, RiskVerdict, DeviationRecord,
    SignalEvent, DivergenceFlag, JournalEntry, LLMCallRecord, LLMValidation,
)


@pytest.fixture
def store():
    return InMemoryMemoryStore()


def _verify_points() -> dict:
    from kagent.contracts.verification import VerifyPoint
    return {
        "auction": [VerifyPoint(stage="auction", text="竞价高开", metric="leader_open_pct")],
        "open30": [VerifyPoint(stage="open30", text="开盘涨停", metric="sector_limit_up")],
        "intraday": [VerifyPoint(stage="intraday", text="盘中异动", metric="sector_anomaly_count")],
    }


def _card() -> ReviewCard:
    return ReviewCard(
        structure_hypothesis=StructureHypothesis(
            guess="若放量突破前高则趋势延续，否则震荡",
            structure_type="trend_continuation",
            fallback_structure="range_bound",
            verify_points=_verify_points(),
            falsify_conditions=["量能不足", "跌破昨收"],
        ),
    )


# ---------------- 情景记忆：只追加 ----------------

async def test_insert_and_get_review_card(store):
    cid = await store.insert_review_card(_card())
    got = await store.get_review_card(cid)
    assert got is not None
    assert got.structure_hypothesis.guess.startswith("若")


async def test_append_structure_hypotheses(store):
    for i in range(3):
        await store.insert_structure_hypothesis(
            StructureHypothesis(
                guess=f"若条件{i}则趋势延续，否则震荡",
                structure_type="trend_continuation",
                fallback_structure="range_bound",
                verify_points=_verify_points(),
                falsify_conditions=[f"条件{i}不成立", "量能不足"],
            )
        )
    hyps = await store.list_structure_hypotheses("2026-11-25")
    assert len(hyps) == 3


async def test_append_only_events(store):
    for i in range(4):
        await store.append_event(SignalEvent(
            event_id=f"E{i}", agent_id="RiskAgent", kind="risk",
            conclusion="falsified", structure_type="range_bound", verdict="falsified",
            code="SH600519", sector=None, evidence=[],
        ))
    # 事件表只追加：4 条都在，无覆盖
    assert sum(1 for k in store._episodic if k.startswith("EVT:")) == 4


async def test_insert_scenario_risk_deviation(store):
    await store.insert_scenario_plan(ScenarioPlan(
        scenarios=ScenarioPlanThreeGears(
            above=Scenario(condition="超预期", action="持有", falsify=["回落"]),
            inline=Scenario(condition="符合预期", action="持有", falsify=["跌破"]),
            below=Scenario(condition="低于预期", action="减仓", falsify=["反弹"]),
        ),
        structure_hypothesis_ref="SH-001",
    ))
    await store.insert_risk_verdict(RiskVerdict(passed=True))
    await store.insert_deviation(DeviationRecord(
        plan_scenario="inline", actual_scenario="below", deviation="实际低于预期",
    ))
    assert any(k.startswith("SP:") for k in store._episodic)
    assert any(k.startswith("RV:") for k in store._episodic)
    assert any(k.startswith("DV:") for k in store._episodic)


# ---------------- 工作记忆：TTL ----------------

async def test_work_set_get_delete(store):
    await store.work_set("state", {"phase": "AFTER_HOURS_REVIEW"})
    assert await store.work_get("state") == {"phase": "AFTER_HOURS_REVIEW"}
    await store.work_delete("state")
    assert await store.work_get("state") is None


async def test_work_stream(store):
    await store.work_stream_append("events", {"type": "a"})
    await store.work_stream_append("events", {"type": "b"})
    items = await store.work_stream_range("events", "events-0", "events-99")
    assert len(items) == 2


# ---------------- 语义记忆：版本化 ----------------

async def test_threshold_versioning(store):
    await store.upsert_threshold("limit_up_threshold", 5, "v1.0", approved_by="human")
    await store.upsert_threshold("limit_up_threshold", 7, "v1.1", approved_by="human")
    latest = await store.get_effective_threshold("limit_up_threshold")
    assert latest == 7  # 取最新有效版本
    versions = await store.list_threshold_versions("limit_up_threshold")
    assert [v["version"] for v in versions] == ["v1.0", "v1.1"]


async def test_pending_threshold_change(store):
    await store.pending_threshold_change(DivergenceFlag(
        target="limit_up_threshold", observed=8.0, configured=5.0,
        gap_pct=60.0, direction="higher", suggestion="建议上调",
    ))
    assert len(store._working.get("pending_threshold_changes", [])) == 1


# ---------------- 程序记忆 ----------------

async def test_prompt_versioning(store):
    await store.upsert_prompt("P_REVIEW_01", "v1.0", "template-1", {"type": "object"})
    got = await store.get_prompt("P_REVIEW_01", "v1.0")
    assert got["template"] == "template-1"
    await store.upsert_rule("R_STRUCT_02", "v1.0", {"body": True})
    assert "R_STRUCT_02@v1.0" in store._procedural_rules


# ---------------- LLM 记录 ----------------

async def test_record_llm_call_and_journal(store):
    rec = LLMCallRecord(
        call_id="LLM-20261125-001", agent_id="ReviewAgent",
        prompt_id="P_REVIEW_01", prompt_version="v1.0", model="deepseek-chat",
        temperature=0.2, raw_response="{}", parsed_output={},
        validation=LLMValidation(schema_valid=True, field_refs=True,
                                  forbidden_words=True, format_ok=True,
                                  consistency=True, length_ok=True),
    )
    await store.record_llm_call(rec)
    assert "LLM:LLM-20261125-001" in store._episodic

    await store.record_journal(JournalEntry(
        session_id="s1", summary="复盘摘要", deviation_narrative="无重大偏差",
    ))
    assert any(k.startswith("JL:") for k in store._episodic)


# ---------------- 连接巡检 ----------------

async def test_memory_store_health(store):
    """goal：PostgreSQL/Redis 连接与巡检 —— InMemory 实现返回 ok。"""
    status = await store.health()
    assert status == {"store": "in_memory", "ok": True}
    assert status["ok"] is True
