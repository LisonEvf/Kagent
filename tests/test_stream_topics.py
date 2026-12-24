"""SSE topic 快照（tick/market）：首帧完整 snapshot、默认关闭（2026-12-24）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from kagent.live import api as live_api


def _req():
    return SimpleNamespace(scope={})


def _parse(chunk: str) -> tuple[str, dict]:
    event, data = "", {}
    for line in chunk.splitlines():
        if line.startswith("event: "):
            event = line[len("event: "):]
        elif line.startswith("data: "):
            data = json.loads(line[len("data: "):])
    return event, data


async def test_stream_topics_emit_ready_and_full_snapshots(monkeypatch):
    tick = {"seq": 7, "quality": "ok", "error": "", "ts": "2026-12-24T09:30:01",
            "indexes": [], "leaders": [], "holdings": []}
    market = {"meta": {"observed_at": "2026-12-24T09:30:00"},
              "market": {"structure": {"type": "震荡"}},
              "phase": {"name": "OPEN_VERIFY", "note": ""}, "pulse": {"seq": 1}}
    monkeypatch.setattr(live_api, "_tick_payload", lambda: tick)
    monkeypatch.setattr(live_api, "_sse_market_payload", lambda: market)
    resp = await live_api.stream(_req(), 0, "tick,market")
    gen = resp.body_iterator
    chunks = []
    try:
        for _ in range(4):
            chunks.append(await asyncio.wait_for(gen.__anext__(), timeout=2))
    finally:
        await gen.aclose()
    assert chunks[0] == "retry: 3000\n\n"
    event, data = _parse(chunks[1])
    assert event == "stream.ready" and data["initial_state"] == "snapshot"
    assert data["topics"] == ["market", "tick"]
    types = [_parse(c) for c in chunks[2:]]
    assert types[0][0] == "tick.snapshot" and types[0][1] == tick
    assert types[1][0] == "market.snapshot" and types[1][1] == market


async def test_stream_topics_rejects_unknown_topic():
    with pytest.raises(HTTPException) as ei:
        await live_api.stream(_req(), 0, "tick,nope")
    assert ei.value.status_code == 400


async def test_stream_without_topics_stays_legacy_first_chunk():
    resp = await live_api.stream(_req(), 0, "")
    gen = resp.body_iterator
    try:
        first = await asyncio.wait_for(gen.__anext__(), timeout=2)
    finally:
        await gen.aclose()
    assert first == "retry: 3000\n\n"

