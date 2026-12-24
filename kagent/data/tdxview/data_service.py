"""Read-only local market data service for TDXView.

All data is read directly from the canonical Parquet warehouse with DuckDB.
There is no TCP listener, no TDX protocol server and no upstream request in
this module.  The Electron main process talks to this module over stdio via
``tdxview_worker.py``.
"""
from __future__ import annotations

import math
import re
import threading
from collections import OrderedDict
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

# A very small set of display-name corrections.  TDX's four-character stock
# name field sometimes retains an ex-dividend prefix and truncates the final
# character (for example "XD贵州茅").  The raw warehouse value is never
# rewritten; we only expose an additional ``displayName`` for the UI.
DISPLAY_ALIASES: dict[str, str] = {
    "600519": "贵州茅台",
    "300750": "宁德时代",
    "601318": "中国平安",
    "600036": "招商银行",
    "000858": "五粮液",
    "601899": "紫金矿业",
    "600900": "长江电力",
    "601012": "隆基绿能",
    "002594": "比亚迪",
    "600030": "中信证券",
    "000333": "美的集团",
    "601166": "兴业银行",
    "600276": "恒瑞医药",
    "300059": "东方财富",
    "002415": "海康威视",
    "601888": "中国中免",
    "603288": "海天味业",
    "601398": "工商银行",
    "601288": "农业银行",
    "601988": "中国银行",
}

_SYMBOL_RE = re.compile(r"^CN\.(SH|SZ|BJ)\.\d{6}$")
_INTERVAL_LABELS = {
    "intraday": "分时",
    "1m": "1分",
    "5m": "5分",
    "15m": "15分",
    "30m": "30分",
    "1h": "1时",
    "1D": "日线",
    "1W": "周线",
    "1M": "月线",
}
_ADJUST_LABELS = {"none": "未复权", "qfq": "前复权", "hfq": "后复权"}
# Bump this whenever the factor-research price/universe contract changes.
# FactorService cache keys and ResearchService round keys include it so old
# results can never be replayed under a new research convention by accident.
RESEARCH_DATA_VERSION = "rd_hfq_pit_amount_v1"
# (aggregate minutes, number of most-recent trading days to load)
_MINUTE_CONFIG: dict[str, tuple[int, int]] = {
    "intraday": (1, 1),
    "1m": (1, 8),
    "5m": (5, 30),
    "15m": (15, 70),
    "30m": (30, 150),
    "1h": (60, 240),
}
_DAILY_INTERVALS = {"1D", "1W", "1M"}
_SORT_SQL = {
    "amount": "amount DESC NULLS LAST, symbol ASC",
    "volume": "volume DESC NULLS LAST, symbol ASC",
    "change_desc": "change_pct DESC NULLS LAST, amount DESC NULLS LAST",
    "change_asc": "change_pct ASC NULLS LAST, amount DESC NULLS LAST",
    "turnover_desc": "coalesce(turnover_pct, reported_turnover_pct) DESC NULLS LAST, amount DESC NULLS LAST",
    "amplitude_desc": "amplitude_pct DESC NULLS LAST, amount DESC NULLS LAST",
    "price_desc": "price DESC NULLS LAST",
    "price_asc": "price ASC NULLS LAST",
    "symbol": "symbol ASC",
}


def _f(v: Any) -> float | None:
    """Convert Decimal / numpy number to a JSON-safe float."""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _i(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _iso(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _iso_minute(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.strftime("%Y-%m-%d %H:%M")
    return str(v)


def _pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or old is None or old == 0:
        return None
    value = (new / old - 1.0) * 100.0
    return value if math.isfinite(value) else None


def _display_name(symbol: str, raw_name: str | None) -> str | None:
    code = symbol.rsplit(".", 1)[-1]
    return DISPLAY_ALIASES.get(code) or raw_name


def calendar_forward_label(frame: pd.DataFrame, calendar: Any, horizon: int) -> pd.Series:
    """Forward return on the *market* trading calendar, not a stock's own rows.

    Entry is the next market trading day's close and exit is horizon market
    days after that; a missing bar at either point (suspension/delisting gap)
    produces NaN instead of silently stretching the label over more weeks.
    """
    if horizon < 0:
        raise ValueError("horizon 不能为负数")
    dates = pd.DatetimeIndex(pd.to_datetime(calendar)).sort_values().unique()
    if len(dates) == 0:
        return pd.Series(np.nan, index=frame.index, dtype="float64")
    positions = pd.Index(dates).get_indexer(frame["trade_date"])
    if (positions < 0).any():
        raise ValueError("日线日期不在交易日历中")
    n_dates = len(dates)
    wide = (
        frame.pivot(index="trade_date", columns="instrument_id", values="close")
        .reindex(dates)
        .astype("float64")
    )
    values = wide.to_numpy(dtype="float64")
    columns = wide.columns.get_indexer(frame["instrument_id"])

    def close_at(forward: int) -> np.ndarray:
        target_pos = positions + forward
        out = np.full(len(frame), np.nan, dtype="float64")
        ok = (target_pos < n_dates) & (columns >= 0)
        if not ok.any():
            return out
        out[ok] = values[target_pos[ok], columns[ok]]
        return out

    entry = close_at(1)
    exit_ = close_at(horizon + 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        label = exit_ / entry - 1.0
    return pd.Series(label, index=frame.index, dtype="float64").replace([np.inf, -np.inf], np.nan)


def _wall_clock_epoch(ts: datetime) -> int:
    """Treat an Asia/Shanghai wall-clock minute as UTC epoch seconds.

    Lightweight Charts renders numeric timestamps in UTC when using our own
    formatter.  Encoding wall-clock fields as UTC keeps axis labels identical
    regardless of the desktop timezone and avoids DST ambiguity (China has no
    DST anyway).
    """
    if isinstance(ts, pd.Timestamp):
        ts = ts.to_pydatetime()
    return int(datetime(ts.year, ts.month, ts.day, ts.hour, ts.minute, tzinfo=timezone.utc).timestamp())


class DataService:
    def __init__(self, warehouse_root: str | Path):
        self.warehouse_root = Path(warehouse_root).resolve()
        if not self.warehouse_root.exists():
            raise FileNotFoundError(f"找不到行情仓库: {self.warehouse_root}")
        self._lock = threading.RLock()
        self.con = duckdb.connect(database=":memory:")
        self.con.execute("SET threads = 4")
        self.con.execute("SET memory_limit = '2GB'")
        self.con.execute("SET preserve_insertion_order = false")
        self._views_ready = False
        self._health_cache: dict[str, Any] | None = None
        self._bar_cache: OrderedDict[tuple[str, str, str], dict[str, Any]] = OrderedDict()
        self._adjust_mult_cache: dict[tuple[str, str], pd.Series] = {}
        self._quote_cache: dict[str, dict[str, Any]] = {}
        self._quote_cache_lock = threading.RLock()
        self._momentum_cache: dict[str, dict[str, Any]] | None = None
        self._ensure_views()

    # ------------------------------------------------------------------
    # Warehouse views
    # ------------------------------------------------------------------
    def _glob(self, *parts: str) -> str:
        path = self.warehouse_root.joinpath(*parts).as_posix().replace("'", "''")
        return path

    def _ensure_views(self) -> None:
        if self._views_ready:
            return
        globs = {
            "bars": self._glob("md", "bar", "**", "*.parquet"),
            "minutes": self._glob("md", "intraday_minute", "**", "*.parquet"),
            "quotes": self._glob("md", "quote_snapshot", "**", "*.parquet"),
            "metrics": self._glob("md", "quote_metric", "**", "*.parquet"),
            "instruments": self._glob("ref", "instrument", "**", "*.parquet"),
            "trading_day": self._glob("ref", "trading_day", "**", "*.parquet"),
        }
        for name, pattern in globs.items():
            self.con.execute(
                f"CREATE OR REPLACE VIEW v_{name} AS "
                f"SELECT * FROM read_parquet('{pattern}', union_by_name = true, hive_partitioning = true)"
            )
        # `md.bar` is the canonical daily+5m base table (only 1d exists in the
        # current snapshot).  All daily/factor/quote queries must stay on 1d
        # if a later on-demand 5m base backfill adds freq='5m' rows.
        # Derived periods (1w/1mo/1q/1y, 10m/15m/30m/60m, 1m/3m/5s) live in
        # schema/warehouse_views.sql's md.bar_all, not in this v_bars view.
        self.con.execute(
            f"CREATE OR REPLACE VIEW v_bars AS "
            f"SELECT * FROM read_parquet('{globs['bars']}', union_by_name = true, hive_partitioning = true) "
            "WHERE freq = '1d'"
        )
        self.con.execute(
            """
            CREATE OR REPLACE VIEW v_turnover AS
            SELECT instrument_id,
                   max(value_num) FILTER (WHERE metric_code = 'SHORT_TURNOVER') AS short_turnover,
                   max(value_num) FILTER (WHERE metric_code = 'ACTIVITY') AS activity_score,
                   max(value_num) FILTER (WHERE metric_code = 'VOL_RISE_SPEED') AS vol_rise_speed
            FROM v_metrics
            GROUP BY instrument_id
            """
        )
        self.con.execute(
            """
            CREATE OR REPLACE VIEW v_universe AS
            SELECT
                q.instrument_id AS symbol,
                i.code AS code,
                split_part(q.market_key, '.', 2) AS market,
                i.name AS raw_name,
                cast(q.last_price AS DOUBLE) AS price,
                cast(coalesce(q.change, q.last_price - q.pre_close) AS DOUBLE) AS change,
                cast(q.change_pct AS DOUBLE) AS change_pct,
                cast(q.open AS DOUBLE) AS open,
                cast(q.high AS DOUBLE) AS high,
                cast(q.low AS DOUBLE) AS low,
                cast(q.pre_close AS DOUBLE) AS prev_close,
                cast(q.volume AS DOUBLE) AS volume,
                cast(q.amount AS DOUBLE) AS amount,
                cast(q.turnover_pct AS DOUBLE) AS reported_turnover_pct,
                cast((q.high - q.low) / nullif(q.pre_close, 0) * 100 AS DOUBLE) AS amplitude_pct,
                cast(m.short_turnover AS DOUBLE) AS turnover_pct,
                cast(q.pe_ttm AS DOUBLE) AS pe_ttm,
                cast(q.total_shares AS DOUBLE) AS total_shares,
                cast(q.float_shares AS DOUBLE) AS float_shares,
                cast(q.trade_date AS VARCHAR) AS trade_date,
                q.quote_at AS quote_at,
                m.activity_score AS activity_score,
                m.vol_rise_speed AS vol_rise_speed
            FROM v_quotes q
            JOIN v_instruments i ON q.instrument_id = i.instrument_id
            LEFT JOIN v_turnover m ON q.instrument_id = m.instrument_id
            WHERE q.instrument_id IS NOT NULL AND q.last_price IS NOT NULL
            """
        )
        self._views_ready = True

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------
    def _query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        with self._lock:
            cur = self.con.execute(sql, params or [])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        return [dict(zip(cols, row)) for row in rows]

    def _one(self, sql: str, params: list[Any] | None = None) -> dict[str, Any] | None:
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def _universe_row(self, row: dict[str, Any]) -> dict[str, Any]:
        symbol = row["symbol"]
        name = _display_name(symbol, row.get("raw_name"))
        return {
            "symbol": symbol,
            "code": row.get("code"),
            "market": row.get("market"),
            "name": name,
            "price": _f(row.get("price")),
            "change": _f(row.get("change")),
            "changePct": _f(row.get("change_pct")),
            "open": _f(row.get("open")),
            "high": _f(row.get("high")),
            "low": _f(row.get("low")),
            "prevClose": _f(row.get("prev_close")),
            "volume": _f(row.get("volume")),
            "amount": _f(row.get("amount")),
            "turnoverPct": _f(row.get("turnover_pct") if row.get("turnover_pct") is not None else row.get("reported_turnover_pct")),
            "amplitudePct": _f(row.get("amplitude_pct")),
            "peTtm": _f(row.get("pe_ttm")),
            "tradeDate": _iso(row.get("trade_date")),
        }

    def _intraday_momentum(self) -> dict[str, dict[str, Any]]:
        """Latest-minute price speed and 5-minute change for all instruments.

        The result is cached per worker process because the warehouse is a
        fixed snapshot.  ``row_number`` reads only one trading day's 1-minute
        rows and keeps the most recent six observations per instrument:
        1-minute speed = latest / previous-minute close - 1,
        5-minute change = latest / close five minutes earlier - 1.
        """
        with self._lock:
            if self._momentum_cache is not None:
                return self._momentum_cache
            rows = self._query(
                """
                WITH latest AS (SELECT max(trade_date) AS d FROM v_minutes),
                ranked AS (
                    SELECT instrument_id,
                           minute_at,
                           cast(last_price AS DOUBLE) AS price,
                           row_number() OVER (
                               PARTITION BY instrument_id ORDER BY minute_at DESC
                           ) AS rn
                    FROM v_minutes, latest
                    WHERE trade_date = latest.d
                )
                SELECT instrument_id,
                       max(price) FILTER (WHERE rn = 1) AS last_price,
                       max(price) FILTER (WHERE rn = 2) AS price_1m,
                       max(price) FILTER (WHERE rn = 6) AS price_5m,
                       max(minute_at) FILTER (WHERE rn = 1) AS last_at
                FROM ranked
                WHERE rn <= 6
                GROUP BY instrument_id
                """
            )
            result: dict[str, dict[str, Any]] = {}
            for row in rows:
                last = _f(row.get("last_price"))
                result[row["instrument_id"]] = {
                    "speed_pct": _pct_change(last, _f(row.get("price_1m"))),
                    "change_5m_pct": _pct_change(last, _f(row.get("price_5m"))),
                    "last_minute_at": _iso_minute(row.get("last_at")),
                }
            self._momentum_cache = result
            return result

    # ------------------------------------------------------------------
    # API: health / metadata
    # ------------------------------------------------------------------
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
                "SELECT count(*) AS n, min(trade_date) AS d FROM v_universe"
            ) or {}
            calendar = self._one(
                "SELECT count(*) FILTER (WHERE is_open) AS open_days FROM v_trading_day WHERE market_key = 'CN.SH'"
            ) or {}
            as_of = self._one("SELECT max(trade_date) AS d FROM v_bars") or {}
        # Imported lazily so this module remains usable without the catalogue.
        from .qlib_alpha158 import FACTOR_COUNT, QLIB_VERSION

        try:
            tables_file = self.warehouse_root.parent.parent.parent / "schema" / "warehouse_tables.csv"
            if tables_file.exists():
                with tables_file.open("r", encoding="utf-8") as fh:
                    table_count = max(0, sum(1 for _ in fh) - 1)
            else:
                table_count = 56
        except OSError:
            table_count = 56
        result = {
            "ok": True,
            "service": "tdxview-local-worker",
            "transport": "stdio-jsonl",
            "warehouseRoot": str(self.warehouse_root),
            "dataset": "tdxview-cn-a-share",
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
            "tableCount": table_count,
            "factorCount": FACTOR_COUNT,
            "qlibVersion": QLIB_VERSION,
            "adjustType": "none",
            "currency": "CNY",
            "transportDescription": "本机 Electron IPC → Python 子进程 stdin/stdout；不监听任何端口",
        }
        self._health_cache = result
        return dict(result)

    # ------------------------------------------------------------------
    # API: search / universe / quote
    # ------------------------------------------------------------------
    def search(self, query: str = "", limit: int = 20) -> dict[str, Any]:
        q = (query or "").strip()
        limit = max(1, min(int(limit or 20), 60))
        if not q:
            rows = self._query(
                "SELECT * FROM v_universe WHERE price IS NOT NULL ORDER BY amount DESC NULLS LAST LIMIT ?",
                [limit],
            )
        else:
            like = f"%{q}%"
            alias_codes = [code for code, name in DISPLAY_ALIASES.items() if q.lower() in name.lower()]
            alias_clause = ""
            extra: list[Any] = []
            if alias_codes:
                alias_clause = " OR code IN (" + ",".join("?" for _ in alias_codes) + ")"
                extra = alias_codes
            rows = self._query(
                f"""
                SELECT * FROM v_universe
                WHERE price IS NOT NULL AND price > 0
                  AND (raw_name ILIKE ? OR code ILIKE ? OR symbol ILIKE ?{alias_clause})
                ORDER BY
                    CASE WHEN code = ? THEN 0 WHEN raw_name = ? THEN 1 ELSE 2 END,
                    amount DESC NULLS LAST, symbol ASC
                LIMIT ?
                """,
                [like, like, like, *extra, q.upper(), q, limit],
            )
        items = []
        for row in rows:
            item = self._universe_row(row)
            item["rawName"] = row.get("raw_name")
            items.append(item)
        return {"query": q, "items": items, "total": len(items)}

    def universe(
        self,
        query: str = "",
        market: str | None = None,
        sort: str = "amount",
        limit: int = 80,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit or 80), 300))
        offset = max(0, int(offset or 0))
        sort = str(sort or "amount")
        momentum_sorts = {"speed_desc", "gain5m_desc"}
        if sort not in _SORT_SQL and sort not in momentum_sorts:
            sort = "amount"
        where: list[str] = ["price IS NOT NULL", "price > 0"]
        params: list[Any] = []
        if query:
            like = f"%{query.strip()}%"
            alias_codes = [code for code, name in DISPLAY_ALIASES.items() if query.strip().lower() in name.lower()]
            if alias_codes:
                placeholders = ",".join("?" for _ in alias_codes)
                where.append(f"(raw_name ILIKE ? OR code ILIKE ? OR symbol ILIKE ? OR code IN ({placeholders}))")
                params.extend([like, like, like, *alias_codes])
            else:
                where.append("(raw_name ILIKE ? OR code ILIKE ? OR symbol ILIKE ?)")
                params.extend([like, like, like])
        if market and market.upper() in {"SH", "SZ", "BJ"}:
            where.append("market = ?")
            params.append(market.upper())
        where_sql = " AND ".join(where)
        if sort in momentum_sorts:
            # These two cross-sectional metrics are derived from the latest
            # trading day's 1-minute bars.  Compute them once, then sort the
            # (at most 5.6k) universe rows in Python before slicing.
            rows = self._query(f"SELECT * FROM v_universe WHERE {where_sql}", params)
            total = len(rows)
            momentum = self._intraday_momentum()
            for row in rows:
                metrics = momentum.get(row["symbol"]) or {}
                row["_speed_pct"] = metrics.get("speed_pct")
                row["_change_5m_pct"] = metrics.get("change_5m_pct")
                row["_last_minute_at"] = metrics.get("last_minute_at")
            key = "_speed_pct" if sort == "speed_desc" else "_change_5m_pct"
            rows.sort(key=lambda r: (r.get(key) is not None, r.get(key) or 0.0), reverse=True)
            rows = rows[offset:offset + limit]
        else:
            order = _SORT_SQL[sort]
            sql = f"""
                SELECT *, count(*) OVER () AS _total
                FROM v_universe
                WHERE {where_sql}
                ORDER BY {order}
                LIMIT ? OFFSET ?
            """
            rows = self._query(sql, [*params, limit, offset])
            total = _i(rows[0]["_total"]) if rows else 0
        items = []
        for row in rows:
            raw_name = row.get("raw_name")
            item = self._universe_row(row)
            item["rawName"] = raw_name
            if "_speed_pct" in row:
                item["speedPct"] = _f(row.get("_speed_pct"))
                item["change5mPct"] = _f(row.get("_change_5m_pct"))
                item["lastMinuteAt"] = row.get("_last_minute_at")
            items.append(item)
        return {
            "items": items,
            "total": total or 0,
            "limit": limit,
            "offset": offset,
            "sort": sort,
            "asOf": self.health().get("asOf"),
        }

    def quote(self, symbol: str) -> dict[str, Any]:
        self._validate_symbol(symbol)
        with self._quote_cache_lock:
            if symbol in self._quote_cache:
                return self._quote_cache[symbol]
        rows = self._query("SELECT * FROM v_universe WHERE symbol = ? LIMIT 1", [symbol])
        if not rows:
            raise LookupError(f"未找到标的: {symbol}")
        row = rows[0]
        raw_name = row.get("raw_name")
        item = self._universe_row(row)
        item["rawName"] = raw_name
        # 52-week high/low from daily bars.  This scans one instrument over the
        # 84MB daily dataset and takes ~0.4s the first time.
        try:
            stats = self._one(
                """
                SELECT max(high) AS high_52w, min(low) AS low_52w, count(*) AS bars
                FROM v_bars
                WHERE instrument_id = ?
                  AND trade_date > (SELECT max(trade_date) - INTERVAL 365 DAY FROM v_bars)
                """,
                [symbol],
            ) or {}
            item["week52High"] = _f(stats.get("high_52w"))
            item["week52Low"] = _f(stats.get("low_52w"))
            item["barsCount"] = _i(stats.get("bars"))
        except Exception:
            item["week52High"] = None
            item["week52Low"] = None
            item["barsCount"] = None
        with self._quote_cache_lock:
            self._quote_cache[symbol] = item
        return item

    def quotes(self, symbols: list[str], limit: int = 100) -> dict[str, Any]:
        """Lightweight batch snapshot lookup (no 52-week enrichment)."""
        if not isinstance(symbols, list):
            raise ValueError("symbols 必须是数组")
        clean: list[str] = []
        for symbol in symbols:
            if isinstance(symbol, str) and _SYMBOL_RE.match(symbol) and symbol not in clean:
                clean.append(symbol)
            if len(clean) >= max(1, min(int(limit or 100), 200)):
                break
        mapping = self.quote_map(clean)
        items = [mapping[symbol] for symbol in clean if symbol in mapping]
        missing = [symbol for symbol in clean if symbol not in mapping]
        return {"items": items, "missing": missing}

    # ------------------------------------------------------------------
    # API: OHLCV
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_symbol(symbol: str) -> None:
        if not isinstance(symbol, str) or not _SYMBOL_RE.match(symbol):
            raise ValueError(f"非法标的代码: {symbol!r}")

    def _name_for(self, symbol: str) -> str | None:
        rows = self._query(
            "SELECT name FROM v_instruments WHERE instrument_id = ? LIMIT 1", [symbol]
        )
        return _display_name(symbol, rows[0]["name"]) if rows else None

    def ohlcv(
        self,
        symbol: str,
        interval: str = "1D",
        limit: int | None = None,
        adjust: str = "none",
    ) -> dict[str, Any]:
        self._validate_symbol(symbol)
        interval = str(interval or "1D")
        if interval not in _INTERVAL_LABELS:
            raise ValueError(f"不支持的周期: {interval}")
        adjust = str(adjust or "none")
        if adjust not in _ADJUST_LABELS:
            raise ValueError(f"不支持的复权方式: {adjust}")
        cache_key = (symbol, interval, adjust)
        with self._lock:
            if cache_key in self._bar_cache:
                self._bar_cache.move_to_end(cache_key)
                cached = self._bar_cache[cache_key]
                if limit and int(limit) < len(cached["bars"]):
                    result = dict(cached)
                    result["bars"] = cached["bars"][-int(limit):]
                    result["meta"] = {**cached["meta"], "returnedBars": len(result["bars"])}
                    return result
                return cached
        if interval in _DAILY_INTERVALS:
            result = self._build_daily(symbol, interval, limit, adjust)
        else:
            result = self._build_intraday(symbol, interval, limit, adjust)
        with self._lock:
            self._bar_cache[cache_key] = result
            while len(self._bar_cache) > 24:
                self._bar_cache.popitem(last=False)
        return result

    @staticmethod
    def _adjust_multipliers(df: pd.DataFrame, adjust: str) -> pd.Series:
        """Per-bar price multiplier for forward/backward adjustment.

        The warehouse only stores unadjusted bars, but ``pre_close`` is the
        exchange ex-rights reference price on ex-dates (and the previous close
        otherwise).  ``pre_close / prev_close`` is therefore the ex-date
        adjustment factor; chaining all future factors gives 前复权 with the
        latest bar unchanged.  后复权 is the same chain normalised so the first
        bar is unchanged.  In this snapshot every non-ex-date row has
        pre_close == prev close, so no false adjustment is introduced.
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
            np.isfinite(close)
            & np.isfinite(pre)
            & (prev > 0)
            & np.isfinite(ratio)
            & (ratio > 0.05)
            & (ratio < 20.0)
            & (np.abs(ratio - 1.0) > 1e-9)
        )
        ratio = np.where(usable, ratio, 1.0)
        for i in range(n - 2, -1, -1):
            mult[i] = mult[i + 1] * ratio[i + 1]
        if adjust == "hfq" and mult[0] > 0:
            mult = mult / mult[0]
        return pd.Series(mult, index=df.index)

    def _daily_adjust_multipliers(self, symbol: str, adjust: str) -> pd.Series:
        """Date-indexed QFQ/HFQ multipliers from the symbol's full daily history."""
        key = (symbol, adjust)
        cached = self._adjust_mult_cache.get(key)
        if cached is not None:
            return cached
        rows = self._query(
            """
            SELECT trade_date, close, pre_close
            FROM v_bars
            WHERE instrument_id = ?
            ORDER BY trade_date
            """,
            [symbol],
        )
        if not rows:
            series = pd.Series(dtype="float64")
        else:
            frame = pd.DataFrame(rows)
            frame["trade_date"] = pd.to_datetime(frame["trade_date"])
            frame = frame.sort_values("trade_date").reset_index(drop=True)
            mult = self._adjust_multipliers(frame, adjust)
            series = pd.Series(mult.to_numpy(dtype="float64"), index=frame["trade_date"])
        with self._lock:
            if len(self._adjust_mult_cache) > 256:
                self._adjust_mult_cache.clear()
            self._adjust_mult_cache[key] = series
        return series

    def _build_daily(
        self,
        symbol: str,
        interval: str,
        limit: int | None,
        adjust: str = "none",
    ) -> dict[str, Any]:
        rows = self._query(
            """
            SELECT trade_date, open, high, low, close, pre_close, volume, amount
            FROM v_bars
            WHERE instrument_id = ?
            ORDER BY trade_date
            """,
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
                    open=("open", "first"),
                    high=("high", "max"),
                    low=("low", "min"),
                    close=("close", "last"),
                    volume=("volume", "sum"),
                    amount=("amount", "sum"),
                    _label_date=("trade_date", "last"),
                )
                .dropna(subset=["close"])
                .reset_index(drop=True)
            )
        if limit:
            out = out.tail(int(limit)).reset_index(drop=True)

        bars: list[dict[str, Any]] = []
        for _, r in out.iterrows():
            label = r["_label_date"]
            bars.append(
                {
                    "time": pd.Timestamp(label).strftime("%Y-%m-%d"),
                    "open": _f(r["open"]),
                    "high": _f(r["high"]),
                    "low": _f(r["low"]),
                    "close": _f(r["close"]),
                    "volume": _f(r["volume"]),
                    "amount": _f(r["amount"]),
                }
            )
        meta = {
            "symbol": symbol,
            "name": name,
            "interval": interval,
            "intervalLabel": _INTERVAL_LABELS[interval],
            "barCount": len(bars),
            "returnedBars": len(bars),
            "source": "md.bar",
            "sourceTable": "md.bar",
            "adjustType": adjust,
            "adjustLabel": _ADJUST_LABELS[adjust],
            "quality": "OK",
            "startDate": bars[0]["time"] if bars else None,
            "endDate": bars[-1]["time"] if bars else None,
            "volumeUnit": "股",
            "note": (
                "日线按行情仓库 OHLC 返回；周/月线由日线聚合，时间标注为周期内最后一个实际交易日。"
                if adjust == "none"
                else (
                    f"{_ADJUST_LABELS[adjust]}：按除权除息日 pre_close / 前收盘 的比值链式调整 "
                    "OHLC 与成交量（成交额不变）；周/月线先复权日线再聚合。"
                )
            ),
        }
        return {"symbol": symbol, "name": name, "interval": interval, "bars": bars, "meta": meta}

    def _build_intraday(
        self,
        symbol: str,
        interval: str,
        limit: int | None,
        adjust: str = "none",
    ) -> dict[str, Any]:
        agg_minutes, trading_days = _MINUTE_CONFIG[interval]
        as_of = self.health().get("asOf")
        if not as_of:
            raise LookupError("行情仓库无交易日数据")
        latest = date.fromisoformat(as_of)
        # Convert a trading-day budget to a generous calendar window (weekends
        # and holidays included) without reading all 725 partitions.
        start = latest - timedelta(days=int(trading_days * 1.65) + 10)
        rows = self._query(
            """
            SELECT trade_date, minute_at, last_price, volume, volume_multiplier
            FROM v_minutes
            WHERE instrument_id = ? AND trade_date >= ? AND trade_date <= ?
            ORDER BY minute_at
            """,
            [symbol, start.isoformat(), latest.isoformat()],
        )
        if not rows:
            raise LookupError(f"{symbol} 在所选周期暂无分钟数据")
        df = pd.DataFrame(rows)
        df["minute_at"] = pd.to_datetime(df["minute_at"])
        for col in ("last_price", "volume", "volume_multiplier"):
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
        # Minute volume in this warehouse is in lots.  Convert to shares so the
        # volume histogram uses the same unit as the daily chart.
        df["vol_shares"] = df["volume"] * df["volume_multiplier"].replace(0, 1.0)
        df["_minutes"] = df["minute_at"].dt.hour * 60 + df["minute_at"].dt.minute
        # Map the 240 minute slots to 0..239 across the lunch break.
        df["_slot"] = np.where(df["_minutes"] < 13 * 60, df["_minutes"] - 570, 120 + df["_minutes"] - 780)
        df["_bucket"] = df["_slot"] // agg_minutes
        df["_date"] = df["minute_at"].dt.normalize()
        latest_day: pd.Timestamp | None = None
        if interval == "intraday":
            # Time-share chart: latest trading day present for this symbol,
            # one point per minute, so the lunch break is part of the session.
            latest_day = df["_date"].max()
            df = df[df["_date"] == latest_day].reset_index(drop=True)
        grouped = df.groupby(["_date", "_bucket"], sort=True).agg(
            time=("minute_at", "first"),
            open=("last_price", "first"),
            high=("last_price", "max"),
            low=("last_price", "min"),
            close=("last_price", "last"),
            volume=("vol_shares", "sum"),
            rows=("last_price", "size"),
        ).reset_index()
        if interval == "intraday":
            # Typical 分时均价 is cumulative turnover / cumulative volume.  The
            # minute table has no amount column, so use last_price × volume as
            # a clearly-labelled estimate of that turnover.
            vol = grouped["volume"].astype("float64")
            grouped["average"] = (
                (grouped["close"].astype("float64") * vol).cumsum()
                / vol.cumsum().replace(0, np.nan)
            )
        fmap: pd.Series | None = None
        if adjust != "none":
            fmap = self._daily_adjust_multipliers(symbol, adjust)
            day_index = pd.to_datetime(grouped["_date"]).dt.normalize()
            mult = pd.to_numeric(day_index.map(fmap), errors="coerce").fillna(1.0).to_numpy(dtype="float64")
            for col in ("open", "high", "low", "close"):
                grouped[col] = grouped[col].astype("float64") * mult
            if "average" in grouped.columns:
                grouped["average"] = grouped["average"].astype("float64") * mult
            grouped["volume"] = grouped["volume"].astype("float64") / mult
        if limit:
            grouped = grouped.tail(int(limit)).reset_index(drop=True)
        bars = []
        for _, r in grouped.iterrows():
            bar = {
                "time": _wall_clock_epoch(r["time"]),
                "wallTime": pd.Timestamp(r["time"]).strftime("%Y-%m-%d %H:%M"),
                "open": _f(r["open"]),
                "high": _f(r["high"]),
                "low": _f(r["low"]),
                "close": _f(r["close"]),
                "volume": _f(r["volume"]),
                "amount": None,
            }
            if interval == "intraday":
                bar["average"] = _f(r.get("average"))
            bars.append(bar)
        name = self._name_for(symbol)
        prev_close: float | None = None
        if interval == "intraday" and latest_day is not None:
            prev = self._one(
                """
                SELECT trade_date, close FROM v_bars
                WHERE instrument_id = ? AND trade_date < ?
                ORDER BY trade_date DESC LIMIT 1
                """,
                [symbol, pd.Timestamp(latest_day).strftime("%Y-%m-%d")],
            )
            prev_close = _f(prev.get("close")) if prev else None
            if prev_close is not None and fmap is not None and prev.get("trade_date") is not None:
                factor = pd.to_numeric(
                    pd.Series([pd.Timestamp(prev["trade_date"])]).map(fmap), errors="coerce"
                ).fillna(1.0).iloc[0]
                prev_close = float(prev_close) * float(factor)
        meta = {
            "symbol": symbol,
            "name": name,
            "interval": interval,
            "intervalLabel": _INTERVAL_LABELS[interval],
            "barCount": len(bars),
            "returnedBars": len(bars),
            "source": "md.intraday_minute",
            "sourceTable": "md.intraday_minute",
            "adjustType": adjust,
            "adjustLabel": _ADJUST_LABELS[adjust],
            "quality": "LOCAL",
            "startDate": bars[0]["wallTime"] if bars else None,
            "endDate": bars[-1]["wallTime"] if bars else None,
            "volumeUnit": "股",
            "note": (
                f"由 1 分钟线按 A 股交易时段聚合为 {_INTERVAL_LABELS[interval]}；"
                "原始数据覆盖 2023-12-21 至 2026-12-18，成交量由手换算为股。"
                + (
                    ""
                    if adjust == "none"
                    else f" 已按 {_ADJUST_LABELS[adjust]} 用当日复权因子调整价格与成交量。"
                )
            ),
        }
        if interval == "intraday":
            meta.update(
                {
                    "tradeDate": pd.Timestamp(latest_day).strftime("%Y-%m-%d") if latest_day is not None else None,
                    "prevClose": prev_close,
                    "averageMethod": "累计（last_price×成交量）/ 累计成交量；分钟线无原始成交额，均价为估算值",
                    "note": (
                        f"最新交易日分时走势（{bars[0]['wallTime']} 至 {bars[-1]['wallTime']}，共 {len(bars)} 根 1 分钟线）；"
                        "价格线用最后成交价，黄色均价线由累计 last_price×成交量估算（分钟线无原始成交额）；未复权。"
                    ),
                }
            )
        return {"symbol": symbol, "name": name, "interval": interval, "bars": bars, "meta": meta}

    # ------------------------------------------------------------------
    # API: data provenance for the Factor engine
    # ------------------------------------------------------------------
    def factor_universe(self, size: int = 300) -> tuple[list[str], date]:
        """Return the fixed liquid universe used for factor research/backtests."""
        as_of = self.health().get("asOf")
        if not as_of:
            raise LookupError("行情仓库无交易日数据")
        size = max(30, min(int(size or 300), 1000))
        rows = self._query(
            "SELECT symbol FROM v_universe WHERE amount IS NOT NULL ORDER BY amount DESC NULLS LAST LIMIT ?",
            [size],
        )
        return [r["symbol"] for r in rows], date.fromisoformat(as_of)

    def load_factor_bars(self, symbols: list[str], start: str | date | None = None) -> pd.DataFrame:
        """Load all daily bars for the selected symbols into a sorted frame."""
        if not symbols:
            return pd.DataFrame()
        with self._lock:
            df = self.con.execute(
                """
                SELECT instrument_id, trade_date, open, high, low, close, volume, amount
                FROM v_bars
                WHERE list_contains(?, instrument_id)
                ORDER BY instrument_id, trade_date
                """,
                [symbols],
            ).df()
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        for col in ("open", "high", "low", "close", "volume", "amount"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        if start is not None:
            df = df[df["trade_date"] >= pd.Timestamp(start)]
        return df.reset_index(drop=True)

    def tradability_diagnostics(self) -> dict[str, Any]:
        """Partial, read-only limit-hit diagnostics from raw daily bars.

        Board-standard price limits only; current ST/退 names are excluded
        because historical ST status and IPO no-limit windows are not in the
        warehouse.  These counts are NOT applied to any backtest/gate.
        """
        with self._lock:
            row = self.con.execute(
                """
                SELECT
                    count(*) AS total_rows,
                    sum(CASE WHEN is_uncertain THEN 1 ELSE 0 END) AS uncertain_name_rows,
                    sum(CASE WHEN NOT is_uncertain AND close + 0.001 >= round(pre_close * (1 + rate), 2) THEN 1 ELSE 0 END) AS limit_up_candidates,
                    sum(CASE WHEN NOT is_uncertain AND close - 0.001 <= round(pre_close * (1 - rate), 2) THEN 1 ELSE 0 END) AS limit_down_candidates
                FROM (
                    SELECT b.close, b.pre_close,
                        CASE
                            WHEN upper(coalesce(b.market_key, '')) = 'CN.BJ' THEN 0.30
                            WHEN split_part(b.instrument_id, '.', 3) LIKE '300%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '301%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '688%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '689%' THEN 0.20
                            ELSE 0.10
                        END AS rate,
                        (upper(coalesce(i.name, '')) LIKE '%ST%' OR coalesce(i.name, '') LIKE '%退%') AS is_uncertain
                    FROM v_bars b
                    LEFT JOIN v_instruments i ON i.instrument_id = b.instrument_id
                    WHERE b.pre_close > 0 AND b.close > 0
                ) t
                """
            ).fetchone()
        total, uncertain, up, down = (int(value or 0) for value in row)
        return {
            "totalRows": total,
            "uncertainNameRows": uncertain,
            "limitUpCandidates": up,
            "limitDownCandidates": down,
            "limitUpShare": (up / total) if total else None,
            "limitDownShare": (down / total) if total else None,
            "appliedToBacktest": False,
            "partial": True,
            "methodNote": "按板块标准涨跌停比例与未复权 pre_close/close 识别候选；排除当前名称含 ST/退 的标的，因为历史 ST、IPO 无涨跌幅限制与精确分价规则尚未补齐。这是数据诊断，未进入任何 gate/回测执行层。",
        }

    def load_limit_flags(self, symbols: list[str], start: Any, end: Any) -> pd.DataFrame:
        """Return daily board-standard limit candidates for a symbol/date slice."""
        if not symbols:
            return pd.DataFrame(columns=["instrument_id", "trade_date", "limit_up", "limit_down"])
        with self._lock:
            frame = self.con.execute(
                """
                WITH base AS (
                    SELECT b.instrument_id, b.trade_date, b.close, b.pre_close, b.market_key,
                        CASE
                            WHEN upper(coalesce(b.market_key, '')) = 'CN.BJ' THEN 0.30
                            WHEN split_part(b.instrument_id, '.', 3) LIKE '300%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '301%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '688%'
                              OR split_part(b.instrument_id, '.', 3) LIKE '689%' THEN 0.20
                            ELSE 0.10
                        END AS rate,
                        (upper(coalesce(i.name, '')) LIKE '%ST%' OR coalesce(i.name, '') LIKE '%退%') AS is_uncertain
                    FROM v_bars b
                    LEFT JOIN v_instruments i ON i.instrument_id = b.instrument_id
                    WHERE b.pre_close > 0 AND b.close > 0
                      AND b.trade_date BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                      AND list_contains(?, b.instrument_id)
                )
                SELECT instrument_id, trade_date, rate, is_uncertain,
                    CASE WHEN NOT is_uncertain AND close + 0.001 >= round(pre_close * (1 + rate), 2) THEN true ELSE false END AS limit_up,
                    CASE WHEN NOT is_uncertain AND close - 0.001 <= round(pre_close * (1 - rate), 2) THEN true ELSE false END AS limit_down
                FROM base
                """,
                [pd.Timestamp(start).date(), pd.Timestamp(end).date(), list(symbols)],
            ).df()
        if not frame.empty:
            frame["trade_date"] = pd.to_datetime(frame["trade_date"])
        return frame

    def load_research_panel(self, universe_size: int = 300) -> dict[str, Any]:
        """Build the corrected factor-research panel.

        The universe is reconstructed every day from that day's traded amount
        (top N, no look-ahead).  The membership rows are only a view: all
        histories for the union of ever-selected symbols are loaded so that
        rolling features and forward labels still work after a stock leaves
        the daily top N.

        Prices are HFQ-adjusted with the existing ex-rights chain.  HFQ is
        prefix-stable (unlike QFQ), so deleting future rows does not change an
        earlier adjusted price.  Volume is scaled inversely and amount is left
        unchanged, preserving VWAP = amount / volume in the adjusted scale.
        """
        size = max(30, min(int(universe_size or 300), 1000))
        as_of = self.health().get("asOf")
        if not as_of:
            raise LookupError("行情仓库无交易日数据")

        with self._lock:
            membership = self.con.execute(
                """
                WITH ranked AS (
                    SELECT instrument_id, trade_date, amount,
                           row_number() OVER (
                               PARTITION BY trade_date
                               ORDER BY amount DESC NULLS LAST, instrument_id
                           ) AS rn
                    FROM v_bars
                    WHERE freq = '1d' AND amount IS NOT NULL AND close > 0
                )
                SELECT instrument_id, trade_date, amount, rn AS rank
                FROM ranked
                WHERE rn <= ?
                ORDER BY trade_date, rn
                """,
                [size],
            ).df()
            if membership.empty:
                raise LookupError("因子研究样本池为空")
            membership["trade_date"] = pd.to_datetime(membership["trade_date"])
            symbols = sorted(membership["instrument_id"].astype(str).unique().tolist())
            bars = self.con.execute(
                """
                SELECT instrument_id, trade_date, open, high, low, close,
                       pre_close, volume, amount
                FROM v_bars
                WHERE freq = '1d' AND list_contains(?, instrument_id)
                ORDER BY instrument_id, trade_date
                """,
                [symbols],
            ).df()
            calendar = self.con.execute(
                "SELECT DISTINCT trade_date FROM v_bars WHERE freq = '1d' ORDER BY trade_date"
            ).df()["trade_date"]

        if bars.empty:
            raise LookupError("因子研究样本池为空")
        bars["trade_date"] = pd.to_datetime(bars["trade_date"])
        for col in ("open", "high", "low", "close", "pre_close", "volume", "amount"):
            bars[col] = pd.to_numeric(bars[col], errors="coerce")
        bars = bars.sort_values(["instrument_id", "trade_date"], kind="mergesort").reset_index(drop=True)

        # Reuse the display layer's HFQ chain exactly, so chart and factor
        # research cannot drift into two different adjustment definitions.
        mult = np.ones(len(bars), dtype="float64")
        for _, group in bars.groupby("instrument_id", sort=False):
            mult[group.index.to_numpy()] = self._adjust_multipliers(group, "hfq").to_numpy(dtype="float64")
        for col in ("open", "high", "low", "close"):
            bars[col] = bars[col].astype("float64") * mult
        bars["volume"] = bars["volume"].astype("float64") / mult
        bars["_row_id"] = np.arange(len(bars), dtype="int64")

        calendar = pd.DatetimeIndex(pd.to_datetime(calendar)).sort_values().unique()
        bars["_label0"] = calendar_forward_label(bars, calendar, 1).to_numpy(dtype="float64")
        bars = bars.drop(columns=["pre_close"])

        frame = bars.merge(
            membership[["instrument_id", "trade_date", "rank"]],
            on=["instrument_id", "trade_date"],
            how="inner",
            sort=False,
        )
        if frame.empty:
            raise LookupError("因子研究样本池没有有效日线")
        frame = frame.sort_values(["trade_date", "rank"], kind="mergesort").reset_index(drop=True)
        membership_dates = int(frame["trade_date"].nunique())
        membership_counts = frame.groupby("trade_date").size()

        names = self.names_for_symbols(symbols)
        quotes = self.quote_map(symbols)
        return {
            "symbols": symbols,
            "asOf": date.fromisoformat(str(as_of)),
            "frame": frame,
            "full_frame": bars,
            "names": names,
            "quotes": quotes,
            "size": size,
            "universeRule": "amount_top_n_pit",
            "adjustment": "hfq",
            "dataVersion": RESEARCH_DATA_VERSION,
            "calendar": calendar,
            "membershipDates": membership_dates,
            "membershipPerDateMin": int(membership_counts.min()) if len(membership_counts) else 0,
            "membershipPerDateMax": int(membership_counts.max()) if len(membership_counts) else 0,
            "unionSymbols": len(symbols),
        }

    def names_for_symbols(self, symbols: list[str]) -> dict[str, str]:
        if not symbols:
            return {}
        rows = self._query(
            "SELECT instrument_id, name FROM v_instruments WHERE list_contains(?, instrument_id)",
            [symbols],
        )
        return {r["instrument_id"]: _display_name(r["instrument_id"], r["name"]) or r["instrument_id"] for r in rows}

    def quote_map(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        if not symbols:
            return {}
        rows = self._query(
            "SELECT * FROM v_universe WHERE list_contains(?, symbol)", [symbols]
        )
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            raw_name = row.get("raw_name")
            item = self._universe_row(row)
            item["rawName"] = raw_name
            result[item["symbol"]] = item
        return result

    def close(self) -> None:
        try:
            with self._lock:
                self.con.close()
        except Exception as exc:  # noqa: BLE001 - 关闭内存 DuckDB 失败可忽略，记录到故障表
            from kagent.runtime import faults as _faults

            _faults.record("silent.data.tdxview.data_service.close", exc, kind="degraded")


__all__ = ["DataService", "DISPLAY_ALIASES"]
