"""regime 标签稳定性诊断（D11-27 / 评析 L5 的正式落地）。

## 为什么需要它

`regime.classify_regime` 用两个硬阈值把综合分切成三档：

    score >= +0.25 → STRUCTURE ｜ score <= −0.25 → ROTATION ｜ 其余 → TREND

**阈值卡在分布的哪个位置，决定了标签稳不稳定。** 如果大部分交易日的分数都
落在阈值附近（"边界带"），那么综合分只需要微小波动，标签就会天天翻——
下游的仓位上限（`REGIME_MAX_TOTAL[state]`）跟着一起跳。

D11-27 在真实数据集（5583 只 × 257 交易日）上实测到：

    相邻交易日标签翻转率 50.4%（平均连续段长 ≈ 2 天）
    分数落在 (0, 0.5) 的天数占 57%

也就是说：**regime 目前"每天都像换了个市场"**。这不是 bug，是阈值位置问题，
必须通过诊断持续暴露出来。

## 指标

- ``flip_rate``：相邻两日标签不同的比例（越低越稳）；
- ``avg_run``：平均连续段长（越高越稳）；
- ``boundary_share``：分数落在 ``|score| < BOUNDARY`` 的比例（越高越说明
  阈值切在了数据密集处）；
- ``histogram``：分数直方图，用于人工判断阈值该往哪挪。

用法::

    python -m scripts.diagnose_regime_stability
    python -m scripts.diagnose_regime_stability --boundary 0.25
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def stability(labels: list[str], scores: list[float], *, boundary: float = 0.25) -> dict:
    """计算标签稳定性指标（纯函数，便于单测）。

    :param labels: 按日期升序的状态序列。
    :param scores: 与 ``labels`` 等长的综合分序列。
    :param boundary: 「边界带」半径；``|score| < boundary`` 视为落在阈值附近。
    """
    n = len(labels)
    if n == 0:
        return {"days": 0, "flip_rate": None, "avg_run": None, "boundary_share": None,
                "histogram": {}, "states": {}}
    flips = sum(1 for a, b in zip(labels, labels[1:]) if a != b)
    # 平均连续段长 = 总天数 / 段数；段数 = 1 + 翻转次数
    runs = 1 + flips
    in_band = sum(1 for s in scores if abs(s) < boundary)
    hist = Counter(round(round(s * 10) / 10, 1) for s in scores)
    return {
        "days": n,
        "flip_rate": round(flips / (n - 1), 4) if n > 1 else None,
        "runs": runs,
        "avg_run": round(n / runs, 3),
        "boundary_share": round(in_band / n, 4),
        "boundary": boundary,
        "histogram": {str(k): v for k, v in sorted(hist.items())},
        "states": dict(Counter(labels)),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="诊断 regime 标签稳定性")
    ap.add_argument("--data", default=str(ROOT / "data" / "history"))
    ap.add_argument("--boundary", type=float, default=0.25, help="边界带半径")
    ap.add_argument("--out", default=str(ROOT / "data" / "regime_stability.json"))
    args = ap.parse_args()

    from kagent.strategy import history_dataset, regime

    ds = history_dataset.load(args.data)
    days = history_dataset.build_days(ds)
    labels, scores = [], []
    for d in days:
        rg = regime.classify_regime(
            d["breadth"], persist_ratio=d["persist_ratio"],
            concentration=d["concentration"], streak_max=d["streak_max"],
            dominance=d["dominance"], prev_limit_up=d["prev_limit_up"])
        labels.append(rg.state)
        scores.append(rg.score)

    st = stability(labels, scores, boundary=args.boundary)
    print("=" * 70)
    print("regime 标签稳定性诊断")
    print("=" * 70)
    print(f"  交易日        {st['days']}")
    print(f"  状态分布      {st['states']}")
    print(f"  相邻翻转率    {st['flip_rate']:.1%}" if st["flip_rate"] is not None else "  —")
    print(f"  平均连续段长  {st['avg_run']} 天")
    print(f"  边界带占比    {st['boundary_share']:.1%}（|score| < {args.boundary}）")
    print("\n  分数直方图（每 0.1 一格）")
    for k, v in st["histogram"].items():
        print(f"    {float(k):+5.1f}  {'█' * min(60, v)}  {v}")

    if st["flip_rate"] is not None and st["flip_rate"] > 0.35:
        print("\n  [!] 翻转率 > 35%：阈值可能切在了分数分布最密集处。")
        print("      建议：把直方图的众数区挪出阈值带，或改用滞回（hysteresis）切换。")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n  结果已写入 {out}")


if __name__ == "__main__":
    main()