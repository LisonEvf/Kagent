"""D1 API + D2 SSE（plan §5.1 / §5.2）。

- D1：`/health`、`/status`、回放端点、4 类人工写端点；红线：无下单接口。
- D2：`/sse` 事件流——`event:` 类型 + `data:` JSON、15s 心跳、event_id 去重。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.api.sse import sse_stream
from kagent.contracts.human_decision import HumanDecision
from kagent.contracts.plan import ScenarioPlan, Scenario
from kagent.contracts.review import ReviewCard, StructureHypothesis
from kagent.contracts.verification import (
    VerificationResult,
    VerificationVerdict,
)
from kagent.memory.store import InMemoryMemoryStore


# ───────────────  fixtures ───────────────

@pytest.fixture
def deps() -> tuple[InMemoryMemoryStore, EventBus, "object"]:
    store = InMemoryMemoryStore()
    bus = EventBus()
    app = create_app(store, bus)
    return store, bus, app


async def _seed(store: InMemoryMemoryStore) -> None:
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
    hyp = StructureHypothesis(
        guess="若龙头高开≥2%且有量则抱团延续，否则震荡",
        date="2026-11-25", structure_type="抱团延续", fallback_structure="震荡",
        falsify_conditions=["龙头低开≥2%", "板块涨停<3"], input_id="H-20261125",
    )
    await store.insert_structure_hypothesis(hyp)
    await store.insert_review_card(ReviewCard(date="2026-11-25", structure_hypothesis=hyp))
    await store.insert_verification(
        VerificationResult(
            structure_type="抱团延续", hypothesis_id="H-20261125",
            auction=VerificationVerdict(stage="auction", hypothesis_id="H-20261125",
                                        result="confirmed", confirmed=2,
                                        falsified=0, written_by="AuctionAgent"),
            open30=VerificationVerdict(stage="open30", hypothesis_id="H-20261125",
                                       result="confirmed", confirmed=2,
                                       falsified=0, written_by="Open30Agent"),
            overall="confirmed",
        )
    )


# ─────────────── D1 API ───────────────

def test_health(deps) -> None:
    _, _, app = deps
    with TestClient(app) as client:
        r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["store"]["ok"] is True


def test_status_reads_working_mem(deps) -> None:
    store, _, app = deps

    async def _populate() -> None:
        await store.work_set("current_phase", "INTRADAY")
        await store.work_set("current_position", 0.42)
        await store.work_set("risk_tone", "WARN")
        await store.work_set("trade_date", "2026-11-25")

    asyncio.run(_populate())
    with TestClient(app) as client:
        r = client.get("/status")
    assert r.status_code == 200
    body = r.json()
    assert body["phase"] == "INTRADAY"
    assert body["current_position"] == 0.42
    assert body["risk_tone"] == "WARN"


def test_playback_endpoints(deps) -> None:
    store, _, app = deps

    async def _populate() -> None:
        await _seed(store)

    asyncio.run(_populate())
    with TestClient(app) as client:
        assert len(client.get("/api/plan/2026-11-25").json()) == 1
        assert len(client.get("/api/verdicts/H-20261125").json()) == 1
        assert len(client.get("/api/review/2026-11-25").json()) == 1
        assert client.get("/api/plan/1999-01-01").json() == []


def test_plan_decision_target_enforced(deps) -> None:
    _, _, app = deps
    with TestClient(app) as client:
        ok = client.post(
            "/api/plan/H-1/decision",
            json=HumanDecision(action="confirm", target="H-1").model_dump(mode="json"),
        )
    assert ok.status_code == 200
    assert ok.json()["published"] is True
    # target 与路径 id 不符 → 400
    bad = client.post(
        "/api/plan/H-1/decision",
        json=HumanDecision(action="confirm", target="H-2").model_dump(mode="json"),
    )
    assert bad.status_code == 400


def test_threshold_approve_reject(deps) -> None:
    _, _, app = deps
    with TestClient(app) as client:
        assert client.post("/api/threshold/g1/approve",
                           json={"action": "approve", "reason": "达标"}).status_code == 200
        assert client.post("/api/threshold/g1/reject",
                           json={"action": "reject", "reason": "不达标"}).status_code == 200


def test_no_trade_endpoint(deps) -> None:
    """红线：API 不提供"提交交易/下单"接口。"""
    _, _, app = deps
    paths = {r.path for r in app.routes}
    for p in paths:
        assert "order" not in p.lower()
        assert "place" not in p.lower()


# ─────────────── D2 SSE ───────────────

async def test_publish_subscribe() -> None:
    bus = EventBus()
    got: list[dict] = []

    async def collect() -> None:
        async for ev in bus.subscribe():
            got.append(ev)
            break

    task = asyncio.create_task(collect())
    await asyncio.sleep(0.05)
    await bus.publish({"agent_id": "Test", "kind": "discussion", "text": "hi"})
    await asyncio.wait_for(task, timeout=1)
    assert got[0]["text"] == "hi"
    assert got[0]["event_id"]


async def test_dedup_single_push() -> None:
    bus = EventBus()
    await bus.publish({"agent_id": "T", "event_id": "same"})
    await bus.publish({"agent_id": "T", "event_id": "same"})
    assert bus.dedup_count() == 1
    assert len(bus.get_events()) == 1


async def test_sse_heartbeat() -> None:
    bus = EventBus()
    gen = sse_stream(bus, heartbeat_timeout=0.2)
    msg = await asyncio.wait_for(gen.__anext__(), timeout=2)
    assert "heartbeat" in msg


async def test_sse_event_format() -> None:
    bus = EventBus()
    await bus.publish({"agent_id": "Test", "kind": "discussion", "text": "hi"})
    gen = sse_stream(bus, heartbeat_timeout=10)
    msg = await asyncio.wait_for(gen.__anext__(), timeout=1)
    assert msg.startswith("event: discussion")
    payload = json.loads(msg.split("data: ", 1)[1])
    assert payload["text"] == "hi"


async def test_sse_replay_then_publish_does_not_drop_event() -> None:
    """先回放旧事件、再在消费旧事件期间发布的新事件不能丢（订阅先于回放）。"""
    bus = EventBus()
    await bus.publish({"agent_id": "T", "event_id": "old", "text": "old"})
    gen = sse_stream(bus, heartbeat_timeout=2)
    first = await asyncio.wait_for(gen.__anext__(), timeout=1)
    assert "old" in first
    await bus.publish({"agent_id": "T", "event_id": "new", "text": "new"})
    nxt = await asyncio.wait_for(gen.__anext__(), timeout=1)
    assert json.loads(nxt.split("data: ", 1)[1])["event_id"] == "new"
    await gen.aclose()


def test_event_bus_resume_uses_id_lookup_not_lexicographic_order() -> None:
    snapshot = [
        {"event_id": "z-event"},
        {"event_id": "a-event"},
        {"event_id": "m-event"},
    ]
    assert EventBus.events_after(snapshot, "a-event") == [{"event_id": "m-event"}]
    # 未知 id（历史被截断）重放全部，不靠字符串大小猜位置。
    assert EventBus.events_after(snapshot, "not-found") == snapshot


def test_sse_endpoint_returns_streaming(deps) -> None:
    """/sse 端点返回 StreamingResponse（media_type=text/event-stream）。

    流式响应永不终止，故不通过 TestClient 消费（会阻塞）；直接 await 端点协程，
    验证返回类型与 media_type（流式行为由 sse_stream 单测覆盖）。
    """
    import asyncio

    from starlette.requests import Request

    _, _, app = deps
    route = next(r for r in app.routes if r.path == "/sse")
    endpoint = route.endpoint
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "GET", "path": "/sse", "raw_path": b"/sse",
        "query_string": b"", "headers": [], "server": ("localhost", 80),
        "client": ("127.0.0.1", 1), "scheme": "http",
    }

    async def _run() -> object:
        return await endpoint(Request(scope))

    resp = asyncio.run(_run())
    assert isinstance(resp, StreamingResponse)
    assert resp.media_type == "text/event-stream"
