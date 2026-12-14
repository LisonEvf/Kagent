"""试水验收：自循环在真实脉冲次数下（30 秒 × 4 小时 ≈ 480 次）能不能跑完。

这个脚本不在 pytest 里，因为它故意跑一个「接近真实规模」的次数，
用来回答迁移报告里的那条警告：

    INTRADAY → INTRADAY 在 30 秒脉冲下，recursion_limit=50 只够撑 25 分钟。

如果这里过不去，说明「接进图」在真实节奏下根本跑不到收盘。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, "tests")

from test_intraday_loop import _snap  # noqa: E402

from kagent.agents.orchestrator import invoke_orchestrator  # noqa: E402

# A 股一天连续竞价 4 小时 = 14400 秒；30 秒脉冲 → 480 次
REAL_TICKS = 480


def main() -> int:
    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": _snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
    }
    t0 = time.perf_counter()
    out = invoke_orchestrator(state, with_intraday_loop=True, intraday_max_ticks=REAL_TICKS)
    dt = time.perf_counter() - t0

    ticks = out.get("intraday_ticks")
    ok = bool(out.get("journal_entry")) and bool(out.get("overall_badge"))
    print(f"ticks        = {ticks} / {REAL_TICKS}")
    print(f"elapsed      = {dt:.2f} s  ({dt / REAL_TICKS * 1000:.2f} ms / tick)")
    print(f"phase        = {out.get('phase')}")
    print(f"journal      = {'有' if out.get('journal_entry') else '无'}")
    print(f"badge        = {out.get('overall_badge')}")
    print(f"alerts       = {len(out.get('intraday_alerts') or [])}")
    print(f"tracker.as_of= {(out.get('entry_tracker') or {}).get('as_of')}")
    print("RESULT       =", "PASS" if ok and ticks == REAL_TICKS else "FAIL")
    return 0 if ok and ticks == REAL_TICKS else 1


if __name__ == "__main__":
    raise SystemExit(main())