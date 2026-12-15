"""实盘分时采集（区间扫描的数据来源）。

## 为什么需要这一层

回放工具 ``tools/simulate_shadow.py`` 是**外部读盘**的：它从
``db/data/intraday/{hday}.parquet`` 读出整日分时，再传进 ``scan_boundary(intraday=...)``。
而实盘调度器（``api/app.py`` 注册的 ``iv_scan`` job）**没有任何地方传 intraday**，
于是 ``kagent.scanner_core`` 里的 ``_today_bars()`` 拿到空字典 → 返回 0 行 →
``features_for_interval()`` 返回 ``[]`` → 落库 0 行，但 ``status`` 仍然是 ``ok``。

2026-12-10 / 12-11 线上落库为空，就是这个缺口（见 ``scan.py`` 的 ``no_data`` 判定）。

## 取数策略

分时接口**只能逐只取**（DEC-03：单连接 15–30 QPS，没有批量接口），
所以这里按「受控并发 + 多连接」拉取，并且：

1. **只取到边界时刻为止**（``<= end``，铁律 B2，禁止未来函数）；
2. **失败不静默**：任何一只失败都计入 ``failed``，由调用方决定是否降级；
3. **可关闭**：``IV_LIVE_INTRADAY=0`` 时返回空，调用方据此报 ``no_data``。

盘后补历史走 ``backfill.py``，不走这里——两处的限速策略不同。
"""

from __future__ import annotations

import concurrent.futures as cf
import logging
import os
import threading
import time

log = logging.getLogger(__name__)

# 并发连接数：opentdx 单连接约 15–30 QPS，多连接可线性叠加但不能无限开
DEFAULT_WORKERS = int(os.environ.get("IV_LIVE_WORKERS", "8"))
# 单边界最多取多少只（0 = 全市场）。全 A 约 5570 只，8 连接实测约 60–90 秒。
DEFAULT_LIMIT = int(os.environ.get("IV_LIVE_LIMIT", "0"))
# 单次扫描的总时间预算（秒）；超时就把已取到的部分交出去，并标记 partial
DEFAULT_BUDGET_S = float(os.environ.get("IV_LIVE_BUDGET_S", "120"))

_lock = threading.Lock()
_clients: list = []


def enabled() -> bool:
    return os.environ.get("IV_LIVE_INTRADAY", "1") == "1"


def _clients_pool() -> list:
    """进程内 N 条独立连接（DEC-03：不跨进程共享，单进程内可复用）。"""
    global _clients
    with _lock:
        if _clients:
            return _clients
        try:
            import opentdx
        except ImportError:
            return []
        n = max(1, DEFAULT_WORKERS)
        for _ in range(n):
            try:
                c = opentdx.TdxClient()
                if hasattr(c, "connect"):
                    try:
                        c.connect()
                    except Exception as exc:  # noqa: BLE001 - 惰性连接也算可用
                        from kagent.runtime import faults as _faults
                        _faults.record('silent.ivchannel.intraday:67', exc, kind="degraded")
                _clients.append(c)
            except Exception as exc:  # noqa: BLE001
                log.warning("[iv] 分时连接创建失败：%s", exc)
        return _clients


def _fetch_one(client, sym: str, end_hm: str) -> list[dict]:
    """取一只票当日分时，**截断到 end_hm（含）**。

    返回行结构与数仓同构：``symbol_key / time / price / vol / avg``。
    ``avg`` 是**当日累计均价**——差分重建分钟 VWAP 在 ``bars.py`` 里做。
    """
    import opentdx

    from kagent.ivchannel.datasource import _bare, _market_of, _to_time, _warehouse_key

    market = getattr(opentdx.MARKET, _market_of(sym))
    rows = client.stock_tick_chart(market, _bare(sym)) or []
    out: list[dict] = []
    lim = int(end_hm[:2]) * 60 + int(end_hm[3:5])
    for r in rows:
        t = r.get("time")
        if t is None:
            continue
        tt = _to_time(t)
        if tt.hour * 60 + tt.minute > lim:
            break                      # 铁律 B2：边界之后的分钟一律不取
        out.append(
            {
                "symbol_key": _warehouse_key(sym),
                "time": tt,
                "price": _f(r.get("price")),
                "vol": _f(r.get("vol")),
                "avg": _f(r.get("avg")),
            }
        )
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_universe(
    symbols: list[str],
    *,
    end_hm: str,
    budget_s: float | None = None,
    workers: int | None = None,
) -> tuple[dict[str, list[dict]], dict]:
    """并发取一批标的的当日分时，**截止到 end_hm**。

    返回 ``(intraday_map, stats)``：

    - ``intraday_map``：``{symbol_key: rows}``，可直接传给 ``scan_boundary``；
    - ``stats``：``requested / ok / failed / elapsed_s / partial / truncated``。

    ``partial=True`` 表示撞到时间预算提前收工——调用方**必须**把它标进
    quality，否则画面看起来和「全市场都算过了」一样。
    """
    t0 = time.perf_counter()
    budget = DEFAULT_BUDGET_S if budget_s is None else budget_s
    stats = {
        "requested": 0, "ok": 0, "failed": 0, "partial": False,
        "truncated": False, "elapsed_s": 0.0, "end": end_hm,
    }
    if not symbols or not enabled():
        return {}, stats

    pool = _clients_pool()
    if not pool:
        stats["error"] = "opentdx 不可用"
        return {}, stats

    want = symbols
    if DEFAULT_LIMIT > 0:
        want = symbols[:DEFAULT_LIMIT]
        stats["truncated"] = len(symbols) > len(want)
    stats["requested"] = len(want)

    out: dict[str, list[dict]] = {}
    nw = max(1, workers or len(pool))

    def _job(item):
        idx, sym = item
        return sym, _fetch_one(pool[idx % len(pool)], sym, end_hm)

    try:
        with cf.ThreadPoolExecutor(max_workers=nw) as ex:
            futs = {ex.submit(_job, (i, s)): s for i, s in enumerate(want)}
            deadline = t0 + budget
            for fut in cf.as_completed(futs):
                if time.perf_counter() > deadline:
                    stats["partial"] = True
                    for f in futs:
                        f.cancel()
                    break
                try:
                    sym, rows = fut.result()
                except Exception:  # noqa: BLE001 - 单只失败不拖垮整批
                    stats["failed"] += 1
                    continue
                if rows:
                    out[sym] = rows
                    stats["ok"] += 1
                else:
                    stats["failed"] += 1
    except Exception as exc:  # noqa: BLE001
        stats["error"] = str(exc)

    stats["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return out, stats


def close() -> None:
    global _clients
    with _lock:
        pool, _clients = _clients, []
    for c in pool:
        try:
            if hasattr(c, "close"):
                c.close()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.ivchannel.intraday:196', exc, kind="degraded")


__all__ = ["enabled", "fetch_universe", "close"]
