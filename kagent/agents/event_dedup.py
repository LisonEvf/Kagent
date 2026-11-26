"""事件去重（plan §12.2 / §16.7 单写者）。

:class:`EventDedup` 对 :class:`SignalEvent` 做「同事件 30 分钟不重复」：
以 ``(agent_id, kind, code, sector, conclusion)`` 为去重键，
窗口内重复事件被抑制并计数，窗口外放行。

单写者语义：调用方在写入记忆层（``memory.append_event``）前必须先调用
``should_emit``；仅返回 True 时才写入，避免并发重复。
"""

from __future__ import annotations

from collections import defaultdict

from kagent.contracts.signal import SignalEvent

# 去重窗口（毫秒）
DEDUP_WINDOW_MS = 30 * 60 * 1000


class EventDedup:
    """同事件 30 分钟去重。"""

    def __init__(self, window_ms: int = DEDUP_WINDOW_MS) -> None:
        self.window_ms = window_ms
        self._last_seen: dict[str, float] = {}
        self._suppress_count: dict[str, int] = defaultdict(int)

    @staticmethod
    def dedup_key(event: SignalEvent) -> str:
        """去重键：语义相同的事件共享同一键。"""
        return "|".join([
            event.agent_id,
            event.kind,
            event.code or "",
            event.sector or "",
            event.conclusion,
        ])

    def should_emit(self, event: SignalEvent, now_ms: float | None = None) -> bool:
        """判定事件是否应被发出。

        :param event: 待发出的信号事件。
        :param now_ms: 当前时间戳（毫秒），可注入用于测试。
        :returns: True=放行，False=被抑制（窗口内重复）。
        """
        key = self.dedup_key(event)
        now = now_ms if now_ms is not None else _now_ms()
        last = self._last_seen.get(key)
        if last is not None and (now - last) < self.window_ms:
            self._suppress_count[key] += 1
            return False
        self._last_seen[key] = now
        return True

    def suppress_count(self, event: SignalEvent) -> int:
        """返回某事件被抑制的次数。"""
        return self._suppress_count[self.dedup_key(event)]

    def reset(self) -> None:
        """清空去重状态（用于测试隔离）。"""
        self._last_seen.clear()
        self._suppress_count.clear()


def _now_ms() -> float:
    import time
    return time.time() * 1000.0
