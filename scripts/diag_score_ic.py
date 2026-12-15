"""H-007 诊断：``Setup.score`` 的横截面排序能力（D15-16）。

预注册的判据（H-007，先写死再跑）：

> DEV 上 score 与 ``r_multiple_net`` 的 **Spearman IC > 0** 且 **置换 p<0.05**；
> 且 **top 分位净 R 与其余之差 CI 不含 0**。

这里只用 **DEV**（默认 ``--end 2026-06-30``）的数据。数据已看过，所以结果
只可能把 H-007 判 rejected 或「过 DEV 筛选」—— 通过也不等于 supported。

用法::

    python -m scripts.diag_score_ic --report var/backtest_judgement.json \
        --end 2026-06-30 --out var/diag_score_ic_dev.json
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _rank(values: list[float]) -> list[float]:
    """平均秩（并列取平均）。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


def spearman(x: list[float], y: list[float]) -> float | None:
    """Spearman 秩相关；无方差 → None。"""
    n = len(x)
    if n < 2 or n != len(y):
        return None
    rx, ry = _rank(x), _rank(y)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx)
                    * sum((b - my) ** 2 for b in ry))
    return num / den if den else None


def _filled_with_score(day: dict) -> list[dict]:
    return [s for s in (day.get("signals") or [])
            if s.get("status") == "filled" and s.get("score") is not None
            and s.get("r_multiple_net") is not None]


def daily_ic(per_day: list[dict], *, end: str = "") -> list[dict]:
    """逐日横截面 IC 序列（只取有 ≥3 条带 score 成交的日子）。"""
    out: list[dict] = []
    for d in per_day:
        date = str(d.get("date") or "")
        if end and date > end:
            continue
        sig = _filled_with_score(d)
        if len(sig) < 3:
            continue
        ic = spearman([s["score"] for s in sig],
                      [s["r_multiple_net"] for s in sig])
        if ic is not None:
            out.append({"date": date, "ic": round(ic, 4), "n": len(sig)})
    return out


def mean_ic(per_day: list[dict], *, end: str = "") -> dict:
    ics = [x["ic"] for x in daily_ic(per_day, end=end)]
    if not ics:
        return {"n_days": 0, "mean_ic": None, "t": None, "ci": None, "p": None}
    mu = sum(ics) / len(ics)
    sd = math.sqrt(sum((x - mu) ** 2 for x in ics) / (len(ics) - 1)) if len(ics) > 1 else 0.0
    t = mu / (sd / math.sqrt(len(ics))) if sd > 0 else None

    # 置换：**日内**打乱 score（保留当天分数集合与截面结构）
    rng = random.Random(7)
    days = [d for d in per_day
            if (not end or str(d.get("date") or "") <= end)
            and len(_filled_with_score(d)) >= 3]
    null = []
    for _ in range(2000):
        vals = []
        for d in days:
            sig = _filled_with_score(d)
            scores = [s["score"] for s in sig]
            rng.shuffle(scores)
            ic = spearman(scores, [s["r_multiple_net"] for s in sig])
            if ic is not None:
                vals.append(ic)
        null.append(sum(vals) / len(vals) if vals else 0.0)
    p = (1 + sum(1 for v in null if v >= mu)) / (len(null) + 1)
    return {"n_days": len(ics), "mean_ic": round(mu, 4),
            "t": round(t, 2) if t is not None else None,
            "p_perm": round(p, 4)}


def top_vs_rest(per_day: list[dict], *, end: str = "") -> dict:
    """每天 score 最高的那一只 vs 其余（配对差，按日聚类 CI）。"""
    diffs: dict[str, list[float]] = {}
    for d in per_day:
        date = str(d.get("date") or "")
        if end and date > end:
            continue
        sig = _filled_with_score(d)
        if len(sig) < 3:
            continue
        top = max(sig, key=lambda s: s["score"])
        rest = [s["r_multiple_net"] for s in sig if s is not top]
        if not rest:
            continue
        diffs[date] = [round(float(top["r_multiple_net"]) - sum(rest) / len(rest), 4)]
    if not diffs:
        return {"n_days": 0, "mean_diff": None, "ci": None}
    from kagent.strategy import backtest_stats as bs

    ci = bs.cluster_bootstrap_ci(diffs)
    flat = [x for v in diffs.values() for x in v]
    return {"n_days": len(diffs), "mean_diff": round(sum(flat) / len(flat), 4),
            "ci": [ci.get("lo"), ci.get("hi")]}


def diagnose(per_day: list[dict], *, end: str = "") -> dict:
    m = mean_ic(per_day, end=end)
    t = top_vs_rest(per_day, end=end)
    passed = (m.get("mean_ic") is not None and m["mean_ic"] > 0
              and m.get("p_perm") is not None and m["p_perm"] < 0.05
              and t.get("ci") is not None and t["ci"][0] is not None
              and t["ci"][0] > 0)
    return {"end": end, "mean_ic": m, "top_vs_rest": t, "pass": bool(passed)}


def main() -> None:
    ap = argparse.ArgumentParser(description="H-007: score 的横截面 IC 诊断")
    ap.add_argument("--report", default=str(ROOT / "var" / "backtest_judgement.json"))
    ap.add_argument("--end", default="2026-06-30", help="DEV 截止日")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    doc = json.loads(Path(args.report).read_text(encoding="utf-8"))
    res = diagnose(doc.get("per_day") or [], end=args.end)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
    print("\nH-007:", "通过 DEV 筛选（还需新数据 OOS）" if res["pass"]
          else "未通过 → rejected")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:
        from _console import force_utf8
    force_utf8()
    main()
