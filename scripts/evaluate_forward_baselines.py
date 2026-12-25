"""用 canonical 日线跑前向收益基线的描述性评估（只读，不写交易状态）。

用法：
    python scripts/evaluate_forward_baselines.py
    python scripts/evaluate_forward_baselines.py --start 2024-01-02 --end 2026-12-04
    python scripts/evaluate_forward_baselines.py --out var/forward_baseline_eval.json

数据口径：
- 只用 md.bar 日线；A 股按代码段筛（instrument_kind 全是 UNKNOWN）；
- 价格用与 tdxview/display 相同的 HFQ 链（pre_close/prev_close）；
- 评估日截止默认 2026-12-04：这样 5 日标签最晚在 2026-12-14 前完成，
  不把 2026-12-16 起的新 OOS 数据用于本轮评估；
- 结果为描述性基线，不是 holdout 证明、不是因子显著性检验。
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from kagent.analysis.forward_eval import evaluate_baselines
from kagent.analysis.forward_returns import a_share_symbols_sql


def load_a_share_bars_hfq() -> tuple[pd.DataFrame, dict]:
    """从 tdxview DataService 只读加载 A 股日线并做 HFQ。

    复权使用 DataService._adjust_multipliers（与 /ohlcv 显示层共用公式）。
    返回的 close 可用于收益标签；amount 保持原值（不随复权缩放）。
    """
    from kagent.data.catalog import get_data_service

    svc = get_data_service()
    where = a_share_symbols_sql("instrument_id", "market_key")
    sql = f"""
        SELECT instrument_id, trade_date, close, pre_close, amount
        FROM v_bars
        WHERE freq = '1d' AND {where}
        ORDER BY instrument_id, trade_date
    """
    frame = svc.con.execute(sql).df()
    if frame.empty:
        raise RuntimeError("v_bars 中没有 A 股日线")
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for col in ("close", "pre_close", "amount"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.sort_values(["instrument_id", "trade_date"], kind="mergesort").reset_index(drop=True)
    mult = np.ones(len(frame), dtype="float64")
    for _, group in frame.groupby("instrument_id", sort=False):
        mult[group.index.to_numpy()] = svc._adjust_multipliers(group, "hfq").to_numpy(dtype="float64")
    frame["close"] = frame["close"].astype("float64") * mult
    frame = frame.drop(columns=["pre_close"]).reset_index(drop=True)
    info = {
        "rows": len(frame),
        "symbols": int(frame["instrument_id"].nunique()),
        "start": frame["trade_date"].min().strftime("%Y-%m-%d"),
        "end": frame["trade_date"].max().strftime("%Y-%m-%d"),
        "adjust": "hfq",
        "universe": "A-share code-segment filter (not official instrument_kind)",
        "universe_sql": where,
    }
    return frame, info


def _print_summary(report: dict) -> None:
    wf = report["walk_forward"]
    print(f"\nlabel: entry T+{report['meta']['label']['entry_offset']} close; "
          f"cost {report['meta']['label']['roundtrip_cost_pct']}% round-trip")
    print(f"evaluation: {report['meta']['evaluation']['start']} .. "
          f"{report['meta']['evaluation']['end']} "
          f"({report['meta']['evaluation']['n_decision_days']} decision days)")
    print("\nbaseline summary (percent, daily equal-weight mean):")
    for horizon in report["meta"]["label"]["horizons"]:
        print(f"\n  horizon {horizon}d")
        rows = [s for s in report["summary"] if s["horizon"] == horizon]
        for s in rows:
            ci = s.get("net_ci95")
            ci_s = f"[{ci[0]:.3f},{ci[1]:.3f}]" if ci else "—"
            ex = s.get("excess_vs_equal_weight_net_pct")
            ex_s = "—" if ex is None else f"{ex:.3f}"
            print(f"  {s['baseline']:18} n_days={s['n_days']:3} "
                  f"gross={s['mean_daily_gross_pct']:.3f} net={s['mean_daily_net_pct']:.3f} "
                  f"ci95={ci_s:16} win={s['win_rate_net']:.3f} "
                  f"mdd={s['avg_trade_mdd_pct']:.3f} excess={ex_s}")
    print(f"\nwalk-forward windows: {len(next(iter(wf.values()), []))} per horizon")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="2024-01-02", help="评估起始交易日")
    ap.add_argument("--end", default="2026-12-04",
                    help="评估截止交易日；默认避开 2026-12-16 起的新 OOS")
    ap.add_argument("--pick-n", type=int, default=50)
    ap.add_argument("--min-history", type=int, default=20)
    ap.add_argument("--universe-size", type=int, default=None)
    ap.add_argument("--test-days", type=int, default=63)
    ap.add_argument("--step-days", type=int, default=63)
    ap.add_argument("--bootstrap-reps", type=int, default=2000)
    ap.add_argument("--block-days", type=int, default=5)
    ap.add_argument("--out", default="var/forward_baseline_eval.json")
    ap.add_argument("--no-out", action="store_true")
    args = ap.parse_args()

    bars, info = load_a_share_bars_hfq()
    report = evaluate_baselines(
        bars, start=args.start, end=args.end,
        pick_n=args.pick_n, min_history=args.min_history,
        universe_size=args.universe_size,
        test_days=args.test_days, step_days=args.step_days,
        bootstrap_reps=args.bootstrap_reps, block_days=args.block_days,
    )
    report["data_quality"] = info
    _print_summary(report)
    if not args.no_out:
        from pathlib import Path
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nwrote {p}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
