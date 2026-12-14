"""区间表与阈值表校验（M0 验收项）。

对应 docs/02 §5「边界契约」与 docs/decisions.yaml DEC-10 / DEC-12 / DEC-13 / DEC-20 / DEC-21。
"""
from __future__ import annotations

import pytest

from kagent.scanner_core.config import (
    Interval,
    _GRID,
    _load_yaml,
    _parse_time,
    load_interval_table,
    load_thresholds,
    validate_interval_table,
)


# ─────────────────────────── 区间表 ───────────────────────────
def test_table_loads_and_is_contiguous():
    table = load_interval_table()
    assert [iv.code for iv in table] == ["PRE", "O1", "O2", "O3", "M1", "M2", "A1", "A2", "A3", "POST"]
    assert [iv.idx for iv in table] == list(range(len(table)))


def test_table_starts_at_auction_and_ends_after_close():
    table = load_interval_table()
    assert table[0].start.strftime("%H:%M") == "09:15"
    assert table[-1].end.strftime("%H:%M") == "15:30"


def test_declared_lunch_gap_is_allowed_but_undeclared_gap_is_not():
    maker = lambda s, e, c, i=0: Interval(i, c, _parse_time(s), _parse_time(e))
    table = [maker("09:30", "11:30", "M"), maker("13:00", "15:00", "A", 1)]
    with pytest.raises(ValueError, match="空洞"):
        validate_interval_table(table)
    validate_interval_table(table, gaps=[(690, 780)])   # 声明午休后合法


def test_overlap_is_rejected():
    maker = lambda s, e, c, i: Interval(i, c, _parse_time(s), _parse_time(e))
    table = [maker("09:30", "10:30", "A", 0), maker("10:00", "11:30", "B", 1)]
    with pytest.raises(ValueError, match="重叠"):
        validate_interval_table(table)


def test_idx_must_be_dense():
    maker = lambda s, e, c, i: Interval(i, c, _parse_time(s), _parse_time(e))
    with pytest.raises(ValueError, match="idx"):
        validate_interval_table([maker("09:30", "10:30", "A", 0), maker("10:30", "11:30", "B", 2)])


def test_interval_boundaries_are_left_closed_right_open():
    """区间 i 的分钟集合 = [start, end)：不能出现同一分钟被两个区间包含。"""
    table = load_interval_table()
    counts: dict[str, int] = {}
    for iv in table:
        cursor = iv.start
        while cursor.strftime("%H:%M") != iv.end.strftime("%H:%M"):
            label = cursor.strftime("%H:%M")
            counts[label] = counts.get(label, 0) + 1
            h, m = divmod(cursor.hour * 60 + cursor.minute + 1, 60)
            cursor = cursor.replace(hour=h, minute=m)
    dup = {k: v for k, v in counts.items() if v > 1}
    assert dup == {}, f"分钟被重复归属：{dup}"


# ─────────────────────────── 关键区间的设计事实 ───────────────────────────
def test_a3_is_its_own_interval():
    """DEC-12：尾盘必须独立成区间，不能并入 A2。"""
    table = {iv.code: iv for iv in load_interval_table()}
    assert table["A3"].start.strftime("%H:%M") == "14:30"
    assert table["A3"].end.strftime("%H:%M") == "15:00"
    assert table["A2"].end.strftime("%H:%M") == "14:30"


def test_open30_boundary_lands_on_10_00():
    """手册 open30 验证点必须正好落在某个区间边界上。"""
    table = {iv.code: iv for iv in load_interval_table()}
    assert table["O3"].end.strftime("%H:%M") == "10:00"


def test_m2_is_weakest_interval_by_config():
    """DEC-13：M2 只允许 M1 级产出。"""
    raw = _load_yaml(__import__("kagent.scanner_core.config", fromlist=["SCANNER_YAML"]).SCANNER_YAML)
    levels = {r["code"]: r["level"] for r in raw["intervals"]}
    assert levels["M2"] == "M1"
    assert levels["O3"] == "O"


# ─────────────────────────── 阈值表 ───────────────────────────
def test_thresholds_load_and_are_marked_uncalibrated():
    th = load_thresholds()
    assert th["calibration"]["status"] in {"uncalibrated", "calibrated"}
    assert th["calibration"]["status"] == "uncalibrated" or th["calibration"]["date"]


def test_threshold_grid_rule_rejects_off_grid_z():
    """DEC-21：禁止「缩量阈值=0.68」式精调。"""
    bad = {"calibration": {"status": "uncalibrated"}, "volume": {"z_min": 0.68}}
    with pytest.raises(ValueError, match="网格"):
        load_thresholds(bad)


def test_threshold_grid_rule_accepts_on_grid_z():
    good = {"calibration": {"status": "uncalibrated"}, "volume": {"z_min": -0.8, "z_max": 2.0}}
    assert load_thresholds(good)["volume"]["z_min"] == -0.8


def test_every_grid_point_is_rational():
    """网格点必须是小数位 <=1 的「整」数，防止换一个人就变成 1.51。"""
    for v in _GRID:
        assert round(v, 1) == v