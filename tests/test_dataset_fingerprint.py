"""数据集指纹（D15-16）：数字必须能追到是哪份数据算的。"""

from __future__ import annotations

import json
from pathlib import Path

from kagent.strategy import history_dataset as hd

ROOT = Path(__file__).resolve().parents[1]


def _mini_dataset(base: Path) -> Path:
    (base / "kline").mkdir(parents=True)
    (base / "kline" / "000001.jsonl").write_text(
        json.dumps({"d": "2026-01-02", "o": 1, "h": 1, "l": 1, "c": 1}) + "\n",
        encoding="utf-8")
    (base / "kline" / "000002.jsonl").write_text(
        json.dumps({"d": "2026-01-02", "o": 2, "h": 2, "l": 2, "c": 2}) + "\n",
        encoding="utf-8")
    (base / "meta.json").write_text(json.dumps({"trading_days": 1}), encoding="utf-8")
    (base / "names.json").write_text(json.dumps({"000001": "甲"}), encoding="utf-8")
    return base


def test_fingerprint_is_stable_and_content_sensitive(tmp_path):
    base = _mini_dataset(tmp_path / "ds")
    a = hd.fingerprint(base)
    assert len(a) == 16 and hd.fingerprint(base) == a
    # 改一笔 k 线 → 指纹必须变
    p = base / "kline" / "000001.jsonl"
    p.write_text(p.read_text(encoding="utf-8").replace('"c": 1', '"c": 9'),
                 encoding="utf-8")
    assert hd.fingerprint(base) != a


def test_fingerprint_covers_names_and_meta(tmp_path):
    base = _mini_dataset(tmp_path / "ds")
    a = hd.fingerprint(base)
    (base / "names.json").write_text(json.dumps({"000001": "乙"}), encoding="utf-8")
    b = hd.fingerprint(base)
    assert b != a
    (base / "meta.json").write_text(json.dumps({"trading_days": 2}), encoding="utf-8")
    assert hd.fingerprint(base) != b


def test_fingerprint_covers_official_board_index(tmp_path):
    """W2：persistence 改用官方概念指数历史后，指纹必须能区分这份输入。"""
    base = _mini_dataset(tmp_path / "ds")
    before = hd.fingerprint(base)
    (base / "board_kline.json").write_text(json.dumps({"boards": {
        "880001": {"bars": [["2026-12-10", 100], ["2026-12-11", 110]]}
    }}), encoding="utf-8")
    assert hd.fingerprint(base) != before


def test_load_attaches_fingerprint_and_describe_exposes_it(tmp_path):
    base = _mini_dataset(tmp_path / "ds")
    ds = hd.load(base)
    assert ds.fingerprint == hd.fingerprint(base)
    info = hd.describe(ds)
    assert info["fingerprint"] == ds.fingerprint
    # describe 的 trading_days 是实测的（不是缺省 meta 的 1）
    assert info["trading_days"] == 1


def test_repo_meta_trading_days_matches_actual():
    """D15-16 修过的坑：meta 曾写 290，实际 K 线 325 天。"""
    if not (ROOT / "data" / "history" / "meta.json").exists():
        return
    ds = hd.load(ROOT / "data" / "history")
    m = ds.meta
    if "trading_days" in m:
        # 不写死天数（数据更新后会变）；只要求 meta 与实际 K 线同源。
        assert m["trading_days"] == len(ds.trading_days) >= 250
        assert m.get("first") == ds.trading_days[0]
        assert m.get("last") == ds.trading_days[-1]
