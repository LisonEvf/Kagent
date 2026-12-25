"""交易时段与"下一交易日"的时间口径。

## 这组测试在保护什么

用户反馈「现在还没开盘，却进入了竞价阶段，看起来取了昨日竞价数据」。

排查发现是**两个时间口径 bug 叠加**：

1. ``next_trading_day()`` 直接转手调用 ``calendar.next_trading_day``，
   而后者是"**从次日起算**"。于是 12-09 早上 05:53（今天仍是交易日）
   返回了 12-10 —— 判断卡的「次日 09:15」、下一交易日计划、验证清单全体错位一天。
2. ``session_phase()`` 在 08:30 之前一律返回 IDLE「盘后空闲」，
   于是盘前打开系统时，前端认为"今天已收盘"，时间轴全部标成 done，
   行动台没有 ``now`` 节点 → 停在默认的竞价面板上显示**昨天的竞价数据**。

这两处一旦再错，整个"次日验证"的链条都是错的，所以必须钉死。
"""

from __future__ import annotations

from datetime import datetime

import pytest

from kagent.live.service import (
    market_segment, next_phase_check, next_trading_day, session_phase,
)

# 2026-12-09 是周三（交易日）
D = datetime(2026, 12, 9)


def at(hh: int, mm: int) -> datetime:
    return D.replace(hour=hh, minute=mm, second=0, microsecond=0)


# ---------------------------------------------------------------- 下一交易日


@pytest.mark.parametrize("hh,mm,expect", [
    # 还没开盘：今天就是"下一个交易日"
    (5, 53, "2026-12-09"),
    (8, 30, "2026-12-09"),
    (9, 15, "2026-12-09"),
    (10, 30, "2026-12-09"),
    (14, 59, "2026-12-09"),
    # 收盘后：下一个交易日
    (15, 1, "2026-12-10"),
    (20, 0, "2026-12-10"),
])
def test_next_trading_day_before_after_close(hh, mm, expect):
    """未开盘时今天就是下一个交易日；收盘后才顺延。"""
    assert next_trading_day(at(hh, mm)) == expect


def test_next_trading_day_on_weekend():
    sat = datetime(2026, 12, 12, 10, 0)      # 周六
    nxt = next_trading_day(sat)
    assert nxt == "2026-12-14"               # 下周一
    assert datetime.fromisoformat(nxt).weekday() == 0


def test_next_trading_day_n_parameter():
    """n=2 → 再往后数一个交易日（不是重复返回今天）。"""
    first = next_trading_day(at(5, 53))
    second = next_trading_day(at(5, 53), n=2)
    assert first == "2026-12-09"
    assert second == "2026-12-10"


def test_next_trading_day_never_returns_today_after_close():
    """已收盘时不能返回今天，否则「次日验证」会验证一个已结束的日子。"""
    assert next_trading_day(at(16, 0)) != "2026-12-09"


@pytest.mark.parametrize("hh,mm,expect", [
    (5, 53, "2026-12-09 08:30"),
    (8, 30, "2026-12-09 09:15"),
        (9, 15, "2026-12-09 09:25"),
        (9, 20, "2026-12-09 09:25"),
        (9, 30, "2026-12-09 10:00"),
        (9, 44, "2026-12-09 10:00"),
        (10, 0, "2026-12-09 11:30"),
        (11, 30, "2026-12-09 13:00"),
        (14, 0, "2026-12-09 14:57"),
        (15, 0, "2026-12-09 15:30"),
        (16, 30, "2026-12-10 08:30"),
        (20, 0, "2026-12-10 08:30"),
])
def test_next_phase_check_is_always_in_the_future(hh, mm, expect):
    """下一验证必须是尚未到点的节点；09:44 不能再显示 09:15「已到点」。"""
    got = next_phase_check(at(hh, mm))
    assert got == expect
    assert datetime.strptime(got, "%Y-%m-%d %H:%M") > at(hh, mm)


def test_next_phase_check_weekend_rolls_to_monday_open_auction():
    sat = datetime(2026, 12, 12, 10, 0)
    assert next_phase_check(sat) == "2026-12-14 09:15"


# ---------------------------------------------------------------- 交易时段


@pytest.mark.parametrize("hh,mm,phase", [
    # 盘前 —— **不是** IDLE（盘后）
    (5, 0, "PREMARKET"),
    (8, 0, "PREMARKET"),
    (8, 30, "PREMARKET"),
    (9, 10, "PREMARKET"),
    (9, 14, "PREMARKET"),
    # 竞价
    (9, 15, "AUCTION"),
    (9, 20, "AUCTION"),
    (9, 25, "AUCTION"),
    # 开盘 30 分钟
    (9, 30, "OPEN_VERIFY"),
    (9, 59, "OPEN_VERIFY"),
    # 盘中
    (10, 0, "INTRADAY_MONITOR"),
    (11, 29, "INTRADAY_MONITOR"),
    (12, 0, "INTRADAY_MONITOR"),
    (13, 30, "INTRADAY_MONITOR"),
    # 做 T
    (14, 0, "T_WINDOW"),
    (14, 59, "T_WINDOW"),
    # 收盘日志
    (15, 0, "CLOSE_JOURNAL"),
    (16, 30, "CLOSE_JOURNAL"),
    # 盘后
    (20, 0, "IDLE"),
])
def test_session_phase_timeline(hh, mm, phase):
    assert session_phase(at(hh, mm))[0] == phase


def test_premarket_is_not_labelled_as_after_hours():
    """盘前的说明文字不能出现"盘后"——那正是用户看到的误导。"""
    for hh in (5, 7, 8, 9):
        _, note = session_phase(at(hh, 10))
        assert "盘后" not in note, f"{hh}:10 被标成盘后：{note}"
        assert "盘前" in note


def test_session_phase_weekend_is_idle():
    sat = datetime(2026, 12, 12, 10, 0)
    phase, note = session_phase(sat)
    assert phase == "IDLE"
    assert "周末" in note


@pytest.mark.parametrize("hh,mm,seg", [
    (9, 20, "CALL_AUCTION"),
    (9, 26, "PREOPEN_WAIT"),     # 开盘价已形成，不是“竞价撮合中”
    (9, 31, "OPENING"),
    (10, 0, "MORNING"),
    (11, 30, "LUNCH"),           # 旧 session_phase 在午休仍返回 INTRADAY
    (12, 59, "LUNCH"),
    (13, 2, "PM_REOPEN"),
    (13, 6, "AFTERNOON"),
    (14, 58, "CLOSE_AUCTION"),
    (15, 10, "POST_CLOSE"),
    (15, 40, "REVIEW_PLAN"),
    (16, 40, "CLOSED"),
])
def test_market_segment_has_lunch_and_auction_boundaries(hh, mm, seg):
    assert market_segment(at(hh, mm))[0] == seg


def test_pulse_uses_segment_specific_polling_when_no_phase_given():
    from kagent.live.pulse import poll_interval

    assert poll_interval(now=at(9, 20)) == 20
    assert poll_interval(now=at(11, 30)) == 300
    assert poll_interval(now=at(13, 2)) == 20
    assert poll_interval(now=at(14, 58)) == 20
    assert poll_interval(now=at(15, 10)) == 120


def test_lunch_and_reopen_and_close_auction_do_not_call_llm():
    from kagent.live.pulse import llm_allowed

    assert llm_allowed(at(11, 30)) is False
    assert llm_allowed(at(13, 2)) is False
    assert llm_allowed(at(14, 58)) is False
    assert llm_allowed(at(13, 5)) is True
    assert llm_allowed(at(15, 1)) is True
