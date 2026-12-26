"""数据源健康检查（plan §8.1.2 健康检查 / 降级）。

DataAdapter 默认走 live opentdx；live 探活失败时自动降级到离线 fixture。
本模块提供 ``health_check()``：返回当前数据源状态，供 API / 定时任务查询。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class DataSourceHealth:
    """数据源健康状态。"""

    source: str = "unknown"          # "live" | "fixture" | "degraded"
    live_healthy: bool = True
    fixture_available: bool = False
    latency_ms: int = 0
    error: str | None = None
    checked_at: float = field(default_factory=time.time)

    @property
    def quality(self) -> str:
        """映射到适配器信封 quality：live_healthy → ok，否则 degraded。"""
        return "ok" if self.live_healthy else "degraded"


def _probe_live() -> None:
    """通过统一 gateway 的临时会话探活（不再自己 new TdxClient）。"""
    from kagent.data.enums import MARKET
    from kagent.data.gateway import make_session_pool

    pool = make_session_pool(size=1)
    try:
        pool.stock_symbol_info(MARKET.SH, "000001")
    finally:
        pool.close()


def health_check(fixture_dir: str | None = None) -> DataSourceHealth:
    """探活 live opentdx：成功则 live_healthy=True；否则降级 fixture。

    探活只做一次轻量的 stock_symbol_info() 调用（避免触发窗口限流）。
    """

    health = DataSourceHealth()
    if fixture_dir:
        import os
        health.fixture_available = os.path.isdir(fixture_dir)

    start = time.time()
    try:
        _probe_live()
        health.latency_ms = int((time.time() - start) * 1000)
        health.live_healthy = True
        health.source = "live"
    except Exception as e:  # noqa: BLE001 - 探活：任何失败都降级
        health.live_healthy = False
        health.error = str(e)
        health.source = "fixture" if health.fixture_available else "degraded"
    return health
