"""Canonical 历史行情目录：唯一的 DuckDB 只读查询入口。

数据本体是 ``data/warehouse/2026_12_parquet`` 下的 canonical Parquet：

- ``v_bars``：日线（只取 ``freq='1d'``），也是健康检查的 asOf 来源；
- ``v_minutes``：1 分钟点，量单位是「手」；
- ``v_instruments`` / ``v_trading_day`` / ``v_quotes``：参考数据与最新截面。

模块同时承担历史桥接职责：路径探测、进程内单例、K 仓代码 ↔
``CN.SH.600000`` 转换，以及给上层使用的历史分时/日线形状。只保留 Kagent
实际消费的查询能力；迁移源里的 Electron worker、因子面板、universe/search、
复权以外的查询接口全部移除。
"""

from __future__ import annotations

import logging
import math
import os
import re
import threading
from collections import OrderedDict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from kagent.data._paths import bundle_dir, data_root, repo_root
from kagent.data.warehouse_schema import WAREHOUSE_COLUMNS

log = logging.getLogger("kagent.data.catalog")

SYMBOL_RE = re.compile(r"^CN\.(SH|SZ|BJ)\.\d{6}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ADJUST_LABELS = {"none": "未复权", "qfq": "前复权", "hfq": "后复权"}
_DAILY_INTERVALS = {"1D", "1W", "1M"}


def _f(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _i(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


# ---------------------------------------------------------------- warehouse path

def warehouse_root() -> Path | None:
    """定位 canonical Parquet 根；显式 env 指向不存在目录时不偷偷回退。"""
    for env in ("KAGENT_TDXVIEW_WAREHOUSE", "TDXVIEW_WAREHOUSE_ROOT"):
        raw = os.environ.get(env)
        if raw:
            p = Path(raw).expanduser()
            return p if p.is_dir() else None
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


def ensure_warehouse_root() -> Path:
    """返回可写的 canonical 根；空库时只建目录骨架，由 runtime_ingest 后台落库。"""
    root = warehouse_root()
    if root is not None:
        return root
    p: Path | None = None
    for env in ("KAGENT_TDXVIEW_WAREHOUSE", "TDXVIEW_WAREHOUSE_ROOT"):
        raw = os.environ.get(env)
        if raw:
            p = Path(raw).expanduser()
            break
    if p is None:
        p = data_root() / "warehouse" / "2026_12_parquet"
    from kagent.data import canonical_ingest as ci

    ci.ensure_warehouse(p)
    log.info("[catalog] 已创建空 canonical 仓库：%s", p)
    return p


# ---------------------------------------------------------------- DuckDB service

class DataService:
    """进程内只读 canonical 查询服务（DuckDB in-memory views over Parquet）。"""

    def __init__(self, warehouse_root: str | Path):
        self.warehouse_root = Path(warehouse_root).resolve()
        self.warehouse_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.con = duckdb.connect(database=":memory:")
        self.con.execute("SET threads = 4")
        self.con.execute("SET memory_limit = '2GB'")
        self.con.execute("SET preserve_insertion_order = false")
        self._views_ready = False
        self._health_cache: dict[str, Any] | None = None
        self._bar_cache: OrderedDict[tuple[str, str, str], dict[str, Any]] = OrderedDict()
        self._name_cache: dict[str, str | None] = {}
        self._ensure_views()

    def _glob(self, *parts: str) -> str:
        path = self.warehouse_root.joinpath(*parts).as_posix().replace("'", "''")
        return path

    def _dataset_has_files(self, dataset: str) -> bool:
        directory = self.warehouse_root.joinpath(*dataset.split("."))
        if not directory.is_dir():
            return False
        return any(directory.rglob("*.parquet"))

    @staticmethod
    def _empty_view_sql(dataset: str) -> str:
        columns = WAREHOUSE_COLUMNS[dataset]
        select = ", ".join(
            f'CAST(NULL AS {data_type}) AS "{name}"' for name, data_type in columns
        )
        return f"SELECT {select} WHERE FALSE"

    def _ensure_views(self) -> None:
        if self._views_ready:
            return
        sources = {
            "v_minutes": "md.intraday_minute",
            "v_instruments": "ref.instrument",
            "v_trading_day": "ref.trading_day",
            "v_quotes": "md.quote_snapshot",
        }
        for view, dataset in sources.items():
            if self._dataset_has_files(dataset):
                pattern = self._glob(*dataset.split("."), "**", "*.parquet")
                body = (
                    f"SELECT * FROM read_parquet('{pattern}', "
                    "union_by_name = true, hive_partitioning = true)"
                )
            else:
                body = self._empty_view_sql(dataset)
            self.con.execute(f"CREATE OR REPLACE VIEW {view} AS {body}")

        if self._dataset_has_files("md.bar"):
            pattern = self._glob("md", "bar", "**", "*.parquet")
            self.con.execute(
                f"CREATE OR REPLACE VIEW v_bars_raw AS "
                f"SELECT * FROM read_parquet('{pattern}', union_by_name = true, hive_partitioning = true)"
            )
            self.con.execute(
                "CREATE OR REPLACE VIEW v_bars AS "
                "SELECT * FROM v_bars_raw WHERE freq = '1d'"
            )
        else:
            self.con.execute("DROP VIEW IF EXISTS v_bars_raw")
            self.con.execute(f"CREATE OR REPLACE VIEW v_bars AS {self._empty_view_sql('md.bar')}")
        self._views_ready = True

    def refresh(self) -> dict[str, Any]:
        """canonical 写入后重建视图并清空缓存。"""
        with self._lock:
            self._views_ready = False
            self._health_cache = None
            self._bar_cache.clear()
            self._name_cache.clear()
            self._ensure_views()
        return self.health()

    def _query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        with self._lock:
            cur = self.con.execute(sql, params or [])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        return [dict(zip(cols, row)) for row in rows]

    def _one(self, sql: str, params: list[Any] | None = None) -> dict[str, Any] | None:
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def health(self) -> dict[str, Any]:
        if self._health_cache is not None:
            return dict(self._health_cache)
        with self._lock:
            bars = self._one(
                "SELECT count(*) AS n, count(DISTINCT instrument_id) AS symbols, "
                "min(trade_date) AS first_date, max(trade_date) AS last_date FROM v_bars"
            ) or {}
            minutes = self._one(
                "SELECT count(*) AS n, count(DISTINCT trade_date) AS days, "
                "min(trade_date) AS first_date, max(trade_date) AS last_date FROM v_minutes"
            ) or {}
            universe = self._one(
                "SELECT count(*) AS n, min(trade_date) AS d FROM v_quotes "
                "WHERE last_price IS NOT NULL"
            ) or {}
            calendar = self._one(
                "SELECT count(*) FILTER (WHERE is_open) AS open_days FROM v_trading_day "
                "WHERE market_key = 'CN.SH'"
            ) or {}
            as_of = self._one("SELECT max(trade_date) AS d FROM v_bars") or {}
        result = {
            "ok": True,
            "service": "kagent-canonical-catalog",
            "transport": "duckdb-local",
            "warehouseRoot": str(self.warehouse_root),
            "dataset": "canonical-cn-a-share",
            "hasHistory": (_i(bars.get("n")) or 0) > 0,
            "asOf": _iso(as_of.get("d")),
            "firstDate": _iso(bars.get("first_date")),
            "lastDate": _iso(bars.get("last_date")),
            "dailyBars": _i(bars.get("n")) or 0,
            "dailySymbols": _i(bars.get("symbols")) or 0,
            "minuteRows": _i(minutes.get("n")) or 0,
            "minuteDays": _i(minutes.get("days")) or 0,
            "minuteFirstDate": _iso(minutes.get("first_date")),
            "minuteLastDate": _iso(minutes.get("last_date")),
            "universeCount": _i(universe.get("n")) or 0,
            "universeDate": _iso(universe.get("d")),
            "tradingDays": _i(calendar.get("open_days")) or 0,
            "tableCount": self._table_count(),
            "adjustType": "none",
            "currency": "CNY",
        }
        self._health_cache = result
        return dict(result)

    @staticmethod
    def _table_count() -> int:
        for root in (repo_root(), bundle_dir()):
            path = root / "schema" / "warehouse_tables.csv"
            try:
                if path.is_file():
                    with path.open("r", encoding="utf-8") as fh:
                        return max(0, sum(1 for _ in fh) - 1)
            except OSError:
                continue
        return len(WAREHOUSE_COLUMNS)

    def _name_for(self, symbol: str) -> str | None:
        if symbol in self._name_cache:
            return self._name_cache[symbol]
        rows = self._query(
            "SELECT name FROM v_instruments WHERE instrument_id = ? LIMIT 1", [symbol]
        )
        name = rows[0].get("name") if rows else None
        self._name_cache[symbol] = name
        return name

    @staticmethod
    def _adjust_multipliers(df: pd.DataFrame, adjust: str) -> pd.Series:
        """除权除息日 ``pre_close / 前收盘`` 的链式复权乘数。

        ``qfq``（前复权）保持最新一根不变；``hfq`` 归一为第一根不变。
        仓库只存不复权 OHLC 与交易所口径的 ``pre_close``。
        """
        n = len(df)
        mult = np.ones(n, dtype="float64")
        if adjust == "none" or n < 2 or "pre_close" not in df.columns:
            return pd.Series(mult, index=df.index)
        close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype="float64")
        pre = pd.to_numeric(df["pre_close"], errors="coerce").to_numpy(dtype="float64")
        prev = np.ones(n, dtype="float64")
        prev[1:] = close[:-1]
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = pre / prev
        usable = (
            np.isfinite(close) & np.isfinite(pre) & (prev > 0) & np.isfinite(ratio)
            & (ratio > 0.05) & (ratio < 20.0) & (np.abs(ratio - 1.0) > 1e-9)
        )
        ratio = np.where(usable, ratio, 1.0)
        for i in range(n - 2, -1, -1):
            mult[i] = mult[i + 1] * ratio[i + 1]
        if adjust == "hfq" and mult[0] > 0:
            mult = mult / mult[0]
        return pd.Series(mult, index=df.index)

    def ohlcv(self, symbol: str, interval: str = "1D", limit: int | None = None,
              adjust: str = "none") -> dict[str, Any]:
        """日/周/月 OHLCV。只支持原 Kagent 实际使用的 1D/1W/1M。"""
        if not isinstance(symbol, str) or not SYMBOL_RE.match(symbol):
            raise ValueError(f"非法标的代码: {symbol!r}")
        interval = str(interval or "1D")
        if interval not in _DAILY_INTERVALS:
            raise ValueError(f"不支持的周期: {interval}")
        adjust = str(adjust or "none")
        if adjust not in _ADJUST_LABELS:
            raise ValueError(f"不支持的复权方式: {adjust}")
        cache_key = (symbol, interval, adjust)
        with self._lock:
            cached = self._bar_cache.get(cache_key)
            if cached is not None:
                self._bar_cache.move_to_end(cache_key)
                if limit and int(limit) < len(cached["bars"]):
                    result = dict(cached)
                    result["bars"] = cached["bars"][-int(limit):]
                    result["meta"] = {**cached["meta"], "returnedBars": len(result["bars"])}
                    return result
                return cached
        result = self._build_daily(symbol, interval, limit, adjust)
        with self._lock:
            self._bar_cache[cache_key] = result
            while len(self._bar_cache) > 24:
                self._bar_cache.popitem(last=False)
        return result

    def _build_daily(self, symbol: str, interval: str, limit: int | None,
                     adjust: str) -> dict[str, Any]:
        rows = self._query(
            "SELECT trade_date, open, high, low, close, pre_close, volume, amount "
            "FROM v_bars WHERE instrument_id = ? ORDER BY trade_date",
            [symbol],
        )
        if not rows:
            raise LookupError(f"{symbol} 暂无日线数据")
        df = pd.DataFrame(rows)
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        for col in ("open", "high", "low", "close", "pre_close", "volume", "amount"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.sort_values("trade_date").reset_index(drop=True)
        name = self._name_for(symbol)

        if adjust != "none":
            mult = self._adjust_multipliers(df, adjust).to_numpy(dtype="float64")
            for col in ("open", "high", "low", "close"):
                df[col] = df[col].astype("float64") * mult
            df["volume"] = df["volume"].astype("float64") / mult

        if interval == "1D":
            out = df[["trade_date", "open", "high", "low", "close", "volume", "amount"]].copy()
            out["_label_date"] = out["trade_date"]
        else:
            period_key = "W-FRI" if interval == "1W" else "M"
            df["_period"] = df["trade_date"].dt.to_period(period_key)
            out = (
                df.groupby("_period", sort=True)
                .agg(
                    open=("open", "first"), high=("high", "max"), low=("low", "min"),
                    close=("close", "last"), volume=("volume", "sum"),
                    amount=("amount", "sum"), _label_date=("trade_date", "last"),
                )
                .dropna(subset=["close"])
                .reset_index(drop=True)
            )
        if limit:
            out = out.tail(int(limit)).reset_index(drop=True)

        bars: list[dict[str, Any]] = []
        for _, r in out.iterrows():
            bars.append({
                "time": pd.Timestamp(r["_label_date"]).strftime("%Y-%m-%d"),
                "open": _f(r["open"]), "high": _f(r["high"]),
                "low": _f(r["low"]), "close": _f(r["close"]),
                "volume": _f(r["volume"]), "amount": _f(r["amount"]),
            })
        meta = {
            "symbol": symbol, "name": name, "interval": interval,
            "barCount": len(bars), "returnedBars": len(bars),
            "source": "md.bar", "adjustType": adjust,
            "quality": "OK",
            "startDate": bars[0]["time"] if bars else None,
            "endDate": bars[-1]["time"] if bars else None,
            "volumeUnit": "股",
        }
        return {"symbol": symbol, "name": name, "interval": interval, "bars": bars, "meta": meta}

    def close(self) -> None:
        with self._lock:
            try:
                self.con.close()
            except Exception:  # noqa: BLE001 - 进程退出时连接可能已被释放
                log.debug("[catalog] DuckDB 连接已关闭或无法关闭", exc_info=True)
            self._bar_cache.clear()
            self._name_cache.clear()


# ---------------------------------------------------------------- process singleton

_lock = threading.RLock()
_service: DataService | None = None
_service_root: str | None = None


def get_data_service() -> DataService:
    global _service, _service_root
    with _lock:
        root = warehouse_root()
        if root is None:
            root = ensure_warehouse_root()
        key = str(root.resolve())
        if _service is not None and _service_root == key:
            return _service
        if _service is not None:
            try:
                _service.close()
            except Exception as exc:  # noqa: BLE001
                log.warning("[catalog] 关闭旧 DataService 失败：%s", exc)
            _service = None
            _service_root = None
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
            log.warning("[catalog] 关闭 DataService 失败：%s", exc)


def reset_for_tests() -> None:
    close_data_service()


def refresh() -> None:
    """canonical 写入后刷新已存在的 DataService 视图与缓存。"""
    with _lock:
        svc = _service
    if svc is not None:
        try:
            svc.refresh()
        except Exception as exc:  # noqa: BLE001
            log.warning("[catalog] 刷新视图失败：%s", exc)


def warm() -> bool:
    try:
        get_data_service()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("[catalog] 预热失败：%s", exc)
        return False


# ---------------------------------------------------------------- symbols / shapes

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
        from kagent.data.normalize import market_of_code

        market = market_of_code(raw)
        if market:
            return f"CN.{market}.{raw}"
    return None


def _minute_rows(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows or []:
        mt = r.get("minute_at")
        try:
            t = mt.strftime("%H:%M") if hasattr(mt, "strftime") else str(mt)[11:16]
            out.append({
                "t": t,
                "price": float(r["last_price"]) if r.get("last_price") is not None else None,
                "avg": float(r["avg_price"]) if r.get("avg_price") is not None else None,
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
    symbol = symbol_of(code)
    d = str(day)[:10]
    if symbol is None or not _DAY_RE.match(d):
        return None
    rows = get_data_service()._query(_MINUTE_SQL, [symbol, d])
    out = _minute_rows(rows)
    return out or None


def latest_minutes(code: str) -> list[dict] | None:
    symbol = symbol_of(code)
    if symbol is None:
        return None
    rows = get_data_service()._query(
        "SELECT minute_at, last_price, avg_price, volume FROM v_minutes "
        "WHERE instrument_id = ? AND trade_date = ("
        " SELECT max(trade_date) FROM v_minutes WHERE instrument_id = ?"
        ") ORDER BY minute_at",
        [symbol, symbol],
    )
    out = _minute_rows(rows)
    return out or None


def minute_panel_rows(day: str, *, quality: str | None = "OK",
                      symbols: list[str] | None = None) -> list[dict]:
    d = str(day)[:10]
    if not _DAY_RE.match(d):
        return []
    where = "trade_date = ?"
    params: list[Any] = [d]
    if quality is not None:
        where += " AND quality = ?"
        params.append(str(quality).upper())
    if symbols:
        where += " AND list_contains(?, instrument_id)"
        params.append([str(s) for s in symbols])
    rows = get_data_service()._query(
        "SELECT instrument_id, trade_date, minute_at, last_price, avg_price, "
        "volume, volume_unit, volume_multiplier, time_inferred, quality "
        f"FROM v_minutes WHERE {where} ORDER BY instrument_id, minute_at",
        params,
    )
    return list(rows or [])


def minute_ok_days() -> list[str]:
    rows = get_data_service()._query(
        "SELECT DISTINCT trade_date FROM v_minutes WHERE quality = 'OK' ORDER BY trade_date"
    )
    return sorted(str(r["trade_date"])[:10] for r in (rows or []))


def daily_bars(code: str, limit: int = 250, adjust: str = "qfq") -> list[dict] | None:
    """DataService.ohlcv(1D) → Kagent ``_build_stock`` 的日 K 兼容形状。"""
    symbol = symbol_of(code)
    if symbol is None:
        return None
    r = get_data_service().ohlcv(symbol, interval="1D", limit=int(limit), adjust=adjust)
    out: list[dict] = []
    for b in r.get("bars") or []:
        try:
            out.append({
                "datetime": b.get("time"),
                "open": float(b.get("open")), "high": float(b.get("high")),
                "low": float(b.get("low")), "close": float(b.get("close")),
                "vol": float(b.get("volume") or 0), "amount": float(b.get("amount") or 0),
                "turnover": None,
            })
        except (TypeError, ValueError):
            continue
    return out or None


__all__ = [
    "DataService", "available", "close_data_service", "daily_bars",
    "ensure_warehouse_root", "get_data_service", "latest_minutes",
    "load_day_minutes", "minute_ok_days", "minute_panel_rows", "refresh",
    "reset_for_tests", "symbol_of", "warehouse_root", "warm",
]
