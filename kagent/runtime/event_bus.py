"""D2 事件总线（plan §5.2 / §5.5）。

进程内发布/订阅：供 SSE 消费。事件带 ``event_id`` 去重（同一事件只推一次）。
未接入 Redis Pub/Sub 时（本地/测试）提供 :class:`InMemoryEventBus`；生产可替换为
``RedisEventBus``（``work:{date}:events`` Stream + Pub/Sub）。
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any, AsyncIterator
from uuid import uuid4


class EventBus:
    """进程内事件总线。

    - ``publish(event)``：广播到所有订阅者，返回 ``event_id``（去重键）。
    - ``subscribe()``：异步生成器，yield 每个事件。
    - ``get_events()``：历史事件（供测试/回放）。
    """

    MAX_HISTORY = 2000

    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[Any]] = []
        self._events: deque[dict] = deque(maxlen=self.MAX_HISTORY)
        self._seen: set[str] = set()  # event_id 去重
        self._seen_order: deque[str] = deque()

    async def publish(self, event: dict) -> str:
        """广播事件；同一 ``event_id`` 只推一次（plan §5.5 stream id 去重）。"""
        eid = event.get("event_id") or uuid4().hex
        if eid in self._seen:
            return eid
        self._seen.add(eid)
        self._seen_order.append(eid)
        while len(self._seen_order) > self.MAX_HISTORY:
            self._seen.discard(self._seen_order.popleft())
        event = {**event, "event_id": eid}
        self._events.append(event)
        for q in list(self._subscribers):
            await q.put(event)
        return eid

    async def subscribe(self) -> AsyncIterator[dict]:
        """订阅事件流；关闭时自动取消订阅。"""
        q: asyncio.Queue[dict] = asyncio.Queue()
        self._subscribers.append(q)
        try:
            while True:
                yield await q.get()
        finally:
            self._subscribers.remove(q)

    # SSE 流通过队列直接取数（带心跳超时）
    async def _subscribe_queue(self, q: asyncio.Queue[dict]) -> None:
        self._subscribers.append(q)

    def _unsubscribe_queue(self, q: asyncio.Queue[dict]) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def get_events(self) -> list[dict]:
        """历史事件快照（顺序即发布顺序）。"""
        return list(self._events)

    def snapshot_and_subscribe(self) -> tuple[list[dict], asyncio.Queue[dict]]:
        """同步完成「取历史快照 + 注册队列」；中间不 await，不会漏事件。"""
        q: asyncio.Queue[dict] = asyncio.Queue()
        self._subscribers.append(q)
        return list(self._events), q

    @staticmethod
    def events_after(snapshot: list[dict], last_event_id: str | None) -> list[dict]:
        """按 id 定位续传位置；未知 id 重放全部（至少一次），不做字典序猜测。"""
        if not last_event_id:
            return list(snapshot)
        for i in range(len(snapshot) - 1, -1, -1):
            if snapshot[i].get("event_id") == last_event_id:
                return snapshot[i + 1:]
        return list(snapshot)

    def dedup_count(self) -> int:
        """去重计数（同一 event_id 多次 publish 仍计 1）。"""
        return len(self._seen)
