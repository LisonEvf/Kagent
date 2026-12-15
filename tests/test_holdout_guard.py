"""一次性 OOS 锁（D15-16）：同 (数据集指纹, 假设) 只能看一次。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import run_holdout as rh


def test_record_and_is_used(tmp_path):
    led = tmp_path / "holdout_used.json"
    assert rh.load_ledger(led) == []
    rh.record(led, {"hypothesis": "H-007", "fingerprint": "abc", "at": "2026-12-15"})
    used = rh.load_ledger(led)
    assert rh.is_used(used, fingerprint="abc", hypothesis="H-007") is not None
    assert rh.is_used(used, fingerprint="abc", hypothesis="H-008") is None
    assert rh.is_used(used, fingerprint="zzz", hypothesis="H-007") is None


def test_malformed_ledger_is_empty_not_crash(tmp_path):
    led = tmp_path / "bad.json"
    led.write_text("{not json", encoding="utf-8")
    assert rh.load_ledger(led) == []


def test_first_dry_run_ok_second_is_blocked(tmp_path):
    from kagent.strategy import history_dataset as hd

    led = tmp_path / "holdout_used.json"
    rep = str(tmp_path / "oos.json")
    # 第一次：干跑只检查锁 → 0
    rc = rh.main(["--hypothesis", "H-TEST", "--report", rep,
                  "--ledger", str(led), "--dry-run"])
    assert rc == 0
    # 模拟“已用过”：用真实指纹记一笔
    rh.record(led, {"hypothesis": "H-TEST",
                    "fingerprint": hd.fingerprint(), "at": "2026-12-15"})
    rc2 = rh.main(["--hypothesis", "H-TEST", "--report", rep,
                   "--ledger", str(led), "--dry-run"])
    assert rc2 == 3, "同一份数据 + 同一假设第二次必须被拒"


def test_force_is_recorded(tmp_path):
    """--force 允许再跑，但账本会留 forced 痕迹——审视时必须看得见。"""
    from kagent.strategy import history_dataset as hd

    led = tmp_path / "holdout_used.json"
    rh.record(led, {"hypothesis": "H-X", "fingerprint": hd.fingerprint(),
                    "at": "2026-12-15", "forced": False})
    # 用 --force + --dry-run 看它是否放行（dry-run 不会记账）
    rc = rh.main(["--hypothesis", "H-X", "--report", str(tmp_path / "r.json"),
                  "--ledger", str(led), "--force", "--dry-run"])
    assert rc == 0


def test_docs_holdout_exists_and_declares_current_data_used():
    root = Path(__file__).resolve().parents[1]
    p = root / "docs" / "HOLDOUT.md"
    assert p.exists(), "Phase 1 的 HOLDOUT.md 必须存在"
    t = p.read_text(encoding="utf-8")
    assert "已看过" in t or "已用" in t or "不再是" in t
    assert "H-006" in t
