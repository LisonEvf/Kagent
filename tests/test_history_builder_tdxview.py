"""历史日线数据集切到 tdxview canonical 仓库的 builder 冒烟（2026-12-24）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kagent.data import tdxview_bridge as tv


@pytest.mark.skipif(not tv.available(), reason="tdxview canonical 仓库未迁入")
def test_build_from_tdxview_smoke(tmp_path):
    from scripts.build_history_dataset import _build_from_tdxview

    args = SimpleNamespace(out=str(tmp_path), days=3, limit=2)
    _build_from_tdxview(args)
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["source"].startswith("tdxview canonical md.bar")
    assert meta["canonical_days"] == 3 and meta["trading_days"] == 3
    assert meta["stocks_saved"] == 2
    # canonical 已补到 2026-12-24：最近 3 个交易日 = 12-22..12-24
    assert meta["first"] == "2026-12-22" and meta["last"] == "2026-12-24"
    files = sorted((tmp_path / "kline").glob("*.jsonl"))
    assert len(files) == 2
    row = json.loads(files[0].read_text(encoding="utf-8").splitlines()[0])
    assert {"d", "o", "h", "l", "c", "v", "amount"} <= set(row)
