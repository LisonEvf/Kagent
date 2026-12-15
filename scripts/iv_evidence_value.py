"""衡量区间证据对决策的实际贡献（P2-1）。

## 为什么要单独一个工具

区间扫描每天产出 5 万多条命中，但 ``entered_kagent`` 一直是 0 ——
它从没进过决策。要回答「接进去到底有没有用」，不能靠感觉，
必须拿**真实落盘数据 + 真实次日收益**做一次对照。

## 口径（这个工具唯一诚实的口径）

同一天、同一批票，按「有没有区间证据」分组，比较**次日收益**：

| 分组 | 含义 |
|---|---|
| ``bullish`` | 区间证据为正（放量上攻 / 缩量下跌等），方向分 ≥ +0.5 |
| ``bearish`` | 区间证据为负（放量下跌 / 尾盘跳水），方向分 ≤ −0.5 |
| ``neutral`` | 有命中但方向分在 ±0.5 之间 |
| ``no_iv`` | 当天该票**没有**任何允许进入决策的规则命中 |

**如果 bullish 与 no_iv 的次日收益没有显著差异，那么把区间证据接进决策
只是在给噪声加权**——这一点必须能算出来，而不是"接上了就完事"。

## 已知限制

- 只有 ``var/iv`` 覆盖的交易日（目前 4 天）能算，**样本很小**；
- 次日收益用日 K 的开→收，不含盘中；
- **不是回测**：这里不重新选股，只比较「同一批票在有/无证据下的表现」。
  它是**证据有效性检验**，不是策略绩效。

用法::

    python -m scripts.iv_evidence_value --limit-days 4
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _next_day_return(ds, code: str, date: str) -> float | None:
    """次日「开 → 收」收益（%）。没有次日数据 / 次日还没收盘 → ``None``。

    ⚠️ 必须挡「次日有行但没成交」的情况：数据集抓到当天时，最后一根是
    **盘中快照**（``o == c``、``v == 0``），收益会算成精确的 0.0。
    实测踩到：12-14 那天四个分组的均值全为 0.0000 —— 不是市场真的不动，
    是 12-15 还没收盘。把这种 0 当样本，等于往统计里灌了一批假数据。
    """
    bars = ds.klines.get(code) or []
    for i, b in enumerate(bars):
        if b.get("d") == date:
            if i + 1 >= len(bars):
                return None
            nxt = bars[i + 1]
            o = float(nxt.get("o") or 0)
            c = float(nxt.get("c") or 0)
            v = float(nxt.get("v") or 0)
            if o <= 0 or c <= 0 or v <= 0:
                return None
            return (c / o - 1) * 100
    return None


def analyze(days: list[str], *, min_rows: int = 100) -> dict:
    from kagent.ivchannel import store
    from kagent.live.iv_evidence import summarize_hits
    from kagent.strategy import history_dataset

    ds = history_dataset.load()
    out: dict = {"days": {}, "summary": {}}
    buckets: dict[str, list[float]] = {
        "bullish": [], "bearish": [], "neutral": [], "no_iv": []}

    for date in days:
        try:
            rows = store.read_day(date)
        except Exception as exc:  # noqa: BLE001 - 某天缺失就跳过
            out["days"][date] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        if not rows:
            out["days"][date] = {"error": "无落盘数据"}
            continue

        # 按票聚合命中
        per_sym: dict[str, list[dict]] = {}
        for r in rows:
            sym = str(r.get("sym") or r.get("symbol_key") or "").split(".")[-1]
            if not sym:
                continue
            per_sym.setdefault(sym, []).append(r)

        day_b: dict[str, list[float]] = {
            "bullish": [], "bearish": [], "neutral": [], "no_iv": []}
        n_with_iv = 0
        for sym, hits in per_sym.items():
            ret = _next_day_return(ds, sym, date)
            if ret is None:
                continue
            ev = summarize_hits(sym, hits)
            if ev.entered:
                n_with_iv += 1
            day_b[ev.verdict if ev.entered else "no_iv"].append(ret)

        out["days"][date] = {
            "symbols": len(per_sym),
            "with_iv": n_with_iv,
            **{k: {"n": len(v),
                   "mean": round(mean(v), 4) if v else None,
                   "median": round(median(v), 4) if v else None}
               for k, v in day_b.items()},
        }
        for k, v in day_b.items():
            buckets[k].extend(v)

    for k, v in buckets.items():
        # 去掉上下各 5% 的极端值：次日涨幅分布右偏严重，
        # 少数暴涨股能把一组均值抬过另一组（实测踩到：bearish 组
        # 原始均值 +1.87% 高于 bullish 的 +2.01% 时，
        # 去掉顶部 5% 后关系反转为 +1.47% vs +1.77%）。
        trimmed = sorted(v)
        if len(trimmed) >= 40:
            cut = int(len(trimmed) * 0.05)
            trimmed = trimmed[cut: len(trimmed) - cut]
        else:
            trimmed = []
        out["summary"][k] = {
            "n": len(v),
            "mean": round(mean(v), 4) if v else None,
            "median": round(median(v), 4) if v else None,
            "win_rate": round(sum(1 for x in v if x > 0) / len(v), 4) if v else None,
            "mean_trimmed": round(mean(trimmed), 4) if trimmed else None,
            "n_trimmed": len(trimmed),
        }
    # 证据有没有用的直接判断：bullish 与 no_iv 的均值差
    s = out["summary"]
    if s["bullish"]["mean"] is not None and s["no_iv"]["mean"] is not None:
        out["verdict"] = {
            "bullish_minus_no_iv": round(s["bullish"]["mean"] - s["no_iv"]["mean"], 4),
            "samples": s["bullish"]["n"],
            "enough": s["bullish"]["n"] >= min_rows,
            # 去掉极端值后的对照：结论必须两者同号才算稳
            "bullish_minus_no_iv_trimmed": (
                round(s["bullish"]["mean_trimmed"] - s["no_iv"]["mean_trimmed"], 4)
                if s["bullish"].get("mean_trimmed") is not None
                and s["no_iv"].get("mean_trimmed") is not None else None),
            "bearish_minus_no_iv_trimmed": (
                round(s["bearish"]["mean_trimmed"] - s["no_iv"]["mean_trimmed"], 4)
                if s["bearish"].get("mean_trimmed") is not None
                and s["no_iv"].get("mean_trimmed") is not None else None),
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="衡量区间证据对次日收益的贡献")
    ap.add_argument("--limit-days", type=int, default=4, help="最多分析多少天")
    ap.add_argument("--report", default="", help="把结果写到 JSON")
    args = ap.parse_args()

    iv_dir = ROOT / "var" / "iv"
    days = sorted(p.stem for p in iv_dir.glob("*.parquet"))[-args.limit_days:]
    if not days:
        raise SystemExit(f"没有区间扫描落盘数据：{iv_dir}")

    res = analyze(days)
    print("=" * 72)
    print("区间证据 vs 次日收益（开→收）")
    print("=" * 72)
    for d, row in res["days"].items():
        if "error" in row:
            print(f"  {d}  ✗ {row['error']}")
            continue
        parts = []
        for k in ("bullish", "bearish", "neutral", "no_iv"):
            v = row.get(k) or {}
            parts.append(f"{k}:n={v.get('n')},均{v.get('mean')}")
        print(f"  {d}  票 {row['symbols']}（有证据 {row['with_iv']}） | " + " | ".join(parts))

    print("\n-- 汇总 --")
    print(f"  {'分组':<10}{'样本':>8}{'均值%':>10}{'中位%':>10}{'胜率':>9}")
    for k in ("bullish", "bearish", "neutral", "no_iv"):
        v = res["summary"][k]
        print(f"  {k:<10}{v['n']:>8}{v['mean'] if v['mean'] is not None else '—':>10}"
              f"{v['median'] if v['median'] is not None else '—':>10}"
              f"{(v['win_rate'] or 0):>9.1%}"
              f"{v['mean_trimmed'] if v.get('mean_trimmed') is not None else '—':>10}")

    v = res.get("verdict")
    if v:
        print("\n-- 判定 --")
        print(f"  bullish − no_iv = {v['bullish_minus_no_iv']:+.4f} 个百分点"
              f"（bullish 样本 {v['samples']}）")
        if v.get("bullish_minus_no_iv_trimmed") is not None:
            print(f"  去极端值后 bullish − no_iv = {v['bullish_minus_no_iv_trimmed']:+.4f}")
        if v.get("bearish_minus_no_iv_trimmed") is not None:
            print(f"  去极端值后 bearish − no_iv = {v['bearish_minus_no_iv_trimmed']:+.4f}")
        else:
            # 某组可能一个样本都没有（校准后 bearish 常常为空）——如实说明，不崩
            print("  去极端值后 bearish − no_iv = —（该组无样本）")
        if not v["enough"]:
            print("  ⚠️ 样本不足，这个差值**不能**当作证据有效性的结论")
        # 方向自检：bearish 组不该跑赢 bullish —— 跑赢说明分组口径或方向表有问题
        bt = res["summary"]["bullish"].get("mean_trimmed")
        be = res["summary"]["bearish"].get("mean_trimmed")
        if bt is not None and be is not None and be > bt:
            print("  ⚠️ bearish 组（去极端值后）仍跑赢 bullish —— "
                  "方向表或分组口径可能有问题，**不要**据此认为证据有效")
    print("\n限制：不是回测，只比较同一批票在有/无证据下的次日收益；"
          "IV 落盘目前只覆盖少数交易日。")

    if args.report:
        p = Path(args.report)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {p}")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    main()
