"""D2 SSE 事件流（plan §5.2）。

对齐前端 ``contract.ts`` 事件模型：

.. code-block:: text

   event: phase        data: {"phase": "...", "at": "..."}
   event: discussion   data: {"agent_id": "...", "kind": "...", ...}
   event: verification data: {"hypothesis_id": "...", "stage": "...", "result": "..."}
   event: status       data: {"market_tone": "ATTACK", "risk_tone": "WARN", ...}
   event: heartbeat    data: {"ts": ...}

实现：``StreamingResponse`` + ``text/event-stream``；事件源 = :class:`EventBus`；
15s 心跳；支持 ``Last-Event-ID`` 断线续传（回放该 id 之后的事件）。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import AsyncIterator

from kagent.api.event_bus import EventBus


def sse_type(event: dict) -> str:
    """由事件内容推导 SSE ``event:`` 类型（与前端 contract.ts 对齐）。"""
    if "phase" in event:
        return "phase"
    if "market_tone" in event:
        return "status"
    if "hypothesis_id" in event and "result" in event:
        return "verification"
    if "agent_id" in event:
        return "discussion"
    return "event"


def format_sse_event(event: dict) -> str:
    """序列化单条 SSE 消息：``event: <type>\\ndata: <json>\\n\\n``。"""
    payload = json.dumps(event, ensure_ascii=False, default=str)
    return f"event: {sse_type(event)}\ndata: {payload}\n\n"


async def sse_stream(
    event_bus: EventBus,
    heartbeat_timeout: float = 15.0,
    last_event_id: str | None = None,
) -> AsyncIterator[str]:
    """SSE 流：先回放缓存事件（断线续传），再订阅新事件，空闲时发心跳。

    - ``heartbeat_timeout``：空闲超过该秒数发一次心跳（默认 15s，plan §5.2）。
    - ``last_event_id``：``Last-Event-ID`` 断线续传；None 则回放全部缓存。
    """
    # 1) 回放缓存事件（新订阅者 / 断线重连）
    for ev in event_bus.get_events():
        eid = ev.get("event_id", "")
        if last_event_id is None or eid > last_event_id:
            yield format_sse_event(ev)

    # 2) 订阅新事件 + 心跳
    q: asyncio.Queue[dict] = asyncio.Queue()
    await event_bus._subscribe_queue(q)
    try:
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=heartbeat_timeout)
                yield format_sse_event(ev)
            except asyncio.TimeoutError:
                yield (
                    "event: heartbeat\n"
                    f'data: {json.dumps({"ts": time.time()}, default=str)}\n\n'
                )
    finally:
        event_bus._unsubscribe_queue(q)
