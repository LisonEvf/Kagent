"""用 history kline 重建「复盘日 / 次日」的收盘宽度，并重算历史复盘结算（D15-25）。

背景：archive 的 ``data/memory/daily/*.json`` 是当日首次快照（多为盘前/盘中），
不是收盘；``review_settlement`` 拿它当「次日实际」结算过 12-04→12-07、
12-07→12-08 两条（都是盘中值）。本脚本：

1. 从 ``data/history/kline`` 重建各复盘日 + 次日的收盘宽度（``actuals_rebuild``）；
2. ``--resettle``：用重建值重新 ``settle_day``（**只追加**，同日 latest 覆盖旧值）。

用法::

    python -m scripts.rebuild_review_actuals            # 只重建 + 打印对照
    python -m scripts.rebuild_review_actuals --resettle # 重建 + 重算结算
"""

from __future__ import annotations

import argparse
import json
import sys

from kagent.live import actuals_rebuild, archive
from kagent.live import review_settlement as rs
from kagent.live import review_source as rsrc


def _dates() -> tuple[list[str], list[str]]:
    by_day = rsrc._daily_summaries()
    review_days = sorted(by_day)
    nexts = []
    for d in review_days:
        try:
            nxt = rs._next_trading_day(d)
        except Exception:
            nxt = ""
        if nxt:
            nexts.append(nxt)
    return review_days, sorted(set(nexts))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resettle", action="store_true")
    args = ap.parse_args(argv)

    review_days, nexts = _dates()
    need = sorted(set(review_days) | set(nexts))
    built = actuals_rebuild.build(need)
    print(f"重建 {len(built)}/{len(need)} 天（来源 data/history/kline）")
    print(f"{'日期':<12}{'n':>5}{'up_ratio':>10}{'limit_up':>9}{'amount_yi':>11}   "
          f"{'旧archive':>22}")
    snaps = archive.load_all()
    for d in need:
        a = built.get(d)
        old = snaps.get(d) or {}
        oldb = old.get("breadth") or {}
        oldtxt = (f"up={oldb.get('up_ratio')} lu={oldb.get('limit_up')} "
                  f"amt={oldb.get('amount_yi')} @{(old.get('saved_at') or '')[11:16]}")
        if a:
            print(f"{d:<12}{a['n']:>5}{a['up_ratio']:>10}{a['limit_up']:>9}"
                  f"{a['amount_yi']:>11}   {oldtxt}")
        else:
            print(f"{d:<12}{'—':>5}  (无有效数据，保持待补)  {oldtxt}")

    if not args.resettle:
        return 0

    by_day = rsrc._daily_summaries()
    snaps = archive.load_all()
    structures = rsrc._eod_structures()
    done = 0
    for d in review_days:
        nxt = rs._next_trading_day(d)
        act = built.get(nxt)
        if not act:
            continue
        if not str(act.get("structure") or ""):
            st = structures.get(nxt)
            if st:
                act = {**act, "structure": st}
        rev = rsrc._review_digest_merged(d, by_day[d], snaps, rebuilt=built)
        rs.settle_day(d, rev, act, next_day=nxt)   # 只追加；latest 覆盖旧值
        done += 1
    print(f"\n重算结算 {done} 天（追加写入；读取取 latest）")
    for d, s in sorted(rs.latest_settlements().items()):
        print(f"  {d} -> {s.get('next_day')}  {s.get('verdict'):<8} "
              f"{str(s.get('summary'))[:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
