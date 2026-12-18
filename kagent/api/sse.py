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


def enable_sse_disconnect_listener(scope: dict) -> None:
    """让 StreamingResponse 真正监听客户端断开（修 uvicorn 0.29 + Starlette 0.46）。

    uvicorn 0.29 宣称 ASGI spec 2.4，Starlette 0.46 在 2.4 路径下把「客户端断开」
    交给 send 抛 OSError；但 uvicorn 0.29 的 send 不会抛。结果是浏览器关掉 SSE
    后生成器还一直跑（`/api/v2/stream` 和 `/sse` 都会残留，心跳继续写空连接，
    管理台的 active_sse 也永远不归零）。

    对单个 SSE 请求的 scope 强制降到 2.3，Starlette 就会走 ``listen_for_disconnect``
    任务组分支，断开时取消生成器 → `finally` 清理、连接计数正确归零。
    """
    asgi = scope.setdefault("asgi", {})
    asgi["spec_version"] = "2.3"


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
