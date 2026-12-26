"""只读数据源能力审计（warehouse + 可选 live opentdx）。

用法：
    python scripts/audit_data_capabilities.py                # 只审计本地仓库，不联网
    python scripts/audit_data_capabilities.py --live         # 追加 opentdx 小样本探针
    python scripts/audit_data_capabilities.py --json         # 输出 JSON

本脚本只读：不写缓存、不落盘、不调用 LLM。缺表 / 缺列会显式写成 missing 或空，
不会用 0 / 默认值 / 虚构字段冒充可用能力。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

# 每个数据集优先用作覆盖范围的日期列（按真实 schema，不靠猜）。
_DATE_COLUMNS = (
    "trade_date", "ex_date", "quote_at", "observed_at", "snapshot_at",
    "updated_date", "session_date", "committed_at", "started_at", "finished_at",
)
_DEPTH_COLUMNS = [
    f"{side}{i}_{kind}"
    for side in ("bid", "ask")
    for i in range(1, 6)
    for kind in ("price", "volume")
]


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> list[Any]:
    return list(con.execute(sql).fetchone())


def _warehouse_tables(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for category in ("md", "fund", "ops", "ref", "web"):
        folder = root / category
        if not folder.is_dir():
            continue
        for table in sorted(folder.iterdir()):
            if table.is_dir() and any(table.rglob("*.parquet")):
                out[f"{category}.{table.name}"] = table
    return out


def _date_range(con: duckdb.DuckDBPyConnection, glob: str, columns: list[str]) -> dict[str, Any]:
    col = next((c for c in _DATE_COLUMNS if c in columns), None)
    if col is None:
        return {"date_column": None, "date_min": None, "date_max": None}
    lo, hi = con.execute(
        f"select min({_quote_ident(col)}), max({_quote_ident(col)}) "
        f"from read_parquet({_sql_string(glob)})"
    ).fetchone()
    return {"date_column": col, "date_min": lo, "date_max": hi}


def audit_warehouse(root: Path) -> dict[str, Any]:
    con = duckdb.connect()
    tables: dict[str, Any] = {}
    for name, folder in _warehouse_tables(root).items():
        glob = (folder / "**" / "*.parquet").as_posix()
        columns = [r[0] for r in con.execute(
            f"describe select * from read_parquet({_sql_string(glob)})"
        ).fetchall()]
        n = con.execute(f"select count(*) from read_parquet({_sql_string(glob)})").fetchone()[0]
        info: dict[str, Any] = {
            "files": len(list(folder.rglob("*.parquet"))),
            "bytes": sum(p.stat().st_size for p in folder.rglob("*.parquet")),
            "rows": n,
            "columns": len(columns),
            **_date_range(con, glob, columns),
        }
        if "instrument_id" in columns:
            info["instruments"] = con.execute(
                f"select count(distinct instrument_id) from read_parquet({_sql_string(glob)})"
            ).fetchone()[0]
        tables[name] = info

    schema_dir = root / "_schema"
    schema = {p.stem for p in schema_dir.glob("*.parquet")} if schema_dir.is_dir() else set()
    schema_only = sorted(schema - set(tables))

    def parquet(name: str) -> str | None:
        folder = _warehouse_tables(root).get(name)
        return (folder / "**" / "*.parquet").as_posix() if folder else None

    profiles: dict[str, Any] = {}
    p = parquet("md.bar")
    if p:
        profiles["md.bar"] = {
            "freq": con.execute(f"select freq, count(*) from read_parquet({_sql_string(p)}) group by 1").fetchall(),
            "adjust_type": con.execute(f"select adjust_type, count(*) from read_parquet({_sql_string(p)}) group by 1").fetchall(),
            "quality": con.execute(f"select quality, is_complete, ohlc_quality, count(*) from read_parquet({_sql_string(p)}) group by all").fetchall(),
            "zero_volume_rows": con.execute(f"select count(*) from read_parquet({_sql_string(p)}) where volume=0").fetchone()[0],
        }
    p = parquet("md.intraday_minute")
    if p:
        profiles["md.intraday_minute"] = {
            "quality_days": con.execute(
                f"select quality, count(distinct trade_date), min(trade_date), max(trade_date), count(*) "
                f"from read_parquet({_sql_string(p)}) group by 1 order by 1"
            ).fetchall(),
            "time_inferred": con.execute(
                f"select time_inferred, count(*) from read_parquet({_sql_string(p)}) group by 1"
            ).fetchall(),
            "volume_unit": con.execute(
                f"select volume_unit, volume_multiplier, count(*) from read_parquet({_sql_string(p)}) group by 1,2"
            ).fetchall(),
            "minute_range_latest": con.execute(
                f"select min(minute_at), max(minute_at) from read_parquet({_sql_string(p)}) "
                f"where trade_date=(select max(trade_date) from read_parquet({_sql_string(p)}))"
            ).fetchone(),
        }
    p = parquet("md.quote_snapshot")
    if p:
        cols = ", ".join(f"count({_quote_ident(c)})" for c in _DEPTH_COLUMNS)
        levels = con.execute(f"select {cols} from read_parquet({_sql_string(p)})").fetchone()
        profiles["md.quote_snapshot"] = {
            "non_null_depth_levels": {c: int(n) for c, n in zip(_DEPTH_COLUMNS, levels) if n},
            "pe_ttm_non_null": con.execute(
                f"select count(pe_ttm) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
            "float_shares_non_null": con.execute(
                f"select count(float_shares) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
            "industry_code_non_null": con.execute(
                f"select count(industry_code) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
        }
    p = parquet("md.trade_tick")
    if p:
        profiles["md.trade_tick"] = {
            "side": con.execute(
                f"select side, count(*) from read_parquet({_sql_string(p)}) group by 1 order by 2 desc"
            ).fetchall(),
            "instruments": con.execute(
                f"select count(distinct instrument_id) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
            "dates": con.execute(
                f"select count(distinct trade_date) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
        }
    p = parquet("fund.company_finance")
    if p:
        cols = [c[0] for c in con.execute(f"describe select * from read_parquet({_sql_string(p)})").fetchall()]
        profiles["fund.company_finance"] = {
            "instruments": con.execute(
                f"select count(distinct instrument_id) from read_parquet({_sql_string(p)})"
            ).fetchone()[0],
            "updated_dates": con.execute(
                f"select min(updated_date), max(updated_date), count(distinct updated_date) "
                f"from read_parquet({_sql_string(p)})"
            ).fetchone(),
            "has_report_period_column": any(
                "period" in c.lower() or "report" in c.lower() for c in cols
            ),
            "columns": cols,
        }
    p = parquet("fund.corporate_action")
    if p:
        profiles["fund.corporate_action"] = {
            "ex_date_range": con.execute(
                f"select min(ex_date), max(ex_date), count(*) from read_parquet({_sql_string(p)})"
            ).fetchone(),
            "action_categories": con.execute(
                f"select action_category, any_value(action_name), count(*) from read_parquet({_sql_string(p)}) "
                f"group by 1 order by 3 desc"
            ).fetchall(),
        }
    p = parquet("ref.instrument")
    if p:
        profiles["ref.instrument"] = {
            "instrument_kind": con.execute(
                f"select instrument_kind, kind_source, kind_confidence, count(*) "
                f"from read_parquet({_sql_string(p)}) group by 1,2,3"
            ).fetchall(),
        }

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "root": str(root),
        "schema_datasets": len(schema),
        "actual_datasets": len(tables),
        "schema_only": schema_only,
        "tables": tables,
        "profiles": profiles,
    }


def audit_live(code: str = "600519") -> dict[str, Any]:
    """小样本实盘探针：只判断字段是否存在，不做行情结论。"""
    from kagent.data.health import health_check
    from kagent.data.normalize import norm_capital_flow
    from opentdx import MARKET
    from opentdx_protocol.bitmap import PresetField
    from kagent.data.gateway import new_tdx_client

    h = health_check()
    out: dict[str, Any] = {"health": {
        "source": h.source, "live_healthy": h.live_healthy,
        "latency_ms": h.latency_ms, "error": h.error,
    }}
    if not h.live_healthy:
        return out
    stock = (MARKET.SH if code.startswith(("6", "5")) else MARKET.SZ, code)
    with new_tdx_client() as client:
        info = client.stock_symbol_info(*stock)
        q = client.stock_quotes_fields([stock])[0]
        depth = client.stock_quotes_fields([stock], fields=PresetField.HANDICAP)[0]
        k = client.stock_kline(stock[0], stock[1], __import__("opentdx").PERIOD.DAILY, count=5)
        tick = client.stock_tick_chart(stock[0], stock[1])
        auction = client.stock_auction(stock[0], stock[1])
        flow = client.stock_capital_flow(stock[0], stock[1]) or {}
        txn = client.stock_transaction(stock[0], stock[1], count=10)
        out["sample"] = code
        out["fields"] = {
            "symbol_info": list(info.keys()),
            "quote": list(q.keys()),
            "handle": list(depth.keys()),
            "capital_flow": list(flow.keys()),
            "normalized_capital_flow": {
                k2: v for k2, v in norm_capital_flow(flow).model_dump().items() if v is not None
            },
            "kline": list(k[0].keys()) if k else [],
            "tick": list(tick[0].keys()) if tick else [],
            "auction": list((auction.get("items") or [{}])[0].keys()),
            "transaction": list(txn[0].keys()) if txn else [],
        }
        items = auction.get("items") or []
        out["counts"] = {
            "kline": len(k), "tick": len(tick), "auction_items": len(items),
            "auction_negative_unmatched": sum(1 for x in items if (x.get("unmatched") or 0) < 0),
            "transaction": len(txn),
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true", help="追加 opentdx 小样本探针（联网）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--code", default="600519", help="live 探针的股票代码")
    args = ap.parse_args()

    from kagent.data.catalog import warehouse_root

    root = warehouse_root()
    if root is None:
        print("warehouse root not found", file=sys.stderr)
        return 2
    report: dict[str, Any] = {"warehouse": audit_warehouse(root)}
    if args.live:
        report["live"] = audit_live(args.code)
    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    else:
        w = report["warehouse"]
        lines = [f"warehouse: {w['root']}",
                 f"actual datasets: {w['actual_datasets']} / schema: {w['schema_datasets']}",
                 f"schema-only: {len(w['schema_only'])}"]
        for name, info in w["tables"].items():
            lines.append(
                f"  {name:28} rows={info['rows']:>12,} inst={info.get('instruments', '-'):>6} "
                f"range={info.get('date_min')}..{info.get('date_max')}"
            )
        if "live" in report:
            lines.append(f"live: {report['live'].get('health')}")
        text = "\n".join(lines)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
