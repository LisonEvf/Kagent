"""tdxview canonical 仓库的日常 ingestion（2026-12-24）。

数据源仍是同一套 TDX 协议：日线/分钟经 gateway（opentdx 会话池）读取；分钟历史
回填可直接从旧 ``data/intraday/{day}.parquet`` 转写。写入的是迁入的 canonical
Parquet 仓库：

- ``md/intraday_minute/trade_date=YYYY-MM-DD/data_0.parquet``（+ ``_meta``）
- ``md/bar/year=YYYY/data_ingest_YYYYMMDD.parquet``（unadjusted；pre_close 由
  opentdx QFQ/NONE 两条日线的复权因子反推，保证 tdxview 读取时 qfq 链正确）
- ``ref/trading_day/data_0.parquet``（补新交易日，is_open=true）
- ``ops/ingest_run/dataset=quotation.K_Line``（追加一条运行记录）

幂等：同一天重跑覆盖当天的 ``data_ingest_*`` / ``trade_date=`` 分区文件；
不重写既有历史文件。所有写先落 ``.tmp`` 再原子替换；失败不污染 canonical。
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- helpers

def _root(root: str | Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    from kagent.data import tdxview_bridge as tv

    r = tv.warehouse_root()
    if r is None:
        raise FileNotFoundError("未找到 tdxview canonical 仓库（data/warehouse/2026_12_parquet）")
    return r


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _run_id() -> str:
    return "run_kagent_" + uuid.uuid4().hex[:24]


def _atomic_write(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{int(time.time() * 1000)}")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def _refresh() -> None:
    """清同一进程内的 DuckDB 缓存 / intraday_store 日期缓存。"""
    try:
        from kagent.data import intraday_store

        intraday_store.reset_cache()
    except Exception as exc:  # noqa: BLE001
        log.debug("[ingest] reset intraday_store cache failed: %s", exc)
    try:
        from kagent.data import tdxview_bridge as tv

        refresh = getattr(tv, "refresh", None)
        if callable(refresh):
            refresh()
    except Exception as exc:  # noqa: BLE001
        log.debug("[ingest] refresh tdxview_bridge failed: %s", exc)


def _dec_vals(values: Iterable[Any], precision: int, scale: int):
    out = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        try:
            f = float(v)
            if not math.isfinite(f):
                out.append(None)
                continue
            out.append(Decimal(str(round(f, scale))))
        except (TypeError, ValueError):
            out.append(None)
    return pa.array(out, type=pa.decimal128(precision, scale))


def _market_enum(code: str):
    from opentdx import MARKET

    if code.startswith(("4", "8", "92")):
        return MARKET.BJ
    if code.startswith(("6", "90")):
        return MARKET.SH
    return MARKET.SZ


def _instrument(code: str) -> str:
    if code.startswith(("4", "8", "92")):
        return f"CN.BJ.{code}"
    if code.startswith(("6", "90")):
        return f"CN.SH.{code}"
    return f"CN.SZ.{code}"


def _schema(root: Path, rel: str) -> pa.Schema:
    files = sorted(root.glob(rel))
    if not files:
        raise FileNotFoundError(f"找不到 canonical schema 样本：{root / rel}")
    return pq.read_schema(files[0])


# ---------------------------------------------------------------- minutes

def _minute_slot_map() -> dict[str, int]:
    from kagent.scanner_core.bars import index_to_label

    return {index_to_label(i): i for i in range(240)}


def ingest_minutes_frame(day: str, df, *, root: str | Path | None = None,
                         run_id: str | None = None, batch_id: str | None = None) -> dict:
    """把一天全市场分钟 DataFrame（旧列 symbol_key/time/price/vol/avg）写进 canonical。"""
    import pandas as pd

    root = _root(root)
    day = str(day)[:10]
    run_id = run_id or _run_id()
    batch_id = batch_id or f"b_kg_{day.replace('-', '')}"
    if df is None or len(df) == 0:
        raise ValueError(f"{day} 分钟数据为空")
    df = df.copy()
    symbol = df["symbol_key"].astype(str).str.upper()
    if not symbol.str.match(r"^(SH|SZ|BJ)\.\d{6}$").all():
        bad = sorted(set(symbol[~symbol.str.match(r"^(SH|SZ|BJ)\.\d{6}$")].head(5)))
        raise ValueError(f"{day} symbol_key 格式异常：{bad}")
    times = df["time"].map(lambda x: x.strftime("%H:%M") if hasattr(x, "strftime") else str(x)[:5])
    slots = times.map(_minute_slot_map())
    ok = slots.notna()
    if not ok.any():
        raise ValueError(f"{day} 没有有效分钟时间")
    df = df[ok].reset_index(drop=True)
    times = times[ok].reset_index(drop=True)
    slots = slots[ok].astype("int32").to_numpy()
    symbol = symbol[ok].reset_index(drop=True)
    df = df.reset_index(drop=True)
    n = len(df)
    trade_date = date.fromisoformat(day)
    minute_at = pd.to_datetime(day + " " + times.astype(str))
    observed = _now()
    minute_schema = _schema(root, "md/intraday_minute/trade_date=*/data_0.parquet")
    table = pa.Table.from_arrays(
        [
            pa.array(["CN." + s for s in symbol], type=pa.string()),
            pa.array(["CN." + s.split(".")[0] for s in symbol], type=pa.string()),
            pa.array(slots, type=pa.int32()),
            pa.array(minute_at.to_numpy(), type=pa.timestamp("us")),
            pa.array([True] * n, type=pa.bool_()),
            _dec_vals(df["price"], 20, 6),
            _dec_vals(df["avg"], 20, 6),
            pa.array(df["vol"].astype("float64").fillna(0.0).round().astype("int64"), type=pa.int64()),
            pa.array(["LOT"] * n, type=pa.string()),
            pa.array([100] * n, type=pa.int16()),
            pa.array([None] * n, type=pa.decimal128(24, 4)),
            pa.array(["quotation.HistoryOrders"] * n, type=pa.string()),
            pa.array([batch_id] * n, type=pa.string()),
            pa.array([observed] * n, type=pa.timestamp("us")),
            pa.array(["OK"] * n, type=pa.string()),
            pa.array([trade_date] * n, type=pa.date32()),
        ],
        schema=minute_schema,
    )
    dest = root / "md" / "intraday_minute" / f"trade_date={day}" / "data_0.parquet"
    _atomic_write(table, dest)

    # meta：按标的汇总一行（DataService 不依赖，但保持仓库自描述完整）
    meta_schema = _schema(root, "md/intraday_minute_meta/trade_date=*/data_0.parquet")
    meta_rows = []
    for inst, grp in df.assign(_inst="CN." + symbol).groupby("_inst", sort=True):
        mk = "CN." + str(inst).split(".")[1]
        meta_rows.append({
            "instrument_id": inst, "market_key": mk, "trade_date": trade_date,
            "source_protocol": "quotation.HistoryOrders",
            "raw_id": f"kagent_min_{day.replace('-', '')}_{str(inst).rsplit('.', 1)[-1]}",
            "run_id": run_id, "batch_id": batch_id,
            "minute_template": "09:30-11:29,13:00-14:59; kagent legacy/intraday ingestion",
            "volume_raw_unit": "LOT", "first_avg_increment_raw": None,
            "pre_close": None, "pre_close_source": "UNAVAILABLE",
        })
    if meta_rows:
        _atomic_write(pa.Table.from_pylist(meta_rows, schema=meta_schema),
                      root / "md" / "intraday_minute_meta" / f"trade_date={day}" / "data_0.parquet")
    return {"day": day, "rows": n, "symbols": int(symbol.nunique()), "path": str(dest),
            "run_id": run_id, "batch_id": batch_id}


def ingest_minutes_legacy(day: str, *, root: str | Path | None = None,
                          legacy_dir: str | Path | None = None) -> dict:
    """把旧 ``data/intraday/{day}.parquet`` 转写进 canonical（12-21..23 回填用）。"""
    from kagent import paths

    src = (Path(legacy_dir) if legacy_dir else paths.intraday_dir()) / f"{day}.parquet"
    if not src.exists():
        raise FileNotFoundError(src)
    tbl = pq.read_table(src, columns=["symbol_key", "time", "price", "vol", "avg"])
    df = tbl.to_pandas()
    out = ingest_minutes_frame(day, df, root=root)
    out["source"] = f"legacy:{src}"
    return out


def fetch_minutes_day(day: str, codes: list[str] | None = None, *,
                      workers: int = 4, root: str | Path | None = None) -> dict:
    """从 opentdx（gateway）拉一天全市场分钟（仅在 canonical/旧文件均无该日时用）。"""
    import pandas as pd

    from kagent.data.gateway import get_pool

    root = _root(root)
    day = str(day)[:10]
    target = date.fromisoformat(day)
    if codes is None:
        codes = list_universe_codes(root)
    pool = get_pool("canonical-ingest", size=max(1, int(workers)))
    rows: list[dict] = []

    def _one(code: str):
        try:
            r = pool.stock_tick_chart(_market_enum(code), code, query_date=target) or []
        except Exception:  # noqa: BLE001 - 单只失败不拖垮整日
            return []
        out = []
        key = _instrument(code)[3:]          # CN.SH.600000 → SH.600000
        for p in r:
            t = p.get("time")
            if t is None:
                continue
            out.append({"symbol_key": key, "time": t,
                        "price": p.get("price"), "vol": p.get("vol"), "avg": p.get("avg")})
        return out

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        for part in ex.map(_one, codes):
            rows.extend(part)
    if not rows:
        raise RuntimeError(f"{day} 从 gateway 未取到任何分钟数据")
    df = pd.DataFrame(rows)
    # 统一 time 成 HH:MM:SS 字符串（可能为 datetime.time 或 str）
    out = ingest_minutes_frame(day, df, root=root)
    out["source"] = "gateway:stock_tick_chart"
    return out


# ---------------------------------------------------------------- daily

def list_universe_codes(root: str | Path | None = None) -> list[str]:
    """当前应覆盖的 A 股代码：canonical v_bars ∪ 旧 data/history ∪ 市场快照缓存。"""
    root = _root(root)
    codes: set[str] = set()
    try:
        from kagent.data import tdxview_bridge as tv

        svc = tv.get_data_service()
        for r in svc._query("SELECT DISTINCT instrument_id FROM v_bars"):
            codes.add(str(r["instrument_id"]).rsplit(".", 1)[-1])
    except Exception as exc:  # noqa: BLE001
        log.info("[ingest] list_universe canonical failed: %s", exc)
    try:
        from kagent import paths

        for p in (paths.data_root() / "history" / "kline").glob("*.jsonl"):
            codes.add(p.stem)
        snap = paths.data_root() / "cache" / "live" / "market_snapshot.json"
        if snap.exists():
            doc = json.loads(snap.read_text(encoding="utf-8"))
            val = doc.get("value") if isinstance(doc.get("value"), dict) else doc
            for r in (val.get("_rows") or val.get("stocks") or []):
                c = str(r.get("code") or "")
                if len(c) == 6 and c.isdigit():
                    codes.add(c)
    except Exception as exc:  # noqa: BLE001
        log.info("[ingest] list_universe legacy/snapshot failed: %s", exc)
    return sorted(c for c in codes if len(c) == 6 and c.isdigit())


def _retry(fn, tries: int = 3, delay: float = 0.25):
    last = None
    for i in range(tries):
        try:
            r = fn()
            if r:
                return r
            last = r
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(delay * (i + 1))
    return last if not isinstance(last, Exception) else None


def fetch_daily_rows(
    days: Iterable[str], *, codes: list[str] | None = None,
    workers: int = 4, root: str | Path | None = None,
) -> dict[str, list[dict]]:
    """从 opentdx 拉 ``days`` 的 unadjusted 日线（同时取 QFQ 以反推 pre_close）。

    返回 ``{day: [bar rows for md.bar]}``；只返回请求的 days。每条取数用 30 根窗口，
    保证窗口里有前一交易日（pre_close 推导与复权因子需要）。
    """
    from opentdx import ADJUST, PERIOD

    from kagent.data.gateway import get_pool

    root = _root(root)
    want = {str(d)[:10] for d in days}
    if codes is None:
        codes = list_universe_codes(root)
    pool = get_pool("canonical-ingest", size=max(1, int(workers)))
    run_id = _run_id()
    out: dict[str, dict[str, dict]] = {d: {} for d in want}

    def _one(code: str):
        mk = _market_enum(code)
        nq = _retry(lambda: pool.stock_kline(mk, code, PERIOD.DAILY, start=0, count=30,
                                             adjust=ADJUST.NONE))
        qq = _retry(lambda: pool.stock_kline(mk, code, PERIOD.DAILY, start=0, count=30,
                                             adjust=ADJUST.QFQ))
        if not nq:
            return []
        nd = {str(b.get("datetime"))[:10]: b for b in nq if b.get("datetime") is not None}
        qd = {str(b.get("datetime"))[:10]: b for b in (qq or []) if b.get("datetime") is not None}
        dates = sorted(nd)
        result = []
        for i, d in enumerate(dates):
            if d not in want or i == 0:
                continue
            prev_d = dates[i - 1]
            raw, raw_prev = nd[d], nd[prev_d]
            try:
                c = float(raw.get("close") or 0)
                if c <= 0:
                    continue
                pre = float(raw_prev.get("close") or 0)
                # 复权因子 f = qfq_close / raw_close；pre_close = (f_prev/f_cur) * prev_close
                if qd.get(d) and qd.get(prev_d):
                    fc = float(qd[d].get("close") or 0) / c
                    fp = float(qd[prev_d].get("close") or 0) / float(raw_prev.get("close") or 0)
                    if fc > 0 and fp > 0:
                        pre = (fp / fc) * float(raw_prev.get("close") or 0)
                pre = round(pre, 6)
                inst = _instrument(code)
                market_key = inst.rsplit(".", 1)[0]
                dd = date.fromisoformat(d)
                turnover = raw.get("turnover")
                float_shares = raw.get("float_shares")
                row = {
                    "instrument_id": inst, "market_key": market_key,
                    "bar_time": datetime(dd.year, dd.month, dd.day),
                    "freq": "1d", "adjust_type": "none",
                    "open": Decimal(str(round(float(raw.get("open") or 0), 6))),
                    "high": Decimal(str(round(float(raw.get("high") or 0), 6))),
                    "low": Decimal(str(round(float(raw.get("low") or 0), 6))),
                    "close": Decimal(str(round(c, 6))),
                    "pre_close": Decimal(str(pre)),
                    "volume": round(float(raw.get("vol") or 0)),
                    "amount": Decimal(str(round(float(raw.get("amount") or 0), 4))),
                    "turnover_pct": float(turnover) if isinstance(turnover, (int, float)) else None,
                    "float_shares": int(float_shares) if isinstance(float_shares, (int, float)) and float_shares > 0 else None,
                    "up_count": None, "down_count": None, "bar_count": 1,
                    "is_complete": True, "ohlc_quality": "OHLC",
                    "source_protocol": "quotation.K_Line", "quality": "OK",
                    "extra": json.dumps({"ingested_by": "kagent.canonical_ingest",
                                         "run_id": run_id, "adjust": "none",
                                         "pre_close_from_qfq_ratio": True},
                                        ensure_ascii=False),
                    "trade_date": dd, "year": dd.year,
                }
                result.append((d, inst, row))
            except (TypeError, ValueError):
                continue
        return result

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        for items in ex.map(_one, codes):
            for d, inst, row in items:
                out[d][inst] = row
    return {d: list(rows.values()) for d, rows in out.items()}


def _update_trading_day(root: Path, days: Iterable[str], run_id: str) -> int:
    p = root / "ref" / "trading_day" / "data_0.parquet"
    if not p.exists():
        return 0
    t = pq.read_table(p)
    schema = t.schema
    old = t.to_pylist()
    have = {(str(r.get("market_key")), str(r.get("trade_date"))[:10]) for r in old}
    added = 0
    obs = _now()
    for d in sorted({str(x)[:10] for x in days}):
        for mk in ("CN.SH", "CN.SZ", "CN.BJ"):
            if (mk, d) in have:
                continue
            old.append({
                "market_key": mk, "trade_date": date.fromisoformat(d),
                "is_open": True, "is_half_day": False, "session_count": 2,
                "calendar_source": "KAGENT_INGEST", "source_protocol": "quotation.K_Line",
                "confidence": "HIGH", "observed_at": obs,
                "ingest_run_id": run_id, "extra": "{}",
                "notes": "Kagent canonical ingestion",
            })
            added += 1
    if added:
        _atomic_write(pa.Table.from_pylist(old, schema=schema), p)
    return added


def _append_ingest_run(root: Path, day: str, rows: int, run_id: str, started: datetime,
                       target: str, ok: bool = True, note: str = "") -> None:
    rel = root / "ops" / "ingest_run" / "dataset=quotation.K_Line"
    files = sorted(rel.glob("*.parquet"))
    if not files:
        return
    try:
        t = pq.read_table(files[0])
        schema = t.schema
        old = t.to_pylist()
        now = _now()
        old.append({
            "run_id": run_id, "source_protocol": "quotation.K_Line",
            "job_name": f"kagent.canonical_ingest:{day}:{target}", "status": "SUCCESS" if ok else "FAILED",
            "started_at": started, "finished_at": now, "watermark_at": None,
            "rows_read": rows, "rows_written": rows, "rows_rejected": 0,
            "content_sha256": None, "params": json.dumps({"day": day, "target": target}, ensure_ascii=False),
            "target_tables": [target], "schema_version": "kagent-1",
            "code_version": "canonical_ingest", "host": None, "error_code": None,
            "error_message": None if ok else note, "notes": note or None, "extra": "{}",
        })
        _atomic_write(pa.Table.from_pylist(old, schema=schema), files[0])
    except Exception as exc:  # noqa: BLE001 - 审计日志失败不影响数据写入
        log.info("[ingest] append ingest_run failed: %s", exc)


def ingest_daily(days: Iterable[str], *, rows_by_day: dict[str, list[dict]] | None = None,
                 codes: list[str] | None = None, workers: int = 4,
                 root: str | Path | None = None) -> dict:
    """把 ``days`` 的 unadjusted 日线写入 canonical ``md.bar``（按年分区附加文件）。"""
    root = _root(root)
    days = sorted({str(d)[:10] for d in days})
    started = _now()
    run_id = _run_id()
    if rows_by_day is None:
        rows_by_day = fetch_daily_rows(days, codes=codes, workers=workers, root=root)
    bar_schema = _schema(root, "md/bar/year=*/data_0.parquet")
    written: dict[str, int] = {}
    for day in days:
        rows = rows_by_day.get(day) or []
        if not rows:
            continue
        # 保证 schema 列顺序/类型；按年放单独文件，不覆盖原 data_0.parquet。
        year = day[:4]
        dest = root / "md" / "bar" / f"year={year}" / f"data_ingest_{day.replace('-', '')}.parquet"
        table = pa.Table.from_pylist(rows, schema=bar_schema)
        _atomic_write(table, dest)
        written[day] = len(rows)
        _append_ingest_run(root, day, len(rows), run_id, started, "md.bar", True, "kagent daily ingestion")
    added = _update_trading_day(root, [d for d, n in written.items() if n], run_id)
    _refresh()
    return {"days": written, "trading_day_rows_added": added, "run_id": run_id}


def ingest_day(day: str, *, minutes: str = "legacy", daily: bool = True,
               root: str | Path | None = None, workers: int = 4) -> dict:
    """一键补一天：minutes=legacy/gateway/none；daily=True 拉 unadjusted 日线。"""
    day = str(day)[:10]
    out: dict[str, Any] = {"day": day}
    if minutes == "legacy":
        out["minutes"] = ingest_minutes_legacy(day, root=root)
    elif minutes == "gateway":
        out["minutes"] = fetch_minutes_day(day, workers=workers, root=root)
    if daily:
        out["daily"] = ingest_daily([day], workers=workers, root=root)
    return out


__all__ = [
    "fetch_daily_rows", "fetch_minutes_day", "ingest_daily", "ingest_day",
    "ingest_minutes_frame", "ingest_minutes_legacy", "list_universe_codes",
]
