"""风格切换判据（StyleShift）。

## 这组测试在保护什么

用户反馈「对盘中风格发生切换仍然很迟钝」。旧实现只看概念涨幅排名，
只能说"现在谁涨得多"，说不出"**换人了**"，也没有明确的确认时间点。

判据是三条**同时**成立：
① 旧主线连续 2 个脉冲跌出前 5；② 新线连续 2 个脉冲进入前 3；③ 新线稳定性 ≥ 0.6

为什么必须"连续 2 次"：盘中排名抖动极其频繁，单次跨越几乎天天发生，
只认一次会被噪声牵着走——这正是"迟钝"与"误报"之间的取舍点。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from kagent.live.style_shift import (
    INTO_TOP,
    NEED_STREAK,
    OUT_OF_TOP,
    detect_shift,
    next_check_time,
    rank_history,
)

STABLE = 0.9    # 够硬的新线
WEAK = 0.3      # 不稳定


def _hist(*snaps: list[str]) -> list[list[str]]:
    return list(snaps)


# ---------------------------------------------------------------- 正常切换


def test_shift_detected_when_old_leaves_and_new_arrives():
    """旧主线连跌出前 5 + 新线连进前 3 + 新线稳定 → 判定切换。"""
    hist = _hist(
        # 芯片曾是第 1
        ["芯片", "机器人", "光模块", "PCB", "白酒", "券商"],
        # 芯片掉到第 6（还没出前 5，所以只算"下滑"，不算退位）
        ["机器人", "光模块", "PCB", "白酒", "券商", "芯片", "军工"],
        # 芯片掉到第 6（连第 2 次出前 5）；光模块/PCB/机器人 连续两次在前 3
        ["光模块", "PCB", "机器人", "白酒", "券商", "芯片", "军工"],
    )
    res = detect_shift(hist, {"光模块": STABLE, "PCB": STABLE, "机器人": STABLE})
    assert res.shifted is True
    assert "芯片" in res.from_lines
    assert set(res.to_lines) & {"光模块", "PCB"}
    assert res.next_check
    assert res.suggestion


def test_no_shift_after_single_pulse():
    """只跨越了 1 个脉冲 → **不算**切换（防噪声）。"""
    hist = _hist(
        ["芯片", "机器人", "光模块", "PCB", "白酒", "券商"],
        ["光模块", "PCB", "机器人", "白酒", "券商", "芯片"],   # 只这一次
    )
    res = detect_shift(hist, {"光模块": STABLE, "PCB": STABLE})
    assert res.shifted is False
    assert res.from_lines == []


def test_no_shift_when_new_line_is_unstable():
    """新线稳定性不够 → 不判切换（避免跟着一天凑巧同涨的噪声线走）。"""
    hist = _hist(
        ["芯片", "机器人", "光模块", "PCB", "白酒", "券商"],
        ["光模块", "PCB", "机器人", "白酒", "券商", "芯片"],
        ["光模块", "PCB", "机器人", "白酒", "券商", "芯片"],
    )
    res = detect_shift(hist, {"光模块": WEAK, "PCB": WEAK})
    assert res.shifted is False
    assert any("稳定性" in r for r in res.reasons)


def test_no_shift_when_old_line_still_in_top():
    """旧主线还在前 5 → 只是轮动加剧，不是切换。"""
    hist = _hist(
        ["芯片", "机器人", "光模块", "PCB", "白酒"],
        ["机器人", "光模块", "芯片", "PCB", "白酒"],
        ["光模块", "机器人", "芯片", "PCB", "白酒"],   # 芯片排名 3，仍在头部
    )
    res = detect_shift(hist, {"光模块": STABLE})
    assert res.shifted is False


def test_insufficient_history():
    res = detect_shift([["芯片", "机器人"]], {"芯片": STABLE})
    assert res.shifted is False
    assert any("快照不足" in r for r in res.reasons)


def test_empty_history():
    res = detect_shift([], {})
    assert res.shifted is False


# ---------------------------------------------------------------- 严重度


def test_severity_high_when_old_line_vanishes():
    hist = _hist(
        ["芯片", "机器人", "光模块", "PCB"],
        ["机器人", "光模块", "PCB", "白酒", "券商", "芯片"],
        ["光模块", "PCB", "机器人", "白酒", "券商", "芯片"],
    )
    res = detect_shift(hist, {"光模块": STABLE, "PCB": STABLE})
    assert res.shifted and res.severity == "high"


# ---------------------------------------------------------------- 时间节点


@pytest.mark.parametrize("now,expect_kw", [
    # 开盘窗口：切换最频繁也最有价值 → 10 分钟后确认
    (datetime(2026, 12, 8, 9, 35), "开盘窗口"),
    (datetime(2026, 12, 8, 9, 55), "开盘窗口"),
    # 盘中其他时段 → 20 分钟
    (datetime(2026, 12, 8, 13, 20), ""),
    # 收盘前 40 分钟内 → 次日竞价（今天已无操作空间）
    (datetime(2026, 12, 8, 14, 30), "次日 09:25"),
    (datetime(2026, 12, 8, 15, 5), "次日 09:25"),
    # 午休跨越 → 午后开盘确认
    (datetime(2026, 12, 8, 11, 20), "13:05"),
])
def test_next_check_time(now, expect_kw):
    """时间节点要明确到分钟，不能给含糊的"持续关注"。"""
    got = next_check_time(now)
    assert got
    if expect_kw:
        assert expect_kw in got


def test_rank_history_trims():
    snaps = [[f"L{i}"] for i in range(20)]
    assert len(rank_history(snaps)) == 12


# ------------------------------------------------ 新线不在上一快照里（崩溃回归）


def test_new_line_absent_from_previous_snapshot_does_not_raise():
    """新线出现在当前前 3、但上一快照里没有 → **绝不能抛 ValueError**。

    回归 2026-12-14 实盘故障：``prev.index(n)`` 被写在 ``n in prev`` **之前**，
    列表推导的两个 if 子句之间没有短路，于是只要当前前 3 的前两项都在
    prev 里，第三项（新线）就会被求值 → ``ValueError: 'X' is not in list``。
    整个 ``_theme_lines_block`` 捕获后降级为 ``available=False``，用户看到
    "缺数据"，盘中连续 82 次快照构建全部栽在这里。
    """
    prev = ["X", "A", "B", "C", "D"]
    cur = ["A", "B", "全新线"]        # 新线：prev 里没有
    hist = _hist(prev, prev, cur)

    res = detect_shift(hist, {"X": STABLE, "A": STABLE, "B": STABLE, "全新线": STABLE})

    # 不崩、且新线不会被误判成"接棒"（上一脉冲它根本不存在）
    assert "全新线" not in res.to_lines


def test_new_line_absent_mid_list_does_not_raise():
    """新线落在 cur 中间、后面还有已知线时也不许抛。"""
    prev = ["X", "A", "B"]
    cur = ["A", "新线", "B"]
    res = detect_shift(_hist(prev, prev, cur), {"A": STABLE, "B": STABLE, "新线": STABLE})
    assert "新线" not in res.to_lines


def test_shift_still_detected_after_fix():
    """修复不能把正常切换判据弄丢：该判出的切换仍要判出。"""
    old = ["旧主线", "B", "C", "D", "E", "F"]
    new = ["新线", "B", "C", "D", "E", "F"]
    hist = _hist(old, old, new, new)
    res = detect_shift(hist, {"旧主线": STABLE, "新线": STABLE})
    assert "新线" in res.to_lines


# ---------------------------------------------------------------- 常量一致性


def test_thresholds_match_documented_rules():
    """判据阈值与文档一致（改阈值必须同步改说明，否则用户按旧说明理解）。"""
    assert (OUT_OF_TOP, INTO_TOP, NEED_STREAK) == (5, 3, 2)