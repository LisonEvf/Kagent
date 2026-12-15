"""Redis 工作记忆实现（plan §13.10 工作记忆）。

工作记忆用于当日状态 + 事件流，TTL 到次日 8:30。
未安装 redis-py 时提供占位，引导切换 InMemory。
"""

from __future__ import annotations

import json
from typing import Any

from .store import MemoryStore

try:
    import redis
    _HAS_REDIS = True
except Exception:  # noqa: BLE001
    _HAS_REDIS = False


class RedisMemoryStore(MemoryStore):
    """Redis 工作记忆实现。"""

    def __init__(self, redis_url: str, work_mem_ttl_seconds: int) -> None:
        if not _HAS_REDIS:
            raise ImportError(
                "redis-py 未安装，无法使用 RedisMemoryStore。"
                "安装：pip install redis；或本地/测试用 InMemoryMemoryStore。"
            )
        self._r = redis.from_url(redis_url)
        self._ttl = work_mem_ttl_seconds

    def close(self) -> None:
        try:
            self._r.close()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.memory.redis_store:36', exc, kind="degraded")

    # ---------- 工作记忆 ----------
    async def work_set(self, key: str, value, ttl_seconds: int | None = None) -> None:
        self._r.set(key, json.dumps(value, default=str), ex=ttl_seconds or self._ttl)

    async def work_get(self, key: str):
        raw = self._r.get(key)
        return json.loads(raw) if raw is not None else None

    async def work_delete(self, key: str) -> None:
        self._r.delete(key)

    async def work_stream_append(self, stream: str, entry: dict) -> str:
        eid = self._r.incr(f"{stream}:seq")
        self._r.set(f"{stream}:{eid}", json.dumps(entry, default=str), ex=self._ttl)
        return f"{stream}:{eid}"

    async def work_stream_range(self, stream: str, start: str, end: str) -> list[dict]:
        out = []
        for k in self._r.scan_iter(match=f"{stream}:*"):
            if k.decode() == f"{stream}:seq":
                continue
            eid = k.decode().split(":")[-1]
            if start <= eid <= end:
                raw = self._r.get(k)
                out.append(json.loads(raw))
        return out

    # ---------- 连接巡检 ----------
    async def health(self) -> dict[str, Any]:
        self._r.ping()
        return {"store": "redis", "ok": True}
