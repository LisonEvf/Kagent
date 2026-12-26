"""逐条规则的方向有效性检验（P2-1 的校准器）。

## 为什么需要它

``live/iv_evidence.py`` 里有一张 ``_RULE_SIGN`` 方向表，它决定「哪条区间命中
算利好、哪条算利空」。第一版是我**凭语义写的**（"下跌趋势里的反弹多为出货，
所以 26 是负向"）。但市场认不认，得用数据说话。

实测就抓到过反例：按语义把 ``26 下跌趋势放量反弹`` 判成负向后，
bearish 组的次日收益反而**高于** bullish 组 —— 提示方向表写错了。

所以：**方向表不允许只靠语义，必须有这份逐条统计背书**。
统计不显著或与语义相反的规则，应该在表里降权或归零，而不是硬按语义来。

## 口径

对每条规则，统计「该规则命中（且该票当天只有这一条主规则）」的样本，
比较其**次日开→收收益**与**全样本均值**的差（超额收益）：

- ``edge`` = 该规则样本均值 − 全样本均值（百分点）
- 同时给出中位数与胜率，因为次日收益右偏严重

单条规则只取「区间内最强」的那条（与 ``summarize_hits`` 同口径），
避免同一票在多区间重复计数。

用法::

    python -m scripts.calibrate_iv_rules
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _next_ret(ds, code: str, date: str) -> float | None:
    from iv_evidence_value import _next_day_return

    return _next_day_return(ds, code, date)


def analyze(days: list[str]) -> dict:
    from kagent.ivchannel import store
    from kagent.live.iv_evidence import DECISION_RULES, SEMANTIC_SIGN, _LEVEL_W, _RULE_SIGN, admitted
    from kagent.strategy import history_dataset

    ds = history_dataset.load()

    # rule_id -> 次日收益列表
    per_rule: dict[str, list[float]] = defaultdict(list)
    per_rule_raw: dict[str, list[float]] = defaultdict(list)
    all_rets: list[float] = []

    for date in days:
        try:
            rows = store.read_day(date)
        except Exception:  # noqa: BLE001
            continue
        per_iv_rule: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        for r in rows:
            sym = str(r.get("sym") or "").split(".")[-1]
            rid = str(r.get("rule_id") or "")
            if not sym or not rid or not admitted(rid):
                continue
            per_iv_rule[sym][str(r.get("iv_code") or f"_{rid}")].append(r)

        for sym, by_iv in per_iv_rule.items():
            ret = _next_ret(ds, sym, date)
            if ret is None:
                continue
            all_rets.append(ret)
            # 每个区间取最强的那条（绝对值），拿到 rule_id
            best_by_iv = {}
            for _iv, items in by_iv.items():
                def mag(x: dict) -> float:
                    s = _RULE_SIGN.get(str(x.get("rule_id")), 0.0)
                    w = _LEVEL_W.get(str(x.get("evidence_level") or ""), 0.3)
                    return abs(s) * w * float(x.get("strength") or 0.35)
                best_by_iv[_iv] = max(items, key=mag)
            # 该票当天出现的规则（去重），逐条各自统计
            for x in best_by_iv.values():
                per_rule[str(x["rule_id"])].append(ret)
            for _iv, items in by_iv.items():
                for x in items:
                    per_rule_raw[str(x["rule_id"])].append(ret)

    base = mean(all_rets) if all_rets else 0.0
    out = {"days": days, "n_samples": len(all_rets),
           "baseline_mean": round(base, 4),
           "baseline_median": round(median(all_rets), 4) if all_rets else None,
           "rules": {}}
    for rid, rets in per_rule.items():
        if not rets:
            continue
        m = mean(rets)
        out["rules"][rid] = {
            "name": DECISION_RULES.get(rid, ""),
            "semantic_sign": SEMANTIC_SIGN.get(rid, 0.0),
            "n": len(rets),
            "mean": round(m, 4),
            "median": round(median(rets), 4),
            "win_rate": round(sum(1 for x in rets if x > 0) / len(rets), 4),
            # 超额：正 = 该规则命中的票次日表现好于全样本
            "edge": round(m - base, 4),
            "n_raw": len(per_rule_raw.get(rid, [])),
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="逐条规则的方向有效性检验")
    ap.add_argument("--limit-days", type=int, default=4)
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    iv_dir = ROOT / "var" / "iv"
    days = sorted(p.stem for p in iv_dir.glob("*.parquet"))[-args.limit_days:]
    if not days:
        raise SystemExit(f"没有区间扫描落盘数据：{iv_dir}")

    res = analyze(days)
    print("=" * 84)
    print(f"逐条规则方向检验（{len(days)} 个交易日，样本 {res['n_samples']}，"
          f"基线 {res['baseline_mean']:+.3f}%）")
    print("=" * 84)
    print(f"  {'规则':<5}{'名称':<20}{'语义':>6}{'样本':>7}{'均值%':>9}{'中位%':>9}"
          f"{'胜率':>8}{'超额':>9}  判定")
    rows = sorted(res["rules"].items(), key=lambda kv: -kv[1]["n"])
    for rid, v in rows:
        # 语义与实测是否一致
        sem = v["semantic_sign"]
        edge = v["edge"]
        if sem == 0:
            judge = "语义中性"
        elif edge == 0:
            judge = "—"
        elif (sem > 0) == (edge > 0):
            judge = "✅ 一致"
        else:
            judge = "❌ 相反"
        print(f"  {rid:<5}{v['name']:<20}{sem:>+6.1f}{v['n']:>7}{v['mean']:>9.3f}"
              f"{v['median']:>9.3f}{v['win_rate']:>8.1%}{edge:>+9.3f}  {judge}")

    bad = [(rid, v) for rid, v in rows
           if v["semantic_sign"] != 0 and v["edge"] != 0
           and (v["semantic_sign"] > 0) != (v["edge"] > 0) and v["n"] >= 100]
    print("\n-- 语义与实测相反（样本 ≥100）--")
    if bad:
        for rid, v in bad:
            print(f"  {rid} {v['name']}: 语义 {v['semantic_sign']:+.1f}，"
                  f"实测超额 {v['edge']:+.3f}%（n={v['n']}）")
        print("  → 这些规则的方向表**需要复核**，不能只按语义定。")
    else:
        print("  无")
    print("\n注意：超额为「该规则样本均值 − 全样本均值」，"
          "受当日整体行情影响；样本天数少时只能当提示，不能当定论。")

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
