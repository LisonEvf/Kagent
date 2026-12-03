"""用回测结果校准 `REGIME_MAX_TOTAL`（D11-26）。

## 问题

`regime.REGIME_MAX_TOTAL` 的 6 个常数是「拍」出来的：

    STRUCTURE 0.60 / ROTATION 0.20 / TREND 0.25 / DEFENSE 0.0 / DATA_MISSING 0.15

它们直接决定仓位。回测跑通之后，第一次有了可以对照的数据。

## 校准原则（比公式更重要）

1. **只用样本内数据**，不做样本外宣称——这里给出的是**建议值**，不是结论；
2. **手数少的状态不校准**：成交 < `MIN_TRADES`（默认 30）的状态，保留原值并标注
   「样本不足」——一条 5 笔的胜率没有任何统计意义；
3. **只上调有证据的，不下调没证据的**：若某状态显著优于其他状态，可以上调；
   若劣于，也只在样本充足时下调——**宁可保守**；
4. **折扣系数**：即使数据支持满仓，也乘 `SAFETY`（默认 0.8）——回测没有滑点、
   没有排队、成交假设偏乐观（`fill_quality` 里约三分之二是非 solid）。

## 用法

    python -m scripts.calibrate_regime --report data/backtest_report.json
    python -m scripts.calibrate_regime --report data/backtest_report.json --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MIN_TRADES = 30      # 少于该成交数的状态不参与校准
SAFETY = 0.8         # 保守折扣
# 单笔期望（以 R 计）到「满仓」的折算基准。
#
# D11-26：起初用 ``4 × 期望R`` 直接把期望映射成仓位，结果期望 +0.0135R
# → 5.4% → 再乘 0.8 → 4%，把 STRUCTURE 从 60% 压到 4%——**这个系数是我拍脑袋定的**，
# 没有依据，且量级明显不对。
#
# 换一种更稳的做法：**用「相对表现」而不是「绝对期望」**。回测给出的是
# 「各状态之间的相对好坏」，用它来**排序**仓位，而不是反推绝对数值：
#
#     share_i = 期望R_i / Σ(正期望状态的期望R)
#     proposal_i = 排序后的 share 映射到 [MIN_TOTAL, 原值] 区间
#
# 好处：① 不引入新的"拍脑袋系数"；② 保持「结构市 > 震荡市 > 防御」的相对顺序；
# ③ 上限锁在原值，**只会在证据支持下往下调，不会凭空往上加**。
RELATIVE = True
MIN_TOTAL = 0.10     # 相对映射的下限（避免把有正期望的状态压到 0）


def main() -> None:
    ap = argparse.ArgumentParser(description="用回测结果校准 regime 仓位上限（仅给建议）")
    ap.add_argument("--report", default=str(ROOT / "data" / "backtest_report.json"))
    ap.add_argument("--min-trades", type=int, default=MIN_TRADES)
    ap.add_argument("--safety", type=float, default=SAFETY)
    ap.add_argument("--out", default=str(ROOT / "data" / "regime_calibration.json"))
    args = ap.parse_args()

    from kagent.strategy import regime

    rp = Path(args.report)
    if not rp.exists():
        raise SystemExit(f"没有回测报告：{rp}\n先运行 scripts.run_backtest")
    rep = json.loads(rp.read_text(encoding="utf-8"))
    by_regime = rep["summary"]["by_regime"]

    # 各状态的期望（以 R 计）：用成交的 r_multiple 均值
    exp_r: dict[str, float] = {}
    cnt: dict[str, int] = {}
    for d in rep["per_day"]:
        st = d.get("regime") or "UNKNOWN"
        for s in d.get("signals", []):
            if s.get("status") != "filled":
                continue
            rm = s.get("r_multiple")
            if rm is None:
                continue
            exp_r[st] = exp_r.get(st, 0.0) + float(rm)
            cnt[st] = cnt.get(st, 0) + 1

    rows = []
    # 先算「可校准状态」的正期望之和，用于相对映射
    eligible = {st: exp_r[st] / cnt[st] for st in exp_r
                if cnt.get(st, 0) >= args.min_trades and exp_r[st] / max(cnt[st], 1) > 0}
    positive_sum = sum(eligible.values()) or 1.0

    print("=" * 78)
    print("regime 仓位上限校准（建议值，需人工确认后才可生效）")
    print("=" * 78)
    print(f"{'state':<16}{'成交':>6}{'胜率':>9}{'期望R':>10}{'现值':>8}{'建议':>8}  依据")

    for state, cur in regime.REGIME_MAX_TOTAL.items():
        n = cnt.get(state, 0)
        wr = (by_regime.get(state) or {}).get("win_rate")
        er = round(exp_r[state] / n, 4) if n else None

        if n < args.min_trades:
            note = f"样本不足（{n} 笔 < {args.min_trades}），保留现值"
            proposal = cur
        elif er is None or er <= 0:
            # 负期望 → 不该开仓
            proposal = 0.0
            note = f"期望 {er:+.4f}R ≤ 0 → 建议不开仓"
        else:
            # 相对映射：share ∈ (0,1] → 线性落在 [MIN_TOTAL, 原值]
            share = er / positive_sum
            proposal = round(MIN_TOTAL + (cur - MIN_TOTAL) * share, 2)
            proposal = round(proposal * args.safety, 2) if args.safety != 1.0 else proposal
            note = (f"相对份额 {share:.2f}（期望{er:+.4f}R / 正期望合计）"
                    f" → 落在 [{MIN_TOTAL:.0%}, {cur:.0%}] × 安全{args.safety:.0%}")

        delta = proposal - cur
        arrow = "=" if abs(delta) < 0.005 else ("↓" if delta < 0 else "↑")
        print(f"{state:<16}{n:>6}{('-' if wr is None else f'{wr:.1%}'):>9}"
              f"{('-' if er is None else f'{er:+.4f}'):>10}"
              f"{cur:>8.2f}{proposal:>8.2f}  {arrow} {note}")
        rows.append({"state": state, "trades": n, "win_rate": wr, "expectancy_r": er,
                     "current": cur, "proposal": proposal, "delta": round(delta, 3),
                     "note": note, "applied": False})

    print("\n说明：")
    print("  · 期望R = 单笔收益 / 止损幅度，即「这笔赚了/亏了几个 R」")
    print("  · 用**相对份额**排序而非绝对期望折算（后者需要一个新系数，而那没有依据）")
    print("  · 成交数 < %d 的状态不校准；建议值上限锁在原值——只往下调，不凭空加上" % args.min_trades)
    print("  · 应用需人工确认：本脚本只产出建议，不改 regime.py（plan §0-5）")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "source_report": str(rp),
        "min_trades": args.min_trades,
        "safety": args.safety,
        "rows": rows,
        "auto_applied": False,
        "note": "建议值，需人工确认后手工改 regime.REGIME_MAX_TOTAL 并留痕 DECISIONS",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n建议已写入 {out}")


if __name__ == "__main__":
    main()