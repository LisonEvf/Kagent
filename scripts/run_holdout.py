"""一次性 OOS 的锁（D15-16）。

## 为什么有它

「看了就作废」这件事靠自觉是做不到的 —— D15-14 刚刚发生过：我在提议冻结
DEV/OOS 的同一轮里就把它算了、看了。**数据一旦被看过，就不再是 holdout。**

这个脚本是机械的闸门：

1. 用数据集指纹 ``history_dataset.fingerprint()`` + 假设 id 作为键；
2. 第一次允许跑 ``run_backtest``；跑完把「假设 / 指纹 / 时间 / 报告 sha / 关键数字」
   写进 ``var/holdout_used.json``；
3. 同 (指纹, 假设) 第二次 → **拒绝**（退出码 3）。要再跑必须 ``--force``，并把
   ``forced: true`` 留痕 —— 这样后人能从账本看出这是“看过又看”。

用法（其余参数原样透传给 scripts.run_backtest）::

    python scripts/run_holdout.py --hypothesis H-007 --report var/oos_h007.json \
        --start 2026-12-16 --end 2027-06-30 --plan-source judgement \
        --benchmark --cost-bps 15 --commission-bps 3 --stamp-bps 5

注意：**当前 325 日的数据集已经被看过**（H-006 的 DEV/OOS 切分）。新 OOS 只能来自
尚未看到的数据：未来数据，或新抓的历史（抓之前就预注册）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = ROOT / "docs" / "holdout_used.json"


def load_ledger(path: Path | str = DEFAULT_LEDGER) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def is_used(ledger: list[dict], *, fingerprint: str, hypothesis: str) -> dict | None:
    """返回同 (指纹, 假设) 的既有记录，没有则 None。"""
    for e in ledger:
        if (e.get("fingerprint") == fingerprint
                and e.get("hypothesis") == hypothesis):
            return e
    return None


def record(path: Path | str, entry: dict) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ledger = load_ledger(p)
    ledger.append(entry)
    p.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _report_sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一次性 OOS 锁")
    ap.add_argument("--hypothesis", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--force", action="store_true",
                    help="明知已用过还要再跑 → 账本记 forced=true")
    ap.add_argument("--dry-run", action="store_true", help="只检查锁/打印命令，不跑")
    args, rest = ap.parse_known_args(argv)

    from kagent.strategy import history_dataset as hd

    fp = hd.fingerprint()
    hit = is_used(load_ledger(args.ledger), fingerprint=fp,
                  hypothesis=args.hypothesis)
    if hit is not None and not args.force:
        print(f"❌ 已用过：{args.hypothesis} @ 数据集 {fp}（{hit.get('at')}）")
        print("   这份数据对这条假设已经不是 holdout了。要新数据，或 --force 留痕。")
        return 3

    cmd = [sys.executable, "-m", "scripts.run_backtest", *rest,
           "--report", args.report]
    print("将运行：", " ".join(cmd), flush=True)
    if args.dry_run:
        return 0

    rc = subprocess.call(cmd, cwd=str(ROOT))
    if rc != 0:
        print(f"run_backtest 退出码 {rc} —— 不记账")
        return rc

    rp = Path(args.report)
    try:
        doc = json.loads(rp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读报告失败：{exc}")
        return 4
    s = doc.get("summary") or {}
    rob = s.get("robustness") or {}
    ds_info = doc.get("dataset") or {}
    entry = {
        "hypothesis": args.hypothesis,
        "fingerprint": fp,
        "at": datetime.now().isoformat(timespec="seconds"),
        "report": str(rp),
        "report_sha256_16": _report_sha(rp),
        "forced": bool(args.force),
        "n": s.get("filled_n"),
        "expectancy_r_net": s.get("expectancy_r_net"),
        "ci_net_r": rob.get("ci_net_r"),
        "t_net": rob.get("t_net"),
        "window": [ds_info.get("first"), ds_info.get("last")],
        "fingerprint_of_report": ds_info.get("fingerprint"),
    }
    record(args.ledger, entry)
    print(json.dumps(entry, ensure_ascii=False, indent=2))
    print(f"🔒 已记账 → {args.ledger}")
    return 0


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    raise SystemExit(main())

