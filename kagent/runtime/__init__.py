"""运行时（plan T0-5 / §5.4）。

- :mod:`kagent.runtime.clock`：可冻结时钟（``Clock.now()`` / ``today()`` / ``freeze()``）
  与到次日 8:30 的 TTL 计算（供 Redis 工作记忆 / 调度器）。
- :mod:`kagent.runtime.ids`：ID 生成（``next_event_id`` / ``next_hypothesis_id``）。
- :mod:`kagent.runtime.driver`：D3 运行驱动（跑一个交易日闭环 → 记忆落库 → 发布事件到总线）。
- :mod:`kagent.runtime.scheduler`：D3 调度器（APScheduler 时间驱动，按交易日时刻触发
  各阶段 job，带幂等 + ``--once`` 手动入口）。
- :mod:`kagent.runtime.faults`：降级/异常计数器（D11-01），让被吞掉的异常可观测。

## D11-06：为什么不在这里 import driver / scheduler

旧实现的 ``__init__`` 直接 ``from kagent.runtime.driver import run_day``，而 driver 又
顶层导入 ``kagent.agents.orchestrator``。于是：

    kagent.agents.__init__ → auction → kagent.runtime.ids
        → kagent.runtime.__init__ → driver → orchestrator → （orchestrator 首次装配
        依赖时去取 AuctionAgent，而 auction 模块此时只初始化到第 22 行）

形成**导入顺序脆性环**：只要有人先导入 ``kagent.agents``（而不是 ``kagent`` 或
``orchestrator``），就会炸。旧代码靠「函数内惰性 import」把这个环藏了起来。

现在 ``runtime`` 包只导出**叶子模块**（clock / ids / faults，均无反向依赖），
driver 与 scheduler 用 ``__getattr__`` 做**惰性导出**（PEP 562）：
``from kagent.runtime import run_day`` 依然可用，但只有真用到 driver 时才加载它，
循环彻底断开。
"""

from __future__ import annotations

from kagent.runtime.clock import Clock
from kagent.runtime.ids import next_event_id, next_hypothesis_id, reset_counters

__all__ = [
    "Clock",
    "JobSpec",
    "TradeScheduler",
    "next_event_id",
    "next_hypothesis_id",
    "reset_counters",
    "run_day",
    "run_day_checkpointed",
]


def __getattr__(name: str):  # PEP 562：惰性导出重依赖模块
    """``run_day`` / ``JobSpec`` 等按需加载，避免 import 期拖入 orchestrator。"""
    if name in ("run_day", "run_day_checkpointed"):
        from kagent.runtime import driver

        return getattr(driver, name)
    if name in ("JobSpec", "TradeScheduler"):
        from kagent.runtime import scheduler

        return getattr(scheduler, name)
    raise AttributeError(f"module 'kagent.runtime' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)