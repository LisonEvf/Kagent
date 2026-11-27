"""运行时（plan T0-5 / §5.4）。

- :mod:`kagent.runtime.clock`：可冻结时钟（``Clock.now()`` / ``today()`` / ``freeze()``）
  与到次日 8:30 的 TTL 计算（供 Redis 工作记忆 / 调度器）。
- :mod:`kagent.runtime.ids`：ID 生成（``next_event_id`` / ``next_hypothesis_id``）。
- :mod:`kagent.runtime.driver`：D3 运行驱动（跑一个交易日闭环 → 记忆落库 → 发布事件到总线）。
- :mod:`kagent.runtime.scheduler`：D3 调度器（APScheduler 时间驱动，按交易日时刻触发
  各阶段 job，带幂等 + ``--once`` 手动入口）。
"""

from __future__ import annotations

from kagent.runtime.clock import Clock
from kagent.runtime.driver import run_day
from kagent.runtime.ids import next_event_id, next_hypothesis_id, reset_counters
from kagent.runtime.scheduler import JobSpec, TradeScheduler

__all__ = [
    "Clock",
    "JobSpec",
    "next_event_id",
    "next_hypothesis_id",
    "reset_counters",
    "run_day",
    "TradeScheduler",
]
