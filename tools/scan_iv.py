"""区间扫描产线：把真实分时算成区间规则命中并落库（var/iv/{hday}.parquet）。

用法：
    python tools/scan_iv.py                          # 最新交易日，全部边界
    python tools/scan_iv.py --day 2026-12-11         # 指定单日，全部边界
    python tools/scan_iv.py --days 5                 # 最近 5 个交易日
    python tools/scan_iv.py --day 2026-12-11 --iv M1,O3   # 只跑指定区间

## 为什么要这个脚本（而不是等盘中 job）

Kagent 的 ``iv_scan`` job 只在**盘中**到边界触发。跑历史日、补漏、或在非交易日
造出一份可回顾的样本，都需要一次性入口。本脚本走的是**同一条链路**：
同一套 ``IvScanner.scan_boundary`` → ``get_backend()`` → ``ivchannel.store``，
不另写第二套计算口径（那正是 scanner 融合方案 R9 要防的事）。

## 计算层从哪来

``get_backend()`` 探测 ``kagent.scanner_core``（bars/baseline/features/rules/iv_backend），
它**就在本仓库里**（``kagent/scanner_core/``），``pip install -e .`` 之后即可用，
不需要再配 ``PYTHONPATH`` 指向外部 scanner 仓库。

找不到时脚本**直接报错退出**，不会静默产出空结果——空结果与「没跑」在 UI 上
必须能区分（见 scan.py 里 ``backend_missing`` 的设计）。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _parse_ivs(arg: str | None) -> list[tuple[int, int, str]] | None:
    """``M1,O3`` → 只保留这些区间的边界；None = 全部。"""
    if not arg:
        return None
    from kagent.ivchannel.clock import default_clock

    clock = default_clock()
    want = {s.strip().upper() for s in arg.split(",") if s.strip()}
    out = []
    for b in clock.boundary_jobs():
        if b[2].upper() in want:
            out.append(b)
    unknown = want - {b[2].upper() for b in out}
    if unknown:
        raise SystemExit(f"未知区间：{', '.join(sorted(unknown))}")
    return out


def _trading_days(n: int) -> list[str]:
    """最近 n 个**有本地分时**的交易日（从数仓实际文件倒推，不靠日历猜）。"""
    from kagent.ivchannel.coverage import intraday_dir

    days = sorted((p.stem for p in intraday_dir().glob("*.parquet")), reverse=True)
    return days[:n]


def main() -> int:
    ap = argparse.ArgumentParser(description="区间扫描产线（真实分时 → 规则命中 → 落库）")
    ap.add_argument("--day", help="单个交易日 YYYY-MM-DD（缺省=最新有分时的一天）")
    ap.add_argument("--days", type=int, help="最近 N 个交易日")
    ap.add_argument("--iv", help="只跑这些区间，如 M1,O3（缺省=全部 9 个边界）")
    ap.add_argument("--quiet", action="store_true", help="只打印每边界一行结果")
    args = ap.parse_args()

    # 计算层必须在动手前就确认可用，避免跑一半才发现是空跑
    from kagent.ivchannel.scan import IvScanner, get_backend
    from kagent.ivchannel.clock import default_clock

    backend = get_backend()
    if backend is None:
        print(
            "[iv] 计算层不可用：找不到 kagent.scanner_core（bars/baseline/features/rules）。\n"
            f"     计算层随本仓库发布（{ROOT / 'kagent' / 'scanner_core'}），"
            "通常是没装成可导入包：\n"
            f"     cd {ROOT} && pip install -e .",
            file=sys.stderr,
        )
        return 2

    if args.days:
        days = _trading_days(args.days)
    elif args.day:
        days = [args.day]
    else:
        days = _trading_days(1)
    if not days:
        print("[iv] 没有可用的分时交易日（检查数仓目录）", file=sys.stderr)
        return 2

    boundaries = _parse_ivs(args.iv) or default_clock().boundary_jobs()

    print(f"[iv] backend={backend.name}  days={', '.join(days)}  boundaries={len(boundaries)}")
    scanner = IvScanner(default_clock(), backend=backend)

    total_hits = 0
    failed: list[str] = []
    for day in days:
        for hh, mm, code in boundaries:
            t0 = time.perf_counter()
            try:
                meta = scanner.scan_boundary(hday=day, boundary=(hh, mm, code))
            except Exception as exc:  # noqa: BLE001 - 单边界失败不拖垮整天
                failed.append(f"{day} {code}: {exc}")
                print(f"  XX {day} {code}  {type(exc).__name__}: {exc}")
                continue
            status = meta.get("status")
            hits = int(meta.get("n_hits") or 0)
            total_hits += hits
            secs = time.perf_counter() - t0
            # 只用 ASCII 标记：Windows 控制台默认 GBK，输出 ✓/✗ 会直接 UnicodeEncodeError
            mark = "OK" if status == "ok" else "!!"
            line = f"  {mark} {day} {code:>2}  hits={hits:<6} {status:<14} {secs:5.1f}s"
            if status != "ok" and meta.get("note"):
                line += f"  ({meta['note']})"
            print(line, flush=True)

    print(f"\n[iv] 完成：{len(days)} 天 × {len(boundaries)} 边界，命中合计 {total_hits} 条")
    if failed:
        print(f"[iv] 失败 {len(failed)} 个边界：", file=sys.stderr)
        for f in failed:
            print("   ", f, file=sys.stderr)
        return 1

    # 落库结果复核：条数与命中要对得上（「落盘条数 == 展示条数」，G3）
    from kagent.ivchannel import store

    for day in days:
        try:
            rows = store.read_day(day)
        except Exception:  # noqa: BLE001 - 复核失败不影响已完成的结果
            continue
        print(f"[iv] {day} 落库 {len(rows)} 行")

    return 0


if __name__ == "__main__":
    os.environ.setdefault("IV_QUIET", "1" if "--quiet" in sys.argv else "0")
    raise SystemExit(main())
