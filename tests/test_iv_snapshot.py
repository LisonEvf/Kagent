"""基线快照与模拟回放验收（融合方案 §11）。

快照的核心主张：**回补算完的结构可以替代长期保留原始分钟明细**。
这里验证三件事：

1. 快照能建、能读、体积远小于原始明细；
2. 从快照算出的基线与从原始明细算出的**同口径**（μ/σ/n_valid 一致）；
3. 快照不可回溯 —— 换了区间切分必须重建（这是它的代价，要写测试让人知道）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def _minute_times(n: int = 240):
    """生成 240 个合法交易时刻：09:30–11:29 + 13:00–14:59。

    ⚠️ 必须用真实时刻：``build_day_bars`` 按 ``minute_index`` 解析，
    非法时刻会被整条丢弃（表现为快照矩阵全 0）。
    """
    from datetime import time

    out = []
    for i in range(n):
        if i < 120:
            h, m = divmod(9 * 60 + 30 + i, 60)
        else:
            h, m = divmod(13 * 60 + (i - 120), 60)
        out.append(time(h, m))
    return out


def _write_day(path, syms, vol_of):
    """写一个符合数仓 schema 的最小日文件。"""
    rows = []
    for sym in syms:
        v = vol_of(sym)
        for t in _minute_times():
            rows.append({"symbol_key": sym, "time": t, "price": 10.0,
                         "vol": v, "avg": 10.0})
    pd.DataFrame(rows).to_parquet(path, index=False)


@pytest.fixture()
def snap_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IV_SNAPSHOT_DIR", str(tmp_path / "snap"))
    return tmp_path


def test_snapshot_build_and_load(snap_dir, monkeypatch):
    import pyarrow.parquet as pq

    from kagent.ivchannel import snapshot

    src = snap_dir / "intraday"
    src.mkdir()
    for d in ("2026-11-10", "2026-11-11", "2026-11-12"):
        _write_day(src / f"{d}.parquet", ("SZ.000001", "SZ.000002"), lambda s: 100.0)

    info = snapshot.build_snapshot("2026-11-13", intraday_dir=src, lookback=20)
    assert info["n_symbols"] == 2
    assert info["iv_codes"] == ["O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3"]
    assert info["source_hdays"] == ["2026-11-10", "2026-11-11", "2026-11-12"]
    assert info["size_mb"] < 1.0

    snap = snapshot.load_snapshot("2026-11-13")
    assert snap is not None
    assert snap["symbols"] == ["SZ.000001", "SZ.000002"]
    assert snap["vol_matrix"].shape == (3, 2, 8)


def test_snapshot_excludes_future_days(snap_dir):
    """快照只能用 hday 之前的数据（铁律 B2）。"""
    from datetime import time

    from kagent.ivchannel import snapshot

    src = snap_dir / "intraday"
    src.mkdir()
    for d in ("2026-11-10", "2026-11-11", "2026-11-13"):
        _write_day(src / f"{d}.parquet", ("SZ.000001",), lambda s: 100.0)

    info = snapshot.build_snapshot("2026-11-12", intraday_dir=src)
    assert "2026-11-13" not in info["source_hdays"], "未来日期不得进入快照"


def test_snapshot_baseline_matches_raw_baseline(snap_dir):
    """从快照算的 μ/σ/n_valid 必须与从原始明细算的一致（同口径）。"""
    from datetime import time

    from kagent.ivchannel import snapshot

    src = snap_dir / "intraday"
    src.mkdir()
    vols = {"SZ.000001": 100.0, "SZ.000002": 200.0}
    for d in ("2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-16"):
        _write_day(src / f"{d}.parquet", tuple(vols), lambda s: vols[s])

    snapshot.build_snapshot("2026-11-17", intraday_dir=src, lookback=20)
    snap = snapshot.load_snapshot("2026-11-17")
    bl = snapshot.baselines_from_snapshot(snap, "M1")

    b = bl["SZ.000001"]
    assert b.n_valid == 5
    assert b.source == "snapshot"
    # M1 = 60 分钟 × 100 手
    assert b.mu == pytest.approx(60 * 100.0)
    assert b.sigma == pytest.approx(0.0), "每天量相同 → σ=0"


def test_snapshot_is_not_retroactive(snap_dir):
    """快照不可回溯：区间列表固定，改切分必须重建（这是代价，不是 bug）。"""
    from kagent.ivchannel import snapshot

    # 用非零量（零量会被当作停牌剔除，那是正确行为）
    snap = {"symbols": ["A"], "iv_codes": ["O1", "M1"],
            "vol_matrix": np.full((2, 1, 2), 1000.0)}
    assert snapshot.baselines_from_snapshot(snap, "M1")
    assert snapshot.baselines_from_snapshot(snap, "A3") == {}, \
        "快照里没有的区间应返回空，而不是编一个出来"


def test_snapshot_zero_volume_is_suspension(snap_dir):
    """全零 = 停牌，必须剔除而不是当成 0 量参与统计（DEC-18）。"""
    from kagent.ivchannel import snapshot

    snap = {"symbols": ["A"], "iv_codes": ["M1"],
            "vol_matrix": np.zeros((3, 1, 1))}
    assert snapshot.baselines_from_snapshot(snap, "M1") == {}
    assert snapshot.build_snapshot  # 模块可用


def test_snapshot_prune_is_opt_in():
    """删除原始明细必须显式开启（默认保留，以便回溯）。"""
    import os

    from kagent.ivchannel import snapshot

    old = os.environ.pop("IV_SNAPSHOT_ONLY", None)
    try:
        assert snapshot.should_prune_raw() is False, "默认不得删原始数据"
        os.environ["IV_SNAPSHOT_ONLY"] = "1"
        assert snapshot.should_prune_raw() is True
    finally:
        os.environ.pop("IV_SNAPSHOT_ONLY", None)
        if old is not None:
            os.environ["IV_SNAPSHOT_ONLY"] = old