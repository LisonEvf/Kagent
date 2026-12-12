"""独立回补脚本：不随父进程回收而中断。

用法:
    python tools/backfill_iv.py            # 补齐到 IV_HDAYS_REQUIRED 天
    python tools/backfill_iv.py --force    # 强制重跑缺口日

设计：
- 用 ``subprocess``/独立进程方式启动时，父进程退出不会带走它；
- 每 2 分钟写一行进度到 ``var/backfill_run.log``，便于事后核对；
- 结束时自动把所有回补文件规范化成数仓 schema，并打印最终覆盖。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# 允许从任意目录启动
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from kagent.ivchannel import backfill
    from kagent.ivchannel.coverage import check_coverage, intraday_dir

    force = "--force" in sys.argv
    if force:
        os.environ["IV_BACKFILL_ALWAYS"] = "1"
    os.environ.setdefault("IV_BACKFILL_QPS", "40")

    log_path = ROOT / "var" / "backfill_run.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def say(msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    w = backfill.worker()
    rep = check_coverage()
    say(f"START cov={rep.hdays_available}/{rep.hdays_required} missing={len(rep.missing_hdays)}")
    started = w.start_if_needed(rep, force=force)
    if not started and not w.running:
        say("未启动回补（覆盖已充足或时段限制）；用 --force 强制")
        return 0

    t0 = time.perf_counter()
    while True:
        time.sleep(120)
        st = w.status()
        cov = check_coverage(backfill_running=st.running, in_progress=st.current)
        say(
            f"{(time.perf_counter()-t0)/60:.1f}m cur={st.current} syms={st.done_symbols}/"
            f"{st.total_symbols} cov={cov.hdays_available}/{cov.hdays_required} "
            f"{cov.status} err={st.last_error}"
        )
        if not st.running:
            break

    # 规范化 schema（旧格式文件统一成数仓同构）
    import pandas as pd
    import pyarrow.parquet as pq

    from kagent.ivchannel.backfill import _WAREHOUSE_COLUMNS, _align_schema, to_warehouse_table

    fixed = 0
    for p in sorted(intraday_dir().glob("*.parquet")):
        try:
            df = pd.read_parquet(p)
            if list(df.columns) == _WAREHOUSE_COLUMNS:
                continue
            pq.write_table(to_warehouse_table(_align_schema(df, p.stem)), p)
            fixed += 1
        except Exception as exc:  # noqa: BLE001
            say(f"skip {p.name}: {exc}")
    say(f"规范化 {fixed} 个文件")

    cov = check_coverage()
    say(f"DONE cov={cov.hdays_available}/{cov.hdays_required} status={cov.status} "
        f"missing={cov.missing_hdays}")
    return 0 if cov.status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())