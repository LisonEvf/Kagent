"""分钟复盘中间件 CLI（手工补跑 / 排障用）。

用法::

    python -m scripts.minute_review --date 2026-12-15
    python -m scripts.minute_review --date 2026-12-15 --backfill   # 先回补分钟线
    python -m scripts.minute_review --date 2026-12-15 --force      # 重建 review.json

``--backfill`` 走与 ``ivchannel.backfill.backfill_date`` 同一条路（逐只
``stock_tick_chart``，15 QPS）。全市场约 5.5k 只、几百分之一，需要等几分钟；
这**不是**盘中使用的命令。盘后常态是服务里的 API:

    POST /api/v2/minute-review/{date}/build
"""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="分钟复盘中间件：回补 / 生成 / 摘要")
    ap.add_argument("--date", required=True, help="交易日 YYYY-MM-DD")
    ap.add_argument("--backfill", action="store_true", help="先回补当日全市场分钟线")
    ap.add_argument("--force", action="store_true", help="已有 review.json 也重建")
    ap.add_argument("--json", action="store_true", help="打印完整 review JSON")
    args = ap.parse_args(argv)

    if args.backfill:
        from kagent.ivchannel.backfill import backfill_date

        print("[backfill]", json.dumps(backfill_date(args.date), ensure_ascii=False))

    from kagent.live import minute_review as mr

    doc = mr.build_day(args.date, force=args.force)
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0 if doc.get("available") else 1
    if not doc.get("available"):
        print("[minute-review]", args.date, "UNAVAILABLE:", doc.get("reason"))
        return 1
    cov = doc.get("coverage") or {}
    print(f"[minute-review] {args.date} quality={doc.get('quality')} "
          f"minutes={cov.get('minutes')} symbols={cov.get('intraday_symbols')} "
          f"events={cov.get('events')} key={len(doc.get('key_events') or [])}")
    for w in doc.get("warnings") or []:
        print("  !", w)
    for th in doc.get("themes") or []:
        s = th.get("stats") or {}
        pa = s.get("peak_avg_chg") or {}
        print(f"  {th['name']}: 成员 {s.get('matched_n')} · 最高封板 "
              f"{(s.get('peak_sealed') or {}).get('value')} · 收盘封住 "
              f"{s.get('close_sealed')} · 峰值均涨 {pa.get('value')}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
