"""canonical 仓库的日常 ingestion。

数据源仍是同一套 TDX 协议：日线/分钟经 gateway（opentdx 会话池）读取；分钟历史
回填可直接从旧 ``data/intraday/{day}.parquet`` 转写。写入的是迁入的 canonical
Parquet 仓库：

- ``md/intraday_minute/trade_date=YYYY-MM-DD/data_0.parquet``（+ ``_meta``）
- ``md/bar/year=YYYY/data_ingest_YYYYMMDD.parquet``（unadjusted；pre_close 由
  opentdx QFQ/NONE 两条日线的复权因子反推，保证 catalog 读取时 qfq 链正确）
- ``ref/trading_day/data_0.parquet``（补新交易日，is_open=true）
- ``ref/trading_session/data_0.parquet``（补新交易日的上午/下午时段）
- ``ops/ingest_run/dataset=quotation.K_Line``（追加一条运行记录）

幂等：同一天重跑覆盖当天的 ``data_ingest_*`` / ``trade_date=`` 分区文件；
不重写既有历史文件。所有写先落 ``.tmp`` 再原子替换；失败不污染 canonical。
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
import uuid
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as clock_time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from kagent.data._paths import data_root, intraday_dir
from kagent.data.warehouse_schema import WAREHOUSE_COLUMNS

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- helpers

def _root(root: str | Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    from kagent.data import catalog as tv

    r = tv.warehouse_root()
    if r is None:
        raise FileNotFoundError("未找到 canonical 仓库（data/warehouse/2026_12_parquet）")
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
        from kagent.data import catalog as tv

        refresh = getattr(tv, "refresh", None)
        if callable(refresh):
            refresh()
    except Exception as exc:  # noqa: BLE001
        log.debug("[ingest] refresh catalog failed: %s", exc)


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
        except (TypeError, ValueError, ArithmeticError):
            # 上游偶发非法数值（如空串/无法转换的 Decimal）不能让整日 1.7M 行
            # 分钟线全部写入失败（2026-12-17 实盘触发 InvalidOperation）。
            out.append(None)
    return pa.array(out, type=pa.decimal128(precision, scale))


def _market_enum(code: str):
    from kagent.data.enums import MARKET

    if code.startswith(("4", "8", "92")):
        return MARKET.BJ
    if code.startswith(("6", "90", "5")):
        return MARKET.SH
    return MARKET.SZ


def _instrument(code: str) -> str:
    if code.startswith(("4", "8", "92")):
        return f"CN.BJ.{code}"
    if code.startswith(("6", "90", "5")):
        return f"CN.SH.{code}"
    return f"CN.SZ.{code}"


def _schema(root: Path, rel: str) -> pa.Schema:
    files = sorted(root.glob(rel))
    if files:
        return pq.read_schema(files[0])
    # 空库启动：canonical 的列定义以迁入的 warehouse_schema 为准。
    # 第一批数据写入前没有 parquet 样本，不能因此拒绝落库。
    dataset = _REL_DATASETS.get(rel)
    if dataset:
        return _empty_table(dataset).schema
    raise FileNotFoundError(f"找不到 canonical schema 样本：{root / rel}")


# canonical 读视图之外、Kagent 自己维护的审计/自描述表。
# 类型必须与现有仓库的 parquet 对齐（见 data/warehouse 的实际 schema）。
_AUX_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "md.intraday_minute_meta": [
        ("instrument_id", "VARCHAR"), ("market_key", "VARCHAR"),
        ("trade_date", "DATE"), ("source_protocol", "VARCHAR"),
        ("raw_id", "VARCHAR"), ("run_id", "VARCHAR"), ("batch_id", "VARCHAR"),
        ("minute_template", "VARCHAR"), ("volume_raw_unit", "VARCHAR"),
        ("first_avg_increment_raw", "BIGINT"), ("pre_close", "DOUBLE"),
        ("pre_close_source", "VARCHAR"),
    ],
    "ops.ingest_run": [
        ("run_id", "VARCHAR"), ("source_protocol", "VARCHAR"),
        ("job_name", "VARCHAR"), ("status", "VARCHAR"),
        ("started_at", "TIMESTAMP"), ("finished_at", "TIMESTAMP"),
        ("watermark_at", "TIMESTAMP"), ("rows_read", "BIGINT"),
        ("rows_written", "BIGINT"), ("rows_rejected", "BIGINT"),
        ("content_sha256", "VARCHAR"), ("params", "JSON"),
        ("target_tables", "VARCHAR[]"), ("schema_version", "VARCHAR"),
        ("code_version", "VARCHAR"), ("host", "VARCHAR"),
        ("error_code", "VARCHAR"), ("error_message", "VARCHAR"),
        ("notes", "VARCHAR"), ("extra", "JSON"),
    ],
    "ref.trading_session": [
        ("market_key", "VARCHAR"), ("session_date", "DATE"),
        ("session_set", "VARCHAR"), ("session_no", "SMALLINT"),
        ("session_name", "VARCHAR"), ("start_time", "TIME"),
        ("end_time", "TIME"), ("is_tradable", "BOOLEAN"),
        ("is_primary", "BOOLEAN"), ("source_protocol", "VARCHAR"),
        ("confidence", "VARCHAR"), ("observed_at", "TIMESTAMP"),
        ("ingest_run_id", "VARCHAR"), ("extra", "JSON"), ("notes", "VARCHAR"),
    ],
}


_REL_DATASETS = {
    "md/bar/year=*/data_0.parquet": "md.bar",
    "md/intraday_minute/trade_date=*/data_0.parquet": "md.intraday_minute",
    "md/intraday_minute_meta/trade_date=*/data_0.parquet": "md.intraday_minute_meta",
    "ref/trading_day/data_0.parquet": "ref.trading_day",
    "ops/ingest_run/dataset=quotation.K_Line/data_0.parquet": "ops.ingest_run",
}


def _warehouse_columns(dataset: str) -> list[tuple[str, str]]:
    if dataset in WAREHOUSE_COLUMNS:
        cols = WAREHOUSE_COLUMNS[dataset]
        # warehouse_schema 是语义列集合；实际 parquet 的物理列顺序与它不同。
        # ingest_minutes_frame 用 pa.Table.from_arrays 按位置挂列，必须用实际顺序。
        if dataset == "md.intraday_minute":
            by_name = dict(cols)
            order = [
                "instrument_id", "market_key", "point_index", "minute_at",
                "time_inferred", "last_price", "avg_price", "volume",
                "volume_unit", "volume_multiplier", "amount", "source_protocol",
                "batch_id", "observed_at", "quality", "trade_date",
            ]
            return [(name, by_name[name]) for name in order]
        return cols
    return _AUX_COLUMNS[dataset]


def _empty_table(dataset: str) -> pa.Table:
    """用 warehouse_schema 生成该数据集的带类型零行 Arrow 表。"""
    import duckdb

    select = ", ".join(
        f'CAST(NULL AS {typ}) AS "{name}"' for name, typ in _warehouse_columns(dataset)
    )
    return duckdb.sql(f"SELECT {select} WHERE FALSE").to_arrow_table()


def ensure_warehouse(root: str | Path | None = None) -> Path:
    """确保空 canonical 仓库具备最小结构；幂等，不写行情、不联网。

    空库时 ``_schema`` 可从 ``warehouse_schema`` 取列定义；但 ``ref.trading_day``
    的增量更新需要文件已存在，所以先放一张零行的基础表。
    """
    r = Path(root) if root is not None else _root()
    for sub in ("md", "ref", "ops"):
        (r / sub).mkdir(parents=True, exist_ok=True)
    p = r / "ref" / "trading_day" / "data_0.parquet"
    if not p.exists():
        _atomic_write(_empty_table("ref.trading_day"), p)
    return r


# ---------------------------------------------------------------- minutes

def _minute_slot_map() -> dict[str, int]:
    def label(i: int) -> str:
        # 0..239 → 09:30–11:30 / 13:00–15:00；与 scanner_core.bars.index_to_label 同口径。
        base = 9 * 60 + 30 + i if i < 120 else 13 * 60 + (i - 120)
        return f"{base // 60:02d}:{base % 60:02d}"

    return {label(i): i for i in range(240)}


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
    # pandas 3 的 infer_string 把字符串列放成 ArrowStringArray；对 slice/boolean
    # take 后的 ArrowStringArray 迭代，在部分分区会触发 StringScalar.as_py()
    # 的 UnicodeDecodeError（10-15 实盘多次触发）。symbol 全程用 Python list，
    # 不走 pandas 的字符串 dtype，坏值报告也就能正常打印。
    symbol = [str(x).upper() for x in df["symbol_key"].tolist()]
    bad = sorted({s for s in symbol if not re.fullmatch(r"(SH|SZ|BJ)\.\d{6}", s)})
    if bad:
        raise ValueError(f"{day} symbol_key 格式异常：{bad[:5]}")
    times = df["time"].map(lambda x: x.strftime("%H:%M") if hasattr(x, "strftime") else str(x)[:5])
    slots = times.map(_minute_slot_map())
    ok = slots.notna()
    if not ok.any():
        raise ValueError(f"{day} 没有有效分钟时间")
    ok_list = ok.tolist()
    df = df[ok].reset_index(drop=True)
    times = times[ok].reset_index(drop=True)
    slots = slots[ok].astype("int32").to_numpy()
    symbol = [s for s, keep in zip(symbol, ok_list) if keep]
    df = df.reset_index(drop=True)
    n = len(df)
    inst_ids = ["CN." + s for s in symbol]
    market_keys = ["CN." + s.split(".")[0] for s in symbol]
    trade_date = date.fromisoformat(day)
    minute_at = pd.to_datetime(day + " " + times.astype(str))
    observed = _now()
    minute_schema = _schema(root, "md/intraday_minute/trade_date=*/data_0.parquet")
    table = pa.Table.from_arrays(
        [
            pa.array(inst_ids, type=pa.string()),
            pa.array(market_keys, type=pa.string()),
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
    for inst in sorted(set(inst_ids)):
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
    return {"day": day, "rows": n, "symbols": len(set(symbol)), "path": str(dest),
            "run_id": run_id, "batch_id": batch_id}


def has_minutes_day(day: str, root: str | Path | None = None) -> bool:
    """该日 canonical 分钟分区是否已有数据（空文件不算）。"""
    p = _root(root) / "md" / "intraday_minute" / f"trade_date={str(day)[:10]}" / "data_0.parquet"
    if not p.is_file():
        return False
    try:
        return pq.read_metadata(p).num_rows > 0
    except Exception:  # noqa: BLE001 - 坏文件视为没有，交给 ingestion 重写
        return False


def merge_minutes_frame(day: str, df, *, root: str | Path | None = None,
                        run_id: str | None = None, batch_id: str | None = None) -> dict:
    """把新抓到的部分标的（如 ETF）合并进已有当天分区，保留其余标的。

    普通 ``ingest_minutes_frame`` 是整日覆盖；只补 ETF 时若直接调用会把当天
    已有 A 股分钟线一起抹掉。这里先读旧分区、剔除本次要替换的 symbol_key，
    再和新的行合并写回。没有旧分区时等价于普通写入；整段写入仍是原子的。
    """
    import pandas as pd

    root = _root(root)
    day = str(day)[:10]
    dest = root / "md" / "intraday_minute" / f"trade_date={day}" / "data_0.parquet"
    new = df.copy()
    if dest.is_file() and len(new):
        try:
            old_t = pq.read_table(
                dest, columns=["instrument_id", "minute_at", "last_price", "avg_price", "volume"]
            )
            # 不经过 pandas 的 datetime64.dt.strftime：pandas 3 + numpy 2 在部分
            # 分区会抛 OverflowError / SystemError（11-26 实盘触发）。直接走
            # pyarrow 的 to_pylist 格式化，稳定且可读。
            n_old = old_t.num_rows
            if n_old:
                old = pd.DataFrame({
                    "symbol_key": [str(x)[3:] for x in old_t["instrument_id"].to_pylist()],
                    "time": [x.strftime("%H:%M") if hasattr(x, "strftime") else str(x)[11:16]
                             for x in old_t["minute_at"].to_pylist()],
                    "price": [float(x) for x in old_t["last_price"].to_pylist()],
                    "vol": [float(x or 0) for x in old_t["volume"].to_pylist()],
                    "avg": [float(x) for x in old_t["avg_price"].to_pylist()],
                })
                new_keys = {str(x).upper() for x in new["symbol_key"].astype(object).tolist()}
                old = old[[str(x).upper() not in new_keys for x in old["symbol_key"].tolist()]]
                if len(old):
                    new = pd.concat([old, new], ignore_index=True)
        except Exception as exc:
            raise RuntimeError(f"{day} 合并已有分钟分区失败：{exc}") from exc
    return ingest_minutes_frame(day, new, root=root, run_id=run_id, batch_id=batch_id)


def ingest_minutes_legacy(day: str, *, root: str | Path | None = None,
                          legacy_dir: str | Path | None = None) -> dict:
    """把旧 ``data/intraday/{day}.parquet`` 转写进 canonical（12-21..23 回填用）。"""
    src = (Path(legacy_dir) if legacy_dir else intraday_dir()) / f"{day}.parquet"
    if not src.exists():
        raise FileNotFoundError(src)
    tbl = pq.read_table(src, columns=["symbol_key", "time", "price", "vol", "avg"])
    df = tbl.to_pandas()
    out = ingest_minutes_frame(day, df, root=root)
    out["source"] = f"legacy:{src}"
    return out


def fetch_minutes_day(day: str, codes: list[str] | None = None, *,
                      workers: int = 4, root: str | Path | None = None,
                      merge: bool = False) -> dict:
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
    out = (merge_minutes_frame if merge else ingest_minutes_frame)(day, df, root=root)
    out["source"] = "gateway:stock_tick_chart"
    return out


def discover_etf_codes() -> list[str]:
    """从 TDX 的 ETF 板块取当前 ETF 代码表（用于补 ETF 分钟/日线，不依赖搜索快照）。"""
    try:
        from kagent.data.gateway import get_pool
        from kagent.data.enums import CATEGORY

        rows = get_pool("universe-discovery", size=1).stock_board_members(CATEGORY.ETF) or []
        return sorted({
            str(r.get("code") or "").strip()
            for r in rows
            if len(str(r.get("code") or "").strip()) == 6
            and str(r.get("code") or "").strip().isdigit()
        })
    except Exception as exc:  # noqa: BLE001 - 发现失败不拖垮 A 股落库；下次自动重试
        log.warning("[ingest] 发现 ETF 代码表失败：%s", exc)
        return []


# ---------------------------------------------------------------- daily

def list_universe_codes(root: str | Path | None = None) -> list[str]:
    """当前应覆盖的 A 股代码：canonical v_bars ∪ 旧 data/history ∪ 市场快照缓存。"""
    root = _root(root)
    codes: set[str] = set()
    try:
        from kagent.data import catalog as tv

        svc = tv.get_data_service()
        for r in svc._query("SELECT DISTINCT instrument_id FROM v_bars"):
            codes.add(str(r["instrument_id"]).rsplit(".", 1)[-1])
    except Exception as exc:  # noqa: BLE001
        log.info("[ingest] list_universe canonical failed: %s", exc)
    try:
        for p in (data_root() / "history" / "kline").glob("*.jsonl"):
            codes.add(p.stem)
        snap = data_root() / "cache" / "live" / "market_snapshot.json"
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

    返回 ``{day: [bar rows for md.bar]}``；只返回请求的 days。窗口至少覆盖请求的
    交易日数 + 5（上限 800），保证首个请求日也有前一交易日可供 pre_close 推导。
    """
    from kagent.data.gateway import get_pool
    from kagent.data.enums import ADJUST, PERIOD

    root = _root(root)
    want = {str(d)[:10] for d in days}
    bar_count = min(800, max(30, len(want) + 5))
    if codes is None:
        codes = list_universe_codes(root)
    pool = get_pool("canonical-ingest", size=max(1, int(workers)))
    run_id = _run_id()
    out: dict[str, dict[str, dict]] = {d: {} for d in want}

    def _one(code: str):
        mk = _market_enum(code)
        nq = _retry(lambda: pool.stock_kline(mk, code, PERIOD.DAILY, start=0, count=bar_count,
                                             adjust=ADJUST.NONE))
        qq = _retry(lambda: pool.stock_kline(mk, code, PERIOD.DAILY, start=0, count=bar_count,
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
        t = _empty_table("ref.trading_day")
    else:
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


def _update_trading_session(root: Path, days: Iterable[str], run_id: str) -> int:
    """补新交易日的 A 股连续交易时段（上午 09:30–11:30 / 下午 13:00–15:00）。

    ``warehouse_views.sql`` 的 3m/10m/15m/30m/60m 派生周期要与
    ``ref.trading_session`` 做 INNER JOIN；只更新 ``ref.trading_day`` 会让
    新交易日的派生 K 线静默为空，所以两者必须一起推进。
    """
    p = root / "ref" / "trading_session" / "data_0.parquet"
    if p.exists():
        t = pq.read_table(p)
        schema = t.schema
        old = t.to_pylist()
    else:
        t = _empty_table("ref.trading_session")
        schema = t.schema
        old = []
    have = {
        (str(r.get("market_key")), str(r.get("session_date"))[:10],
         str(r.get("session_set")), int(r.get("session_no") or 0))
        for r in old
    }
    templates: dict[tuple[str, str, int], dict[str, Any]] = {}
    for r in old:
        key = (str(r.get("market_key")), str(r.get("session_set")), int(r.get("session_no") or 0))
        templates.setdefault(key, r)
    templates_by_no = {
        int(r.get("session_no")): r for r in old
        if r.get("session_set") == "CN_A" and r.get("market_key") == "CN.SH"
    }
    defaults = {
        1: ("上午", clock_time(9, 30), clock_time(11, 30)),
        2: ("下午", clock_time(13, 0), clock_time(15, 0)),
    }
    obs = _now()
    added = 0
    for d in sorted({str(x)[:10] for x in days}):
        dd = date.fromisoformat(d)
        for mk in ("CN.SH", "CN.SZ", "CN.BJ"):
            for no, (name, start, end) in defaults.items():
                key = (mk, d, "CN_A", no)
                if key in have:
                    continue
                base = dict(templates.get((mk, "CN_A", no)) or templates_by_no.get(no) or {})
                base.update({
                    "market_key": mk, "session_date": dd, "session_set": "CN_A",
                    "session_no": no, "session_name": base.get("session_name") or name,
                    "start_time": base.get("start_time") or start,
                    "end_time": base.get("end_time") or end,
                    "is_tradable": True, "is_primary": True,
                    "source_protocol": "quotation.K_Line", "confidence": "HIGH",
                    "observed_at": obs, "ingest_run_id": run_id,
                    "extra": "{}", "notes": "Kagent canonical ingestion",
                })
                old.append(base)
                added += 1
    if added:
        _atomic_write(pa.Table.from_pylist(old, schema=schema), p)
    return added


def sync_trading_sessions(root: str | Path | None = None) -> int:
    """把 ``ref.trading_day`` 已登记的交易日补齐到 ``ref.trading_session``。

    幂等；只在缺行时写文件。用于修复旧仓库（此前只更新 trading_day）以及
    确保非本次进程写入的新交易日也能被派生分钟视图 JOIN 到。
    """
    r = _root(root)
    p = r / "ref" / "trading_day" / "data_0.parquet"
    if not p.exists():
        return 0
    rows = pq.read_table(p, columns=["trade_date", "is_open"]).to_pylist()
    days = sorted({str(row["trade_date"])[:10] for row in rows if row.get("is_open")})
    if not days:
        return 0
    return _update_trading_session(r, days, f"session-sync-{_now():%Y%m%d%H%M%S}")


def _append_ingest_run(root: Path, day: str, rows: int, run_id: str, started: datetime,
                       target: str, ok: bool = True, note: str = "") -> None:
    rel = root / "ops" / "ingest_run" / "dataset=quotation.K_Line"
    files = sorted(rel.glob("*.parquet"))
    target_path = files[0] if files else rel / "data_0.parquet"
    try:
        t = pq.read_table(files[0]) if files else _empty_table("ops.ingest_run")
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
        _atomic_write(pa.Table.from_pylist(old, schema=schema), target_path)
    except Exception as exc:  # noqa: BLE001 - 审计日志失败不影响数据写入
        log.info("[ingest] append ingest_run failed: %s", exc)


def ingest_daily(days: Iterable[str], *, rows_by_day: dict[str, list[dict]] | None = None,
                 codes: list[str] | None = None, workers: int = 4,
                 root: str | Path | None = None, merge: bool = False) -> dict:
    """把 ``days`` 的 unadjusted 日线写入 canonical ``md.bar``（按年分区附加文件）。

    ``merge=True`` 只用于只补部分标的（如 ETF 回填）：保留该日已有
    ``data_ingest_*`` 文件中本次没取的标的，避免把当天已入库的 A 股日线
    覆盖成只有 ETF。默认 ``False`` 维持整日覆盖语义。
    """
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
        if merge and dest.is_file():
            try:
                old_t = pq.read_table(dest)
                new_ids = {str(r.get("instrument_id")) for r in rows}
                keep = [str(x) not in new_ids for x in old_t["instrument_id"].to_pylist()]
                if any(keep):
                    table = pa.concat_tables([old_t.filter(pa.array(keep)), table])
            except Exception as exc:
                raise RuntimeError(f"{day} 合并已有日线文件失败：{exc}") from exc
        _atomic_write(table, dest)
        written[day] = table.num_rows
        _append_ingest_run(root, day, table.num_rows, run_id, started, "md.bar", True, "kagent daily ingestion")
    days_written = [d for d, n in written.items() if n]
    added = _update_trading_day(root, days_written, run_id)
    sessions_added = _update_trading_session(root, days_written, run_id)
    _refresh()
    return {
        "days": written, "trading_day_rows_added": added,
        "trading_session_rows_added": sessions_added, "run_id": run_id,
    }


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
    "discover_etf_codes", "ensure_warehouse", "fetch_daily_rows", "fetch_minutes_day",
    "has_minutes_day", "ingest_daily", "ingest_day", "ingest_minutes_frame",
    "ingest_minutes_legacy", "list_universe_codes", "merge_minutes_frame",
]
