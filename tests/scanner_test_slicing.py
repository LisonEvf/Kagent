"""机制突变子段与切分方法（07 文档 / DEC-56 ~ DEC-61）。

这里测试的每一条都对应一个「用真实数据纠正过的错误假设」，防止后人把错的做法改回来。
"""
from __future__ import annotations

import pytest

from kagent.scanner_core.config import (
    _load_yaml,
    load_interval_table,
    load_sub_segments,
    minute_to_interval,
    SCANNER_YAML,
)


# ───────────────────────── 收盘集合竞价剥离（DEC-61） ─────────────────────────
def test_close_auction_is_excluded_from_a3_baseline():
    subs = {s.code: s for s in load_sub_segments()}
    assert "CLOSE_AUCTION" in subs
    seg = subs["CLOSE_AUCTION"]
    assert seg.interval == "A3"
    assert seg.start.strftime("%H:%M") == "14:57"
    assert seg.end.strftime("%H:%M") == "15:00"
    assert seg.exclude_from_baseline is True
    # 尾盘类规则必须排除竞含量，否则会误判「尾盘放量拉升」
    assert "32" in seg.exclude_from_rules
    assert "33" in seg.exclude_from_rules


def test_minute_lookup_flags_close_auction():
    table = load_interval_table()
    subs = load_sub_segments()
    assert minute_to_interval(table, "14:30", subs) == ("A3", None)
    assert minute_to_interval(table, "14:56", subs) == ("A3", None)
    assert minute_to_interval(table, "14:57", subs) == ("A3", "CLOSE_AUCTION")
    assert minute_to_interval(table, "14:59", subs) == ("A3", "CLOSE_AUCTION")


def test_sub_segment_must_sit_inside_its_interval():
    bad = _load_yaml(SCANNER_YAML)
    bad["sub_segments"] = [{"code": "X", "interval": "A3", "start": "14:00", "end": "15:00"}]
    with pytest.raises(ValueError, match="必须完整落在区间"):
        load_sub_segments(bad)


def test_sub_segment_rejects_unknown_interval():
    bad = _load_yaml(SCANNER_YAML)
    bad["sub_segments"] = [{"code": "X", "interval": "A9", "start": "14:57", "end": "15:00"}]
    with pytest.raises(ValueError, match="不存在的区间"):
        load_sub_segments(bad)


# ───────────────────────── 价格口径（DEC-58 / DEC-59） ─────────────────────────
def test_price_series_default_is_diff_vwap():
    cfg = _load_yaml(SCANNER_YAML)
    ps = cfg["price_series"]
    assert ps["primary"] == "diff_vwap", "末笔价噪声放大 3.8×，默认不允许用末笔价"
    assert ps["last_price_use"] == "cross_check_only"


def test_interval_extreme_needs_volume_support():
    cfg = _load_yaml(SCANNER_YAML)
    assert cfg["price_series"]["extreme_min_vol_multiple"] >= 1.0


# ───────────────────────── 最小区间粒度（DEC-57） ─────────────────────────
def test_min_interval_is_five_minutes():
    """1 分钟噪声与信号同阶，最小评估区间不得低于 5 分钟。"""
    cfg = _load_yaml(SCANNER_YAML)
    assert cfg["price_series"]["min_interval_minutes"] >= 5
    table = load_interval_table()
    for iv in table:
        if iv.code in {"PRE", "POST"}:
            continue
        assert iv.minutes >= 5, f"{iv.code} 小于最小评估区间"


# ───────────────────────── 不采用拐点切分（DEC-56） ─────────────────────────
def test_interval_table_is_fixed_and_not_data_driven():
    """区间表必须完全来自配置，不含任何「当日计算」的余地。"""
    raw = _load_yaml(SCANNER_YAML)
    for row in raw["intervals"]:
        assert isinstance(row["start"], str) and ":" in row["start"]
        assert isinstance(row["end"], str) and ":" in row["end"]


def test_breakpoint_rejection_is_documented():
    """被否证的方案必须留在文档里，避免后人重做。"""
    cfg = _load_yaml(SCANNER_YAML)
    note = cfg["intervals_meta"]["note"]
    assert "拐点" in note
    assert "30.7" in note or "DEC-56" in note