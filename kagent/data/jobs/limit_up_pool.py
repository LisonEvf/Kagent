"""涨停池每日任务（plan §3.3）。

每日收盘后运行：从 DataAdapter 取当日涨停股，写入涨停池（只追加），
并派生炸板率 MVP 字段（标 derived:true，不得当作原始数据）。
"""

from __future__ import annotations

from kagent.contracts.market import MarketSnapshot
from kagent.data.adapter import DataAdapter
from kagent.data.limit_up_pool import InMemoryLimitUpStore


def derive_fail_limit_ratio(snapshot: MarketSnapshot) -> float:
    """炸板率 MVP 派生（plan §3.3 降级）：炸板家数 / (涨停 + 炸板)。

    无直接炸板数据时用 ``snapshot.fail_limit``（若为 0 则返回 0.0）。
    结果标 ``derived=True`` 由调用方带回信封。
    """
    denom = snapshot.limit_up + snapshot.fail_limit
    if denom <= 0:
        return 0.0
    return round(snapshot.fail_limit / denom, 4)


def run(date: str, adapter: DataAdapter, store: InMemoryLimitUpStore) -> dict:
    """运行当日涨停池任务。

    返回 {date, count, fail_limit_ratio}。count 为当日涨停股条数。
    """
    stocks = adapter.get_limit_up_stocks(date)
    store.record_day(date, stocks)
    snapshot = adapter.build_snapshot()
    return {
        "date": date,
        "count": len(stocks),
        "fail_limit_ratio": derive_fail_limit_ratio(snapshot),
    }


def daily_pipeline(adapter: DataAdapter, store: InMemoryLimitUpStore,
                   dates: list[str]) -> list[dict]:
    """连续多日运行（用于回放/测试）。"""
    return [run(d, adapter, store) for d in dates]
