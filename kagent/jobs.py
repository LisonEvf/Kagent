"""kagent-jobs 调度器手动入口（plan §5.4）：``kagent-jobs <name> --date 2026-11-25``。

每个调度 job 都有 ``--once`` 手动入口（生产可脱离 APScheduler 手动补跑）。
缺省用进程内 :class:`InMemoryMemoryStore`（幂等标记仅当次进程有效；跨进程幂等
需接 Redis/DB，见 D5）。全日闭环用 ``kagent-jobs journal``（跑 :func:`run_day`）。
"""

from __future__ import annotations

import argparse
import asyncio

from kagent.runtime.clock import Clock
from kagent.runtime.scheduler import TradeScheduler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kagent-jobs", description="交易日调度器手动入口（plan §5.4）"
    )
    parser.add_argument("name", nargs="?", help="job 名（缺省列出全部 job）")
    parser.add_argument("--date", help="交易日 YYYY-MM-DD（缺省 Clock.today()）")
    parser.add_argument("--list", action="store_true", help="列出全部已注册 job")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    sched = TradeScheduler()
    sched.register_defaults()

    if args.list or not args.name:
        for spec in sched.specs():
            if spec.interval_seconds:
                timing = f"interval={spec.interval_seconds}s"
            else:
                timing = f"cron={spec.hour:02d}:{spec.minute:02d}"
            print(f"{spec.name:18s} {timing:22s} idempotent={spec.idempotency_key}")
        return 0

    date = args.date or Clock.today()
    ran = asyncio.run(sched.run_once(args.name, args.date))
    if ran:
        print(f"{args.name} @ {date}: executed")
        return 0
    print(f"{args.name} @ {date}: skipped (already ran today)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
