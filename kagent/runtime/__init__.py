"""运行时基础设施（plan T0-5）。

- :mod:`kagent.runtime.clock`：可冻结时钟（``Clock.now()`` / ``today()`` / ``freeze()``）
  与到次日 8:30 的 TTL 计算（供 Redis 工作记忆 / 调度器）。
- :mod:`kagent.runtime.ids`：ID 生成（``next_event_id`` / ``next_hypothesis_id``）。
  ``next_event_id`` 按 date 自增（Redis INCR 的 InMemory 近似），保证同秒唯一。
"""

from __future__ import annotations

from kagent.runtime.clock import Clock
from kagent.runtime.ids import next_event_id, next_hypothesis_id, reset_counters

__all__ = [
    "Clock",
    "next_event_id",
    "next_hypothesis_id",
    "reset_counters",
]
