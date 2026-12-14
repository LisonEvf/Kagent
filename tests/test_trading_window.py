"""交易时段口径（P0-3e 回归）：9:15 不是连续竞价，14:30 之后也必须继续盯。

## 实测病灶

``service.market_open_now`` 原来写成 ``(555 <= hm < 690) or (780 <= hm < 900)``：

- **555 = 9:15** —— 把集合竞价当成「开盘」；
- **900 = 15:00** —— 看上去覆盖到尾盘，但**收盘集合竞价 14:57–15:00 的成交**
  在 14:57 之后才撮合，而脉冲在 14:30 之后就不再刷新（见下）。

更糟的是同一份时间里两套「开盘」定义并存：``api.py`` 的 ``TRADING_PHASES``
把全天切成 09:15→15:00 的若干阶段，阶段标签却由 ``session_phase(now)`` 决定。
两者口径不一致时，「阶段显示盘中」与「监控停跑」会同时成立。

这里钉三件事：

1. ``market_open_now`` 在 9:15–9:30 是**False**（竞价不是连续竞价），
   9:30–11:30 / 13:00–15:00 是 True；
2. 尾盘 14:57–15:00 仍是 True —— 收盘竞价期间指数还在动；
3. ``INDEX_DROP`` 的评估窗口覆盖到 14:57（尾盘处置窗口不能被跳过）。
"""
from __future__ import annotations

from datetime import datetime

import pytest

from kagent.live.service import market_open_now

DAY = (2026, 12, 14)          # 周一，交易日


def _t(h, m):
    return datetime(*DAY, h, m)


@pytest.mark.parametrize("hhmm, expect", [
    ((9, 14), False),
    ((9, 15), False),         # 集合竞价：没有连续成交，不算开盘
    ((9, 25), False),
    ((9, 29), False),
    ((9, 30), True),
    ((11, 29), True),
    ((11, 31), False),        # 午休
    ((12, 59), False),
    ((13, 00), True),
    ((14, 57), True),         # 收盘集合竞价，指数仍在动
    ((14, 59), True),
    ((15, 00), False),
])
def test_continuous_trading_window(hhmm, expect):
    assert market_open_now(_t(*hhmm)) is expect


def test_auction_is_not_market_open_but_is_a_phase():
    """9:20 不是「开盘」，但阶段标签仍应是竞价——两件事不能混。"""
    from kagent.live.service import session_phase

    assert market_open_now(_t(9, 20)) is False
    assert session_phase(_t(9, 20))[0] == "AUCTION"


def test_tail_window_stage_is_still_intraday():
    """14:57 属于收盘竞价阶段，但绝不能被判成「已收盘」。"""
    from kagent.live.service import session_phase

    phase = session_phase(_t(14, 57))[0]
    assert phase not in ("CLOSED", "PRE_MARKET", "POST_MARKET"), phase


def test_index_monitor_window_covers_tail():
    """指数告警的评估窗口：覆盖到 15:00（含收盘竞价），不是 14:30 就收工。"""
    from kagent.live import monitor

    assert hasattr(monitor, "index_window_open"), "缺少可测试的评估窗口函数"
    assert monitor.index_window_open(_t(14, 57)) is True
    assert monitor.index_window_open(_t(14, 31)) is True
    assert monitor.index_window_open(_t(15, 5)) is False