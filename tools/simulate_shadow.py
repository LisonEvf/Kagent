"""模拟影子运行：用历史交易日回放整条扫描链路。

## 为什么需要

方案要求「影子运行 5 个交易日」才允许打开告警。但本地有 **31 个交易日**的分时，
足够做一次**统计意义上的**影子运行——比等 5 天又快又厚。

## 能替代什么 / 不能替代什么

| 验证项 | 模拟回放 | 实盘影子 |
|---|---|---|
| 规则命中准确率（人工抽查） | ✅ 样本更多 | ✅ |
| 程序稳定性 | ✅ | ✅ |
| 网络延迟 / 断连 / 重连 | ❌ | ✅ |
| 实时接口与历史接口口径差异 | ❌ | ✅ |
| **bar 时间标签的真实口径** | ❌ | ✅ |

**所以模拟回放不能替代实盘联调**，两者是互补的：
模拟负责「统计与逻辑正确」，实盘负责「接口与网络正确」。

## 用法

    python tools/simulate_shadow.py --days 10
    python tools/simulate_shadow.py --start 2026-11-25 --end 2026-12-09
    python tools/simulate_shadow.py --days 10 --out var/shadow

输出：
- ``{out}/{hday}.parquet``  每日全部命中（与 ``ivchannel.store`` 同结构）
- ``{out}/summary.json``    汇总统计（每日命中数 / 规则分布 / pending 率 / 耗时）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=10, help="取最近 N 个交易日")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--out", default="var/shadow")
    ap.add_argument("--intervals", default="O1,O2,O3,M1,M2,A1,A2,A3")
    args = ap.parse_args()

    # 输出目录独立，不污染线上 iv 落库
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    os.environ["IV_OUT_DIR"] = str(out)

    from kagent.ivchannel.clock import default_clock
    from kagent.ivchannel.coverage import intraday_dir
    from kagent.ivchannel.scan import IvScanner

    src = intraday_dir()
    days = sorted(p.stem for p in src.glob("*.parquet"))
    if args.start:
        days = [d for d in days if d >= args.start]
    if args.end:
        days = [d for d in days if d <= args.end]
    days = days[-args.days :]
    if not days:
        print("没有可用交易日", flush=True)
        return 1

    codes = [c.strip() for c in args.intervals.split(",") if c.strip()]
    clock = default_clock()
    by_code = {iv.code: iv for iv in clock.intervals}
    scanner = IvScanner(clock)

    import pyarrow.parquet as pq

    summary: dict = {"days": {}, "cells": []}
    print(f"回放 {len(days)} 个交易日：{days[0]} ~ {days[-1]}", flush=True)

    for hday in days:
        p = src / f"{hday}.parquet"
        try:
            rows = pq.read_table(
                p, columns=["symbol_key", "time", "price", "vol", "avg"]
            ).to_pylist()
        except Exception as exc:  # noqa: BLE001
            print(f"  {hday}: 读取失败 {exc}", flush=True)
            continue
        intraday: dict[str, list[dict]] = {}
        for r in rows:
            intraday.setdefault(r["symbol_key"], []).append(r)

        t0 = time.perf_counter()
        day_stats = {"n_symbols": len(intraday), "intervals": {}, "hits": 0}
        for code in codes:
            iv = by_code.get(code)
            if iv is None:
                continue
            t1 = time.perf_counter()
            meta = scanner.scan_boundary(
                hday=hday,
                boundary=(iv.end.hour, iv.end.minute, code),
                snapshot={},
                intraday=intraday,
            )
            dt = time.perf_counter() - t1
            day_stats["intervals"][code] = {
                "status": meta.get("status"),
                "n_hits": meta.get("n_hits"),
                "elapsed_s": round(dt, 2),
            }
            day_stats["hits"] += int(meta.get("n_hits") or 0)
            summary["cells"].append({
                "hday": hday, "iv": code,
                "status": meta.get("status"),
                "n_hits": meta.get("n_hits"),
                "elapsed_s": round(dt, 2),
            })
        day_stats["elapsed_s"] = round(time.perf_counter() - t0, 1)
        summary["days"][hday] = day_stats
        print(
            f"  {hday}: {day_stats['n_symbols']} 只, 命中 {day_stats['hits']}, "
            f"{day_stats['elapsed_s']}s",
            flush=True,
        )

    # 规则分布汇总
    from collections import Counter

    from kagent.ivchannel import store

    rule_total: Counter = Counter()
    n_rows = 0
    for hday in summary["days"]:
        for h in store.read_day(hday):
            n_rows += 1
            if h.get("rule_id"):
                rule_total[str(h["rule_id"])] += 1

    summary["rule_distribution"] = dict(rule_total.most_common())
    summary["n_rows"] = n_rows
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"\n落库 {n_rows} 行；规则分布：{dict(rule_total.most_common())}", flush=True)
    print(f"汇总写入 {out / 'summary.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())