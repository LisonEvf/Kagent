"""用**有效**结案重建置信度校准样本（D15-25，Stage 3 前置）。

背景：``data/calibration.json`` 的 5 条全是 ``(0.4, true)`` —— 对不上任何一条
seal 的 confidence（0.3~0.9），是 D12-14 接线时的手工冒烟残留，不是结案样本
（``saved_at=2026-12-14T22:04``，最后一次 seal 是 09:15）。本脚本：

1. 取 ``verdict_ledger`` 的有效 seal（排除 invalid 标记的测试夹具/坏数据）；
2. 用它们的 ``(confidence, outcome == confirmed)`` 重建 ``structure`` 校准样本；
3. 备份旧文件到 ``data/calibration.pre_d1525.json`` 后写入。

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
    inv = vl.invalid_ids()
    out: list[tuple[float, bool]] = []
    for r in vl.records(limit=5000):
        if r.get("kind") != "seal":
            continue
        if str(r.get("card_id") or "") in inv:
            continue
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
        bak = path.with_name("calibration.pre_d1525.json")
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
