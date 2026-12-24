"""分钟日数据统一读入口（2026-12-24，切到 tdxview DataService）。

此前 Kagent 有多个模块直接 glob/read ``data/intraday/*.parquet``（api_iv_chart、
ivchannel snapshot/coverage、scanner_core.iv_backend、same_time、volume_structure、
minute_review、follow_watch）。这些读法统一收口到本模块：

- **生产默认（无 ``IV_INTRADAY_DIR`` 环境变量）**：读 tdxview canonical
  ``md.intraday_minute``（DataService / DuckDB 内存视图）；canonical 尚未覆盖的
  日期（例如 ingestion 前的 12-21..12-23）继续从旧 ``data/intraday`` 回退。
- **显式 legacy 模式**（``IV_INTRADAY_DIR`` 被设置，或调用方传 ``base``）：
  只读该目录的 parquet——测试/回退路径，保持旧行为不变。
- **写路径**：不在这里写旧 parquet；日常 ingestion 由 ``canonical_ingest`` 负责。

单位与旧 parquet 同构：``symbol_key`` 用 ``SH.600000``；``time`` 为 ``datetime.time``；
``vol`` 为手；``avg`` 为累计均价；``price`` 为该分钟最后价。
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path

log = logging.getLogger(__name__)

_lock = threading.RLock()
_days_cache: tuple[float, list[str]] | None = None
_DAYS_TTL_S = 30.0


def reset_cache() -> None:
    """ingestion 后/测试用：清 canonical 日期缓存。"""
    global _days_cache
    with _lock:
        _days_cache = None


def _legacy_dir(base: Path | str | None = None) -> Path:
    if base is not None:
        return Path(base)
    from kagent import paths

    return paths.intraday_dir()


def legacy_mode(base: Path | str | None = None) -> bool:
    """调用方显式给目录/环境变量指定目录时走旧 parquet（测试与回退）。"""
    if base is not None:
        return True
    return bool(os.environ.get("IV_INTRADAY_DIR"))


def _canonical_enabled(base: Path | str | None = None) -> bool:
    if legacy_mode(base):
        return False
    try:
        from kagent.data import tdxview_bridge as tv

        return bool(tv.available())
    except Exception:  # noqa: BLE001 - 无仓库/无 duckdb 时退回 legacy
        return False


def _legacy_days(base: Path | str | None = None) -> list[str]:
    try:
        d = _legacy_dir(base)
        if not d.exists():
            return []
        return sorted(p.stem for p in d.glob("*.parquet") if len(p.stem) == 10)
    except Exception as exc:  # noqa: BLE001
        log.info("[intraday_store] 读旧 intraday 目录失败：%s", exc)
        return []


def canonical_days() -> list[str] | None:
    """canonical ``v_minutes`` 的交易日（升序）；不可用返回 None。"""
    global _days_cache
    import time as _time

    now = _time.time()
    with _lock:
        if _days_cache is not None and now - _days_cache[0] < _DAYS_TTL_S:
            return list(_days_cache[1])
    try:
        from kagent.data import tdxview_bridge as tv

        if not tv.available():
            return None
        svc = tv.get_data_service()
        meta_glob = (tv.warehouse_root() / "md" / "intraday_minute_meta" / "trade_date=*" / "data_0.parquet").as_posix()
        try:
            rows = svc._query(
                f"SELECT DISTINCT CAST(trade_date AS DATE) AS trade_date "
                f"FROM read_parquet('{meta_glob}') ORDER BY trade_date"
            )
        except Exception:  # noqa: BLE001 - meta 不可用回退 v_minutes
            rows = svc._query("SELECT DISTINCT trade_date FROM v_minutes ORDER BY trade_date")
        days = sorted(str(r["trade_date"])[:10] for r in rows)
    except Exception as exc:  # noqa: BLE001 - 统一回退 legacy
        log.info("[intraday_store] canonical 日期查询失败（回退 legacy）：%s", exc)
        return None
    with _lock:
        _days_cache = (now, days)
    return list(days)


def available_days(before: str | None = None, *, base: Path | str | None = None) -> list[str]:
    """可用分钟交易日（升序）；``before`` 为严格早于（不包含该日）。"""
    if legacy_mode(base):
        days = _legacy_days(base)
    else:
        c = canonical_days()
        days = list(c) if c is not None else []
        # 过渡期：canonical 尚未覆盖的尾部几天仍从旧目录补齐（ingestion 后可全空）。
        have = set(days)
        for d in _legacy_days():
            if d not in have:
                days.append(d)
        days = sorted(days)
    if before:
        days = [d for d in days if d < str(before)[:10]]
    return days


def _old_symbol(instrument_id: str) -> str:
    """``CN.SH.600000`` → ``SH.600000``（旧 parquet 的 symbol_key 口径）。"""
    s = str(instrument_id or "")
    parts = s.split(".")
    if len(parts) == 3 and parts[0] == "CN":
        return f"{parts[1]}.{parts[2]}"
    return s


def _old_symbol_to_instrument(symbol_key: str) -> str:
    s = str(symbol_key or "").strip().upper()
    parts = s.split(".")
    if len(parts) == 2 and parts[0] in ("SH", "SZ", "BJ"):
        return f"CN.{parts[0]}.{parts[1]}"
    if len(parts) == 3 and parts[0] == "CN":
        return s
    if len(s) == 6 and s.isdigit():
        if s.startswith(("4", "8", "92")):
            return f"CN.BJ.{s}"
        if s.startswith(("6", "90")):
            return f"CN.SH.{s}"
        return f"CN.SZ.{s}"
    return s


def _canonical_rows_to_old(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        mt = r.get("minute_at")
        t = mt.time() if hasattr(mt, "time") else str(mt)[11:16]
        try:
            price = float(r["last_price"]) if r.get("last_price") is not None else None
            avg = float(r["avg_price"]) if r.get("avg_price") is not None else None
            vol = float(r.get("volume") or 0.0)
        except (TypeError, ValueError):
            continue
        out.append({
            "symbol_key": _old_symbol(str(r.get("instrument_id") or "")),
            "time": t,
            "price": price,
            "vol": vol,
            "avg": avg,
        })
    return out


def _legacy_day_rows(day: str, base: Path | str | None = None,
                     columns: list[str] | None = None) -> list[dict] | None:
    d = _legacy_dir(base)
    p = d / f"{day}.parquet"
    if not p.exists():
        return None
    try:
        import pyarrow.parquet as pq

        cols = columns or ["symbol_key", "time", "price", "vol", "avg"]
        return pq.read_table(p, columns=cols).to_pylist()
    except Exception as exc:  # noqa: BLE001 - 读失败等价于不可用
        log.info("[intraday_store] 读旧文件失败 %s %s：%s", day, p, exc)
        return None


def _canonical_has_day(day: str) -> bool:
    c = canonical_days()
    return bool(c and day in set(c))


def load_day_rows(
    day: str,
    *,
    base: Path | str | None = None,
    columns: list[str] | None = None,
) -> list[dict] | None:
    """某交易日全市场分钟行（旧 parquet 同构）；没有数据返回 None。"""
    day = str(day)[:10]
    if not legacy_mode(base) and _canonical_enabled(base) and _canonical_has_day(day):
        try:
            from kagent.data import tdxview_bridge as tv

            svc = tv.get_data_service()
            rows = svc._query(
                "SELECT instrument_id, minute_at, last_price, avg_price, volume "
                "FROM v_minutes WHERE trade_date = ?",
                [day],
            )
            out = _canonical_rows_to_old(rows)
            if columns:
                keep = set(columns)
                out = [{k: v for k, v in r.items() if k in keep} for r in out]
            if out:
                return out
        except Exception as exc:  # noqa: BLE001 - canonical 读失败回退旧目录
            log.info("[intraday_store] canonical 读 %s 失败（回退 legacy）：%s", day, exc)
    return _legacy_day_rows(day, base, columns)


def load_day_frame(
    day: str,
    *,
    base: Path | str | None = None,
    columns: list[str] | None = None,
):
    """某交易日全市场分钟行 → ``pandas.DataFrame``；没有数据返回 None。"""
    import pandas as pd

    rows = load_day_rows(day, base=base, columns=columns)
    if rows is None:
        return None
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    if columns:
        for c in columns:
            if c not in df.columns:
                df[c] = None
        df = df[columns]
    return df


def load_symbol_day_frame(code: str, day: str, *, base: Path | str | None = None,
                          columns: list[str] | None = None):
    """单只票某日分钟行 → DataFrame（旧列名）；没有数据返回 None。"""
    import pandas as pd

    day = str(day)[:10]
    cols = columns or ["symbol_key", "time", "price", "vol", "avg"]
    if not legacy_mode(base) and _canonical_enabled(base) and _canonical_has_day(day):
        try:
            from kagent.data import tdxview_bridge as tv

            svc = tv.get_data_service()
            symbol = _old_symbol_to_instrument(code)
            rows = svc._query(
                "SELECT instrument_id, minute_at, last_price, avg_price, volume "
                "FROM v_minutes WHERE instrument_id = ? AND trade_date = ?",
                [symbol, day],
            )
            out = _canonical_rows_to_old(rows)
            if out:
                df = pd.DataFrame(out)
                return df[cols]
        except Exception as exc:  # noqa: BLE001
            log.info("[intraday_store] canonical 读 %s/%s 失败（回退 legacy）：%s", code, day, exc)
    try:
        d = _legacy_dir(base) / f"{day}.parquet"
        if not d.exists():
            return None
        import pyarrow.parquet as pq

        key = _old_symbol(_old_symbol_to_instrument(code))
        # 旧文件可能只有 symbol_key 全列；用过滤读完再选列，避免全量转 pandas。
        tbl = pq.read_table(d, columns=list(dict.fromkeys(["symbol_key", *cols])),
                            filters=[("symbol_key", "=", key)])
        if tbl.num_rows == 0:
            tbl = pq.read_table(d, columns=list(dict.fromkeys(["symbol_key", *cols])))
            df = tbl.to_pandas()
            df = df[df["symbol_key"].astype(str).str.endswith("." + str(code)[-6:])]
            return df[cols] if not df.empty else None
        df = tbl.to_pandas()
        return df[cols] if not df.empty else None
    except Exception as exc:  # noqa: BLE001
        log.info("[intraday_store] legacy 读 %s/%s 失败：%s", code, day, exc)
        return None


def day_symbol_count(day: str, *, base: Path | str | None = None) -> int:
    """某交易日覆盖的标的数；没有数据返回 -1（沿用 coverage 的旧语义）。"""
    day = str(day)[:10]
    if legacy_mode(base):
        p = _legacy_dir(base) / f"{day}.parquet"
        if not p.exists():
            return -1
        try:
            import pyarrow.parquet as pq

            return int(pq.read_table(p, columns=["symbol_key"]).column("symbol_key").to_pandas().nunique())
        except Exception:  # noqa: BLE001
            return -1
    if _canonical_enabled(base) and _canonical_has_day(day):
        try:
            from kagent.data import tdxview_bridge as tv

            svc = tv.get_data_service()
            meta = tv.warehouse_root() / "md" / "intraday_minute_meta" / f"trade_date={day}" / "data_0.parquet"
            if meta.exists():
                row = svc._one(
                    f"SELECT count(DISTINCT instrument_id) AS n FROM read_parquet('{meta.as_posix()}')"
                ) or {}
                return int(row.get("n") or 0)
            row = svc._one(
                "SELECT count(DISTINCT instrument_id) AS n FROM v_minutes WHERE trade_date = ?",
                [day],
            ) or {}
            return int(row.get("n") or 0)
        except Exception as exc:  # noqa: BLE001
            log.info("[intraday_store] canonical count %s 失败：%s", day, exc)
    if _legacy_dir(base).joinpath(f"{day}.parquet").exists():
        return day_symbol_count(day, base=_legacy_dir(base))
    return -1


def missing_symbols(day: str, symbols: Iterable[str], *, base: Path | str | None = None) -> list[str]:
    """某交易日缺哪些标的（symbols 用 ``SH.600000`` 旧键或 6 位代码均可）。"""
    day = str(day)[:10]
    have: set[str] = set()
    if not legacy_mode(base) and _canonical_enabled(base) and _canonical_has_day(day):
        try:
            from kagent.data import tdxview_bridge as tv

            svc = tv.get_data_service()
            meta = tv.warehouse_root() / "md" / "intraday_minute_meta" / f"trade_date={day}" / "data_0.parquet"
            if meta.exists():
                rows = svc._query(
                    f"SELECT DISTINCT instrument_id FROM read_parquet('{meta.as_posix()}')"
                )
            else:
                rows = svc._query(
                    "SELECT DISTINCT instrument_id FROM v_minutes WHERE trade_date = ?", [day]
                )
            have = {_old_symbol(str(r["instrument_id"])) for r in rows}
        except Exception as exc:  # noqa: BLE001
            log.info("[intraday_store] canonical missing_symbols %s 失败：%s", day, exc)
    if not have:
        p = _legacy_dir(base) / f"{day}.parquet"
        if not p.exists():
            return list(symbols)
        try:
            import pyarrow.parquet as pq

            have = set(pq.read_table(p, columns=["symbol_key"]).column("symbol_key").to_pylist())
        except Exception:  # noqa: BLE001
            return list(symbols)
    out = []
    for s in symbols:
        key = s if "." in str(s) else _old_symbol(_old_symbol_to_instrument(s))
        if key not in have:
            out.append(s)
    return out


def day_amount_curve(day: str, *, base: Path | str | None = None) -> tuple[tuple[str, ...], tuple[float, ...]]:
    """某交易日全市场按分钟累计成交额（亿元）——same_time 用。

    canonical：DuckDB 聚合 ``price × volume × 100``（旧文件为 ``price*vol*100`` 口径，
    分钟成交额估算）。返回 ``(分钟字符串升序, 累计额亿)``；没有数据返回空元组。
    """
    day = str(day)[:10]
    if not legacy_mode(base) and _canonical_enabled(base) and _canonical_has_day(day):
        try:
            from kagent.data import tdxview_bridge as tv

            svc = tv.get_data_service()
            rows = svc._query(
                "SELECT strftime(minute_at, '%H:%M') AS hm, "
                "SUM(CAST(last_price AS DOUBLE) * CAST(volume AS DOUBLE) * 100.0) AS amt "
                "FROM v_minutes WHERE trade_date = ? GROUP BY 1 ORDER BY 1",
                [day],
            )
            vals: list[float] = []
            acc = 0.0
            for r in rows:
                acc += float(r.get("amt") or 0.0)
                vals.append(acc / 1e8)
            return tuple(str(r["hm"]) for r in rows), tuple(vals)
        except Exception as exc:  # noqa: BLE001
            log.info("[intraday_store] canonical amount curve %s 失败：%s", day, exc)
    try:
        import pandas as pd

        p = _legacy_dir(base) / f"{day}.parquet"
        if not p.exists():
            return (), ()
        df = pd.read_parquet(p, columns=["time", "price", "vol"])
        if df.empty:
            return (), ()
        mins = df["time"].map(lambda t: t.strftime("%H:%M") if hasattr(t, "strftime") else str(t)[:5])
        amt = df["price"].astype(float) * df["vol"].astype(float) * 100.0
        g = amt.groupby(mins, sort=True).sum()
        cum = g.cumsum() / 1e8
        return tuple(cum.index.tolist()), tuple(float(x) for x in cum.values)
    except Exception as exc:  # noqa: BLE001
        log.info("[intraday_store] legacy amount curve %s 失败：%s", day, exc)
        return (), ()


__all__ = [
    "available_days", "canonical_days", "day_amount_curve", "day_symbol_count",
    "legacy_mode", "load_day_frame", "load_day_rows", "load_symbol_day_frame",
    "missing_symbols", "reset_cache",
]
