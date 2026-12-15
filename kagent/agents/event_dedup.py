"""事件去重（plan §12.2 / §16.7 单写者 · D5 改 Redis）。

:class:`EventDedup` 对 :class:`SignalEvent` 做「同事件 30 分钟不重复」：

- 去重键（plan §5.1 口径）：优先 ``event_type + target``；二者缺失时回退到完整
  语义 ``(agent_id, kind, code, sector, conclusion)``，避免不同事件被折叠。
- **去重状态外置到后端**（修 N-02：旧实现每次重建实例 → 生产失效）：
  - 生产默认 :class:`RedisDedupBackend`（``SET NX EX 1800``，key
    ``dedup:{event_type}:{target}``，跨进程/跨实例生效）；
  - 未配置 Redis 时回退共享内存 :class:`InMemoryDedupBackend`（进程内跨实例生效）。

单写者语义：调用方在写入记忆层（``memory.append_event``）前必须先调用
``should_emit``；仅返回 True 时才写入，避免并发重复。
"""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from collections import defaultdict

from kagent.contracts.signal import SignalEvent

# 去重窗口（毫秒）= 30 分钟，与 Redis EX 秒数对应
DEDUP_WINDOW_MS = 30 * 60 * 1000

# Redis 键前缀
DEDUP_KEY_PREFIX = "dedup:"


class DedupBackend(ABC):
    """去重后端抽象：``acquire`` 返回 True 表示「首次写入，应放行」。

    语义等价 Redis ``SET key 1 NX EX ttl``：键已存在（窗口内）→ False；
    键不存在 → 写入并返回 True。
    """

    @abstractmethod
    def acquire(self, key: str, ttl_ms: int, now_ms: float | None = None) -> bool:
        """尝试占用 ``key`` ``ttl_ms`` 毫秒。True=新占用（放行），False=窗口内重复。"""


class InMemoryDedupBackend(DedupBackend):
    """进程内去重后端（测试 / 未装 redis 时的降级）。

    用 ``key -> 过期时间戳(毫秒)`` 模拟 Redis ``SET NX EX``；支持注入 ``now_ms``。
    """

    def __init__(self) -> None:
        self._store: dict[str, float] = {}

    def acquire(self, key: str, ttl_ms: int, now_ms: float | None = None) -> bool:
        now = now_ms if now_ms is not None else _now_ms()
        existing = self._store.get(key)
        if existing is not None and existing > now:
            return False  # 窗口内已占用
        self._store[key] = now + ttl_ms
        # 惰性清理过期键
        self._store = {k: v for k, v in self._store.items() if v > now}
        self._store[key] = now + ttl_ms
        return True

    def reset(self) -> None:
        self._store.clear()


class RedisDedupBackend(DedupBackend):
    """Redis 去重后端（生产）：``SET NX EX``。

    :param client: redis-py 客户端（``redis.from_url(url)``）。
    :param prefix: 键前缀，默认 ``dedup:``（最终键 ``dedup:{event_type}:{target}``）。
    """

    def __init__(self, client: object, prefix: str = DEDUP_KEY_PREFIX) -> None:
        self._r = client
        self._prefix = prefix

    def acquire(self, key: str, ttl_ms: int, now_ms: float | None = None) -> bool:
        # 30 分钟窗口 → EX 1800 秒（向下取整，至少 1 秒）
        ex = max(1, ttl_ms // 1000)
        val = self._r.set(f"{self._prefix}{key}", 1, nx=True, ex=ex)
        return bool(val)

    def reset(self) -> None:
        try:  # pragma: no cover - 仅清理测试
            self._r.delete(f"{self._prefix}*")
        except Exception as exc:  # noqa: BLE001,S110
            from kagent.runtime import faults as _faults
            _faults.record('silent.agents.event_dedup:88', exc, kind="degraded")


def _default_backend() -> DedupBackend:
    """默认后端：配置了 Redis URL 用 Redis，否则共享内存。"""
    url = os.environ.get("KAGENT_REDIS_URL")
    if url:
        try:
            import redis  # 懒加载：未装 redis 时不报错
            return RedisDedupBackend(redis.from_url(url))
        except Exception:  # noqa: BLE001
            # 连接不可用时降级到内存，避免生产进程崩溃
            return InMemoryDedupBackend()
    return InMemoryDedupBackend()


class EventDedup:
    """同事件 30 分钟去重。

    :param window_ms: 去重窗口（毫秒），默认 30 分钟。
    :param backend: 去重后端；缺省用进程内内存后端。生产可通过
        :func:`get_dedup` 注入 :class:`RedisDedupBackend`。
    """

    def __init__(self, window_ms: int = DEDUP_WINDOW_MS, backend: DedupBackend | None = None) -> None:
        self.window_ms = window_ms
        self._backend = backend or InMemoryDedupBackend()
        self._suppress_count: dict[str, int] = defaultdict(int)

    @staticmethod
    def dedup_key(event: SignalEvent) -> str:
        """去重键（plan §5.1）：``event_type + target`` 优先，回退完整语义。

        新契约（plan §7.4）事件带 ``type``/``target`` → 按此去重；
        旧事件无二者时回退 ``(agent_id, kind, code, sector, conclusion)``，
        保证不同事件互不折叠。
        """
        etype = (event.type or "").strip()
        target = (event.target or "").strip()
        if etype and target:
            return f"{etype}:{target}"
        return "|".join([
            event.agent_id or "",
            event.kind or "",
            event.code or "",
            event.sector or "",
            event.conclusion or "",
        ])

    def should_emit(self, event: SignalEvent, now_ms: float | None = None) -> bool:
        """判定事件是否应被发出。

        :param event: 待发出的信号事件。
        :param now_ms: 当前时间戳（毫秒），可注入用于测试（仅内存后端生效）。
        :returns: True=放行，False=被抑制（窗口内重复）。
        """
        key = self.dedup_key(event)
        if self._backend.acquire(key, self.window_ms, now_ms):
            return True
        self._suppress_count[key] += 1
        return False

    def suppress_count(self, event: SignalEvent) -> int:
        """返回某事件被抑制的次数。"""
        return self._suppress_count[self.dedup_key(event)]

    def reset(self) -> None:
        """清空去重状态（用于测试隔离）。"""
        self._backend.reset()
        self._suppress_count.clear()


# ────────────── 生产共享实例 ──────────────

_default_dedup: EventDedup | None = None
_default_backend_instance: DedupBackend | None = None


def get_dedup(backend: DedupBackend | None = None) -> EventDedup:
    """返回长生命周期共享去重实例（修 N-02：跨调用 / 跨进程去重）。

    :param backend: 可选后端；缺省按 :func:`_default_backend`（Redis 优先）。
    """
    global _default_dedup, _default_backend_instance
    if _default_dedup is None:
        _default_backend_instance = backend if backend is not None else _default_backend()
        _default_dedup = EventDedup(backend=_default_backend_instance)
    return _default_dedup


def configure_dedup(backend: DedupBackend) -> None:
    """生产环境注入后端（如 Redis），使共享实例走 Redis。"""
    global _default_dedup, _default_backend_instance
    _default_backend_instance = backend
    _default_dedup = EventDedup(backend=backend)


def reset_dedup() -> None:
    """重置共享实例（测试隔离）；不重置传入的 backend 内部状态。"""
    global _default_dedup, _default_backend_instance
    _default_dedup = None
    _default_backend_instance = None


def _now_ms() -> float:
    return time.time() * 1000.0
