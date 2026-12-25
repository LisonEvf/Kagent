"""数据源包对上层暴露的稳定门面。

上层只从这里取「分钟读取 / 日线适配 / 实时会话池」等能力，不直接和底层
Parquet/DuckDB/opentdx 细节耦合；替换实现时上层 import 不需要跟着改。
"""

from __future__ import annotations

from kagent.data.gateway import close_pools, get_pool, make_session_pool, release_pool
from kagent.data.intraday_store import (
    available_days,
    day_amount_curve,
    day_symbol_count,
    legacy_mode,
    load_day_frame,
    load_day_rows,
    load_symbol_day_frame,
    missing_symbols,
)
from kagent.data.normalize import market_of, market_of_code
from kagent.data.catalog import (
    close_data_service,
    load_day_minutes,
    minute_ok_days,
    minute_panel_rows,
    warm,
)


def start_auto_ingest():
    """启动空库首启 / 收盘后自动落库（后台线程）。"""
    from kagent.data import runtime_ingest

    return runtime_ingest.start()


def stop_auto_ingest() -> None:
    """停止自动落库线程（应用关闭）。"""
    from kagent.data import runtime_ingest

    runtime_ingest.stop()


def auto_ingest_status() -> dict:
    """当前自动落库状态（供 /api/v2/ingest/status）。"""
    from kagent.data import runtime_ingest

    return runtime_ingest.status()


def trigger_auto_ingest() -> dict:
    """立即触发一次自动落库（后台线程，不阻塞）。"""
    from kagent.data import runtime_ingest

    return runtime_ingest.trigger()


def start_opentdxd():
    """启动本机 opentdxd（不可用时返回 None，上层自动退回 Python 直连）。"""
    from kagent.data import opentdxd

    return opentdxd.ensure_started()


def stop_opentdxd() -> None:
    from kagent.data import opentdxd

    opentdxd.stop()


def opentdxd_status() -> dict:
    from kagent.data import opentdxd

    return opentdxd.status()


__all__ = [
    "auto_ingest_status",
    "available_days", "close_data_service", "close_pools", "day_amount_curve", "day_symbol_count",
    "get_pool", "legacy_mode", "load_day_frame", "load_day_minutes", "load_day_rows",
    "load_symbol_day_frame", "make_session_pool", "market_of", "market_of_code", "missing_symbols",
    "minute_ok_days", "minute_panel_rows",
    "release_pool", "start_auto_ingest", "stop_auto_ingest", "trigger_auto_ingest", "warm",
    "start_opentdxd", "stop_opentdxd", "opentdxd_status",
]
