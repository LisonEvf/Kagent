"""D1 回放查询（plan §5.1 / §13.9）：store 按 date / hypothesis_id 只读回放。

为 D1 API 的 `/api/review/{date}`、`/api/plan/{date}`、`/api/verdicts/{hypothesis_id}`
提供数据源。查询只读、不修改已有记录（plan §0 协议 4）。
"""

from __future__ import annotations

import asyncio

import pytest

from kagent.contracts.plan import ScenarioPlan, Scenario
from kagent.contracts.review import ReviewCard, StructureHypothesis
from kagent.contracts.verification import (
    VerificationResult,
    VerificationVerdict,
)
from kagent.memory.store import InMemoryMemoryStore


@pytest.fixture
def store() -> InMemoryMemoryStore:
    return InMemoryMemoryStore()


async def _seed(store: InMemoryMemoryStore) -> None:
    """写入两条日期不同、一条假设卡 id 相同的回放数据。"""
    await store.insert_scenario_plan(
        ScenarioPlan(
            date="2026-11-25",
            scenarios={"above": Scenario(condition="高开3%", action="加仓",
                                         falsify=["低开"]),
                       "inline": Scenario(condition="平开", action="持有",
                                          falsify=["跌破"]),
                       "below": Scenario(condition="低开3%", action="减仓",
                                          falsify=["拉回"])},
        )
    )
    await store.insert_scenario_plan(
        ScenarioPlan(
            date="2026-11-26",
            scenarios={"above": Scenario(condition="高开3%", action="加仓",
                                         falsify=["低开"]),
                       "inline": Scenario(condition="平开", action="持有",
                                          falsify=["跌破"]),
                       "below": Scenario(condition="低开3%", action="减仓",
                                          falsify=["拉回"])},
        )
    )

    hyp = StructureHypothesis(
        guess="若龙头高开≥2%且有量则抱团延续，否则震荡",
        date="2026-11-25",
        structure_type="抱团延续",
        fallback_structure="震荡",
        falsify_conditions=["龙头低开≥2%", "板块涨停<3"],
        input_id="H-20261125",
    )
    await store.insert_structure_hypothesis(hyp)
    await store.insert_review_card(ReviewCard(date="2026-11-25",
                                               structure_hypothesis=hyp))

    await store.insert_verification(
        VerificationResult(
            structure_type="抱团延续",
            hypothesis_id="H-20261125",
            auction=VerificationVerdict(
                stage="auction", hypothesis_id="H-20261125", result="confirmed",
                confirmed=2, falsified=0, pending=0, written_by="AuctionAgent",
            ),
            open30=VerificationVerdict(
                stage="open30", hypothesis_id="H-20261125", result="confirmed",
                confirmed=2, falsified=0, pending=0, written_by="Open30Agent",
            ),
            overall="confirmed",
        )
    )


async def test_list_scenario_plans_by_date(store: InMemoryMemoryStore) -> None:
    await _seed(store)
    plans = await store.list_scenario_plans("2026-11-25")
    assert len(plans) == 1
    assert plans[0]["date"] == "2026-11-25"
    # 另一天的预案不在其中
    assert len(await store.list_scenario_plans("2026-11-26")) == 1


async def test_list_verdicts_by_hypothesis_id(store: InMemoryMemoryStore) -> None:
    await _seed(store)
    # 任一阶段匹配即返回整条汇总
    verdicts = await store.list_verdicts("H-20261125")
    assert len(verdicts) == 1
    assert verdicts[0]["open30"]["result"] == "confirmed"
    # 不匹配 → 空
    assert await store.list_verdicts("H-OTHER") == []


async def test_list_review_cards_by_date(store: InMemoryMemoryStore) -> None:
    await _seed(store)
    cards = await store.list_review_cards("2026-11-25")
    assert len(cards) == 1
    assert cards[0]["date"] == "2026-11-25"


def test_sync_suite() -> None:
    """pytest 同步入口（asyncio 自动运行 async 用例）。"""
    asyncio.run(_run())


async def _run() -> None:
    s = InMemoryMemoryStore()
    await _seed(s)
    assert len(await s.list_scenario_plans("2026-11-25")) == 1
    assert len(await s.list_verdicts("H-20261125")) == 1
    assert len(await s.list_review_cards("2026-11-25")) == 1
