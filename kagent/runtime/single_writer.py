"""SignalEvent 单写者（plan §5.4 / §16.7 · D5）。

多个 Agent / 进程可能同时触发信号事件。为避免并发重复写入，写事件前必须获取
``lock:events:{date}`` 锁：

- Redis（生产）：``SET NX PX 5000``，拿到锁才写，拿不到 → 跳过并计数；
- 进程内（测试 / 单机）：``asyncio.Lock`` 串行化，配合 :meth:`MemoryStore.append_event`
  按 ``event_id`` 幂等（同事件只存一条）。
"""

from __future__ import annotations

import asyncio

# 锁键前缀 / 持有 TTL（毫秒）
LOCK_PREFIX = "lock:events:"
LOCK_TTL_MS = 5000


class SingleWriter:
    """信号事件单写者。

    :param lock_prefix: 锁键前缀，默认 ``lock:events:``（最终键
        ``lock:events:{date}``）。
    :param ttl_ms: Redis 锁持有 TTL；缺省 5s。
    :param client: redis-py 客户端；缺省 None 走进程内 asyncio 锁。
    """

    def __init__(
        self,
        lock_prefix: str = LOCK_PREFIX,
        ttl_ms: int = LOCK_TTL_MS,
        client: object | None = None,
    ) -> None:
        self._lock_prefix = lock_prefix
        self._ttl_ms = ttl_ms
        self._client = client
        self._async_lock = asyncio.Lock()
        self._held_key: str | None = None
        self._skipped = 0

    def lock_key(self, date: str) -> str:
        return f"{self._lock_prefix}{date}"

    async def acquire(self, date: str | None = None) -> bool:
        """获取单写锁。

        Redis：``SET NX PX``，成功返回 True，失败（已被占用）跳过并计数；
        进程内：``asyncio.Lock`` 串行化（总是可获取，等待前序释放）。
        """
        if self._client is not None:
            key = self.lock_key(date or "")
            acquired = bool(self._client.set(key, 1, nx=True, px=self._ttl_ms))
            if not acquired:
                self._skipped += 1
                return False
            self._held_key = key
            return True
        await self._async_lock.acquire()
        return True

    def release(self) -> None:
        if self._client is not None and self._held_key is not None:
            try:  # pragma: no cover - Redis 清理
                self._client.delete(self._held_key)
            except Exception as exc:  # noqa: BLE001,S110
                from kagent.runtime import faults as _faults
                _faults.record('silent.runtime.single_writer:66', exc, kind="degraded")
            self._held_key = None
        elif self._async_lock.locked():
            self._async_lock.release()

    @property
    def skipped(self) -> int:
        """因拿不到锁而跳过写入的次数。"""
        return self._skipped
