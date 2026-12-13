"""把产线扫出的区间命中裁成「小体积样本」，供仓库内置演示与回归。

用法：
    python tools/export_iv_sample.py                       # 最近 3 天，每区间 150 条
    python tools/export_iv_sample.py --days 5 --per-iv 200
    python tools/export_iv_sample.py --day 2026-12-11 --out data/iv_sample

## 为什么要分层采样（而不是简单「取前 N」）

真实产线一天 5.6 万行 / 2.8 MB，三天 8 MB——不适合进仓库，但**又必须让别人
clone 下来就能看到真实形态的数据**（否则界面永远停在空态，README 的截图对不上）。

第一版按「每区间 strength 前 150」采样，结果 **14 条规则只剩 5 条**：
因为很多规则的 strength 是**固定值**（``20``=0.35、``6★``=0.35~0.40、``19``=0.45），
纯按强度排序时它们被少数高强度规则整片挤掉。样本里看不到这些规则，
就等于抹掉了「区间主导规则不同」这一核心结论。

所以改成**按 (区间, 规则) 分层**：每个组合都保留头部。这样规则数与区间数都保真，
代价只是每个组合条数变少。

## 采样不能破坏的事实

1. **只取有规则命中的行**（``rule_id`` 非空）。纯向量快照行没有 rule_id，
   它们对「区间命中」这个语义没有意义，且占了近一半体积。
2. **不做「是否有效 / 是否被 Kagent 采用」的筛选**（G3）；``entered_kagent`` 原样保留。
   这里唯一的裁剪是为了体积，且按 (区间,规则) 均匀分配，不偏向任何一类。
3. **meta 跟着样本一起写**：UI 靠 meta 判断「这一天跑过没有」，
   缺了 meta 会把有数据的样本显示成「未扫描」。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sample_day(df, per_iv: int):
    """按 (区间, 规则) 分层：每个组合保留 strength 最高的若干条。

    每个区间的总预算 ``per_iv`` 按该区间**出现的规则数**均分，
    保证小样本规则（如 ``12`` 全天只有 21 条）不会被大样本规则挤掉，
    同时区间总条数不超过 ``per_iv``。
    """
    hits = df[df["rule_id"].astype(str).str.len() > 0]
    if hits.empty:
        return hits

    # tie-break 用 sym，保证同样输入永远得到同样样本（可复现）
    ordered = hits.sort_values(
        ["iv_code", "rule_id", "strength", "sym"], ascending=[True, True, False, True]
    )
    parts = []
    for iv_code, g in ordered.groupby("iv_code", sort=True):
        n_rules = g["rule_id"].nunique()
        # 至少给每条规则留 1 条，否则「这条规则存在」这件事在样本里就消失了
        per_rule = max(1, per_iv // max(1, n_rules))
        parts.append(g.groupby("rule_id", sort=True, group_keys=False).head(per_rule))
    out = pd_concat(parts)
    return out.sort_values(["iv_code", "rule_id", "strength", "sym"],
                           ascending=[True, True, False, True]).reset_index(drop=True)


def pd_concat(parts):
    import pandas as pd

    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def main() -> int:
    ap = argparse.ArgumentParser(description="导出区间命中小体积样本")
    ap.add_argument("--day", help="单个交易日 YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=3, help="取最近 N 天（默认 3）")
    ap.add_argument("--per-iv", type=int, default=600,
                    help="每个区间的总条数预算（按该区间的规则数均分，默认 600）")
    ap.add_argument("--out", default="data/iv_sample", help="输出目录")
    ap.add_argument("--src", default=None, help="源目录（缺省 var/iv）")
    args = ap.parse_args()

    import pandas as pd

    src = Path(args.src) if args.src else ROOT / "var" / "iv"
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    files = sorted(src.glob("*.parquet"), reverse=True)
    if not files:
        print(f"[sample] 源目录没有扫描结果：{src}", file=sys.stderr)
        print("[sample] 先跑 python tools/scan_iv.py --days 3", file=sys.stderr)
        return 2
    if args.day:
        files = [f for f in files if f.stem == args.day]
        if not files:
            print(f"[sample] 没有 {args.day} 的扫描结果", file=sys.stderr)
            return 2
    else:
        files = files[: args.days]

    total = 0
    for f in files:
        day = f.stem
        df = pd.read_parquet(f)
        keep = sample_day(df, args.per_iv)
        if keep.empty:
            print(f"  {day} 无规则命中，跳过")
            continue
        target = out / f"{day}.parquet"
        keep.to_parquet(target, index=False)
        total += len(keep)

        # meta 一起复制：UI 靠它判断这一天是否跑过
        meta_src = src / f"{day}_meta.json"
        if meta_src.exists():
            meta = json.loads(meta_src.read_text(encoding="utf-8"))
            (out / f"{day}_meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
            )

        kb = round(target.stat().st_size / 1024, 1)
        print(f"  {day}  {len(df):>6} → {len(keep):>5} 行  {kb:>6.1f} KB")

    size_kb = sum(p.stat().st_size for p in out.glob("*.parquet")) / 1024
    print(f"\n[sample] {len(files)} 天，合计 {total} 行，{size_kb:.0f} KB → {out}")
    print("[sample] 验证：IV_OUT_DIR 指向该目录后启动后端，区间扫描页即可看到真实命中")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
