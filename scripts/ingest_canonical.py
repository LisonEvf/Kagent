"""tdxview canonical 仓库日常 ingestion（2026-12-24）。

收盘后把「当天尚未进入 canonical」的分钟与日线补进迁入的
``data/warehouse/2026_12_parquet``。数据仍来自同一套 TDX 协议（opentdx + gateway）：

- 分钟：canonical 没有该日时，优先从旧 ``data/intraday/{day}.parquet`` 转写
  （历史回填），否则从 gateway 拉 ``stock_tick_chart(query_date=day)``（当天）；
- 日线：canonical 没有该日时，从 gateway 拉 ``stock_kline`` 的 NONE + QFQ 两条
  日线，unadjusted 价格落 ``md.bar``，pre_close 由复权因子反推。

日常用法（收盘后 15:05 之后跑一次）：

    python -m scripts.ingest_canonical --auto
    python -m scripts.ingest_canonical --date 2026-12-24
    python -m scripts.ingest_canonical --days 2026-12-21 2026-12-22 2026-12-23

幂等：已存在 canonical 分钟/日线的日期默认跳过（--force 覆盖当天的 ingested 文件）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _latest_completed_trading_day() -> str:
    from kagent.data.calendar import is_trading_day, prev_trading_day

    today = date.today()
    now = datetime.now().time()
    if is_trading_day(today.isoformat()) and now >= time(15, 5):
        return today.isoformat()
    return str(prev_trading_day(today.isoformat()))


def _canonical_has(day: str, kind: str) -> bool:
    from kagent.data import tdxview_bridge as tv

    try:
        svc = tv.get_data_service()
        if kind == "minutes":
            row = svc._one(
                "SELECT count(*) AS n FROM v_minutes WHERE trade_date = ?", [day]
            ) or {}
        else:
            row = svc._one(
                "SELECT count(*) AS n FROM v_bars WHERE trade_date = ? AND freq = '1d'",
                [day],
            ) or {}
        return int(row.get("n") or 0) > 0
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    ap = argparse.ArgumentParser(description="tdxview canonical 日常 ingestion")
    ap.add_argument("--date", default="", help="单个交易日 YYYY-MM-DD")
    ap.add_argument("--days", nargs="*", default=None, help="多个交易日（补历史）")
    ap.add_argument("--auto", action="store_true", help="自动选最近一个已收盘交易日")
    ap.add_argument("--minutes-from", choices=("auto", "legacy", "gateway", "none"),
                    default="auto", help="分钟来源（auto=旧文件优先，否则 gateway）")
    ap.add_argument("--no-daily", action="store_true", help="只补分钟，不补日线")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--force", action="store_true", help="忽略已存在检查/交易日检查")
    args = ap.parse_args()

    days = list(args.days or [])
    if args.date:
        days.append(args.date)
    if args.auto or not days:
        days.append(_latest_completed_trading_day())
    days = sorted({str(d)[:10] for d in days})

    from kagent.data import canonical_ingest as ci
    from kagent.data.calendar import is_trading_day

    results = []
    for day in days:
        if not args.force and not is_trading_day(day):
            results.append({"day": day, "skipped": "非交易日"})
            continue
        entry: dict = {"day": day}
        # 分钟
        if args.minutes_from != "none":
            if _canonical_has(day, "minutes") and not args.force:
                entry["minutes"] = "already_present"
            else:
                legacy = Path(ROOT) / "data" / "intraday" / f"{day}.parquet"
                src = args.minutes_from
                if src == "auto":
                    src = "legacy" if legacy.exists() else "gateway"
                if src == "legacy" and not legacy.exists():
                    entry["minutes"] = {"error": f"缺少旧分钟文件：{legacy}"}
                elif src == "legacy":
                    entry["minutes"] = ci.ingest_minutes_legacy(day)
                else:
                    entry["minutes"] = ci.fetch_minutes_day(day, workers=args.workers)
        # 日线
        if not args.no_daily:
            if _canonical_has(day, "daily") and not args.force:
                entry["daily"] = "already_present"
            else:
                entry["daily"] = ci.ingest_daily([day], workers=args.workers)
        try:
            from kagent.data import tdxview_bridge as tv

            tv.refresh()
        except Exception as exc:  # noqa: BLE001
            print(f"[ingest] refresh failed: {exc}", file=sys.stderr, flush=True)
        results.append(entry)
        print(json.dumps(entry, ensure_ascii=False, default=str), flush=True)

    print(json.dumps({"done": results}, ensure_ascii=False, default=str), flush=True)


if __name__ == "__main__":
    main()
