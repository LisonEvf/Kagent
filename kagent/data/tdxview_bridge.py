"""tdxview 本地数据源 / DuckDB 数据库迁入 Kagent 的适配层（2026-12-24）。

数据源和数据库（均从 ``C:\\Users\\Lison\\Desktop\\EvfWorkSpace\\tdxview`` 迁入）：

- ``kagent/data/tdxview/data_service.py``：tdxview 的 ``DataService``（只读 canonical
  Parquet 仓库 + 进程内 DuckDB；``md.bar`` 日线、``md.intraday_minute`` 分钟线、
  ``md.quote_snapshot``/``md.quote_metric`` 快照、``ref.instrument`` 等视图；历史
  区间聚合、qfq/hfq 复权、universe/search/quote 都在里面）；
- ``kagent/data/tdxview/qlib_alpha158.py``：DataService.health() 需要的因子元信息常量；
- ``data/warehouse/2026_12_parquet``（1,578 文件 / 4.49GB）：canonical 仓库；
- ``schema/warehouse_tables.csv|warehouse_fields.csv|warehouse_views.sql``：DataService
  健康检查/表目录用的 schema。

本模块只做「单例 + 路径解析 + 少量 Kagent 口径适配」，不复制 tdxview 的 Electron/stdio
worker。读历史直接用 ``md.bar`` / ``md.intraday_minute``，实时行情仍走 opentdx（未改）。

路径可通过 ``KAGENT_TDXVIEW_WAREHOUSE`` / ``TDXVIEW_WAREHOUSE_ROOT`` 覆盖；默认
``<repo>/data/warehouse/2026_12_parquet``。
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from kagent.paths import bundle_dir, data_root, repo_root

log = logging.getLogger(__name__)

_lock = threading.RLock()
_service: Any = None
_service_root: str | None = None
SYMBOL_RE = re.compile(r"^CN\.(SH|SZ|BJ)\.\d{6}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def warehouse_root() -> Path | None:
    """找到迁入的 canonical 仓库根（含 md/ ref/）。"""
    import os

    for env in ("KAGENT_TDXVIEW_WAREHOUSE", "TDXVIEW_WAREHOUSE_ROOT"):
        raw = os.environ.get(env)
        if raw:
            p = Path(raw).expanduser()
            if p.is_dir():
                return p
    for p in (
        data_root() / "warehouse" / "2026_12_parquet",
        repo_root() / "data" / "warehouse" / "2026_12_parquet",
        bundle_dir() / "data" / "warehouse" / "2026_12_parquet",
    ):
        if (p / "md").is_dir():
            return p
    return None


def available() -> bool:
    try:
        return warehouse_root() is not None
    except Exception:  # noqa: BLE001 - 路径探测失败视为不可用
        return False


def get_data_service():
    """懒加载 tdxview DataService（进程内单例，线程安全 RLock 在 DataService 内）。"""
    global _service, _service_root
    with _lock:
        root = warehouse_root()
        if root is None:
            raise FileNotFoundError(
                "未找到 tdxview canonical 仓库（data/warehouse/2026_12_parquet）；"
                "可用 KAGENT_TDXVIEW_WAREHOUSE 指定"
            )
        key = str(root.resolve())
        if _service is not None and _service_root == key:
            return _service
        if _service is not None:
            try:
                _service.close()
            except Exception as exc:  # noqa: BLE001
                log.warning("[tdxview] 关闭旧 DataService 失败：%s", exc)
            _service = None
            _service_root = None
        from kagent.data.tdxview.data_service import DataService

        svc = DataService(root)
        _service = svc
        _service_root = key
        return svc


def close_data_service() -> None:
    global _service, _service_root
    with _lock:
        svc, _service, _service_root = _service, None, None
    if svc is not None:
        try:
            svc.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("[tdxview] 关闭 DataService 失败：%s", exc)


def reset_for_tests() -> None:
    close_data_service()


def refresh() -> None:
    """canonical 写入后刷新已存在的 DataService 内存缓存（不重建连接）。"""
    with _lock:
        svc = _service
    if svc is None:
        return
    try:
        svc._health_cache = None
    except Exception as exc:  # noqa: BLE001
        log.debug("[tdxview] clear health cache failed: %s", exc)
    for name in ("_bar_cache", "_adjust_mult_cache", "_quote_cache"):
        try:
            getattr(svc, name).clear()
        except Exception as exc:  # noqa: BLE001
            log.debug("[tdxview] clear cache %s failed: %s", name, exc)
    for name in ("_momentum_cache",):
        try:
            setattr(svc, name, None)
        except Exception as exc:  # noqa: BLE001
            log.debug("[tdxview] reset %s failed: %s", name, exc)


def warm() -> bool:
    """后台预热：初始化 DuckDB 视图，首个历史分时请求不用等 ~1s。失败不影响主服务。"""
    try:
        get_data_service()
        return True
    except Exception as exc:  # noqa: BLE001 - 迁入数据源可选；缺失时回退本地文件
        log.warning("[tdxview] 预热失败（历史分时回退本地 parquet）：%s", exc)
        return False


# ---------------------------------------------------------------- symbols

def symbol_of(code: str) -> str | None:
    """``600000`` / ``SH600000`` / ``600000.SH`` / ``CN.SH.600000`` → ``CN.SH.600000``。"""
    raw = str(code or "").strip().upper()
    if SYMBOL_RE.match(raw):
        return raw
    m = re.match(r"^(SH|SZ|BJ)(\d{6})$", raw)
    if m:
        return f"CN.{m.group(1)}.{m.group(2)}"
    m = re.match(r"^(\d{6})\.(SH|SZ|BJ)$", raw)
    if m:
        return f"CN.{m.group(2)}.{m.group(1)}"
    if re.match(r"^\d{6}$", raw):
        if raw.startswith(("4", "8", "92")):
            return f"CN.BJ.{raw}"
        if raw.startswith(("6", "90")):
            return f"CN.SH.{raw}"
        return f"CN.SZ.{raw}"
    return None


# ---------------------------------------------------------------- Kagent shapes

def _minute_rows(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows or []:
        mt = r.get("minute_at")
        try:
            if hasattr(mt, "strftime"):
                t = mt.strftime("%H:%M")
            else:
                t = str(mt)[11:16]
            out.append({
                "t": t,
                "price": float(r["last_price"]) if r.get("last_price") is not None else None,
                "avg": float(r["avg_price"]) if r.get("avg_price") is not None else None,
                # 仓库 minute volume 是「手」（volume_multiplier 仅用于换算股）；Kagent 同口径。
                "vol": float(r.get("volume") or 0.0),
            })
        except (TypeError, ValueError, KeyError):
            continue
    out.sort(key=lambda x: x["t"])
    return out


_MINUTE_SQL = (
    "SELECT minute_at, last_price, avg_price, volume FROM v_minutes "
    "WHERE instrument_id = ? AND trade_date = ? ORDER BY minute_at"
)


def load_day_minutes(code: str, day: str) -> list[dict] | None:
    """某只票某个交易日的 1 分钟点（``t/price/avg/vol``，与 Kagent 原本地 parquet 同构）。

    当日没有该票数据/日期非法 → None；查询异常向上抛（调用方回退本地 parquet）。
    """
    symbol = symbol_of(code)
    d = str(day)[:10]
    if symbol is None or not _DAY_RE.match(d):
        return None
    svc = get_data_service()
    rows = svc._query(_MINUTE_SQL, [symbol, d])
    out = _minute_rows(rows)
    return out or None


def latest_minutes(code: str) -> list[dict] | None:
    """该票在仓库里最后一个有分钟数据的交易日（``t/price/avg/vol``）。"""
    symbol = symbol_of(code)
    if symbol is None:
        return None
    svc = get_data_service()
    rows = svc._query(
        "SELECT minute_at, last_price, avg_price, volume FROM v_minutes "
        "WHERE instrument_id = ? AND trade_date = ("
        " SELECT max(trade_date) FROM v_minutes WHERE instrument_id = ?"
        ") ORDER BY minute_at",
        [symbol, symbol],
    )
    out = _minute_rows(rows)
    return out or None


def daily_bars(code: str, limit: int = 250, adjust: str = "qfq") -> list[dict] | None:
    """tdxview ``ohlcv(1D)`` → Kagent ``_build_stock`` 用的 opentdx 兼容日 K dict。"""
    symbol = symbol_of(code)
    if symbol is None:
        return None
    svc = get_data_service()
    r = svc.ohlcv(symbol, interval="1D", limit=int(limit), adjust=adjust)
    out: list[dict] = []
    for b in r.get("bars") or []:
        try:
            out.append({
                "datetime": b.get("time"),
                "open": float(b.get("open")),
                "high": float(b.get("high")),
                "low": float(b.get("low")),
                "close": float(b.get("close")),
                "vol": float(b.get("volume") or 0),
                "amount": float(b.get("amount") or 0),
                "turnover": None,
            })
        except (TypeError, ValueError):
            continue
    return out or None


__all__ = [
    "available", "close_data_service", "daily_bars", "get_data_service",
    "latest_minutes", "load_day_minutes", "refresh", "reset_for_tests", "symbol_of",
    "warehouse_root", "warm",
]
