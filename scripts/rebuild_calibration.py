"""用**有效且唯一**结案重建置信度校准样本（D15-25 / Round 2 去重）。

旧实现逐行读 seal，4 张卡×3 条重复会被记 12 次，把 n=12 撑到 24、命中率
66.7%→83.3%（ECE 反而 0.3934→0.4615）。现在只取 ``verdict_ledger.unique_seals``
（排除 invalid + 按 (as_of, card_id) 去重），样本才代表独立判断卡。

1. 取唯一有效 seal（invalid 标记的测试夹具/坏数据日不进样本）；
2. 用其 ``(confidence, outcome == confirmed)`` 重建 ``structure`` 校准样本；
3. 旧文件先备份为 ``calibration.pre_round2.json`` 再写入。

用法：``python -m scripts.rebuild_calibration [--dry-run]``
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from kagent.config import settings
from kagent.live import verdict_ledger as vl
from kagent.metrics.calibration import CalibrationStore


def _valid_samples() -> list[tuple[float, bool]]:
    out: list[tuple[float, bool]] = []
    for r in vl.unique_seals():
        oc = str(r.get("outcome") or "")
        if oc not in (vl.OUTCOME_CONFIRMED, vl.OUTCOME_FALSIFIED):
            continue
        try:
            conf = float(r.get("confidence"))
        except (TypeError, ValueError):
            continue
        if not (0.0 <= conf <= 1.0):
            continue
        out.append((conf, oc == vl.OUTCOME_CONFIRMED))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    path = Path(settings.calibration_store_path)
    samples = _valid_samples()
    print(f"有效 seal 校准样本 {len(samples)} 条："
          f"{[(round(c, 3), ok) for c, ok in samples]}")
    old = None
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            print(f"旧文件 n={ {k: len(v) for k, v in (old.get('samples') or {}).items()} } "
                  f"saved_at={old.get('saved_at')}")
        except (OSError, json.JSONDecodeError):
            old = None
    if args.dry_run:
        return 0

    if path.exists():
        bak = path.with_name("calibration.pre_round2.json")
        if not bak.exists():
            shutil.copy2(path, bak)
            print(f"旧文件已备份 -> {bak.name}")
    store = CalibrationStore()          # 空库（不加载旧样本）
    for conf, ok in samples:
        store.record("structure", conf, ok)
    store.path = str(path)
    store.save()
    print(f"已重建 {path}（n={store.n_samples('structure')}）")
    print("calibration_ece:", store.calibration_ece("structure"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
