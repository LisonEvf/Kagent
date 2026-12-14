"""决策 / 兑现切分（P0-1 收尾）：**决策只看得见 T 及以前，兑现必须看 T+1 之后**。

## 为什么单独钉一条

``backtest`` 里有两把「取日线」的工具，区别只有一行注释：

    _bars_upto(bars, date)          → 决策输入（算因子、定买点），只到 date
    _bars_for_resolution(bars, date) → 兑现判定，必须含未来

未来函数就藏在这条缝里：只要有人图省事把决策侧也换成 ``_bars_for_resolution``，
回测会立刻「变好看」，而没有任何测试会红——直到上线后策略突然不灵。

2026-12-14 复核时还发现另一条同源问题：``resolve_plan`` 只用收盘价结算、
不看止损，于是「盘中已经止损出局」的票被记成「拿到收盘」。这条已在
``test_ledger_stop_and_limit`` 钉住；这里补的是**切分本身**。

三条断言：

1. 决策窗口看不到 ``date`` 之后的任何一根；
2. 兑现窗口必须包含 ``date`` 之后（否则整轮回测永远是 pending）；
3. 端到端：把未来日线的收盘价改成「暴涨」，决策结果必须完全不变
   （改了就说明决策偷看了未来）。
"""
from __future__ import annotations

from kagent.strategy import backtest


def _bars():
    return [
        {"d": "2026-12-08", "o": 10.0, "h": 10.2, "l": 9.8, "c": 10.0, "v": 1e6},
        {"d": "2026-12-09", "o": 10.0, "h": 10.5, "l": 9.9, "c": 10.4, "v": 1e6},
        {"d": "2026-12-10", "o": 10.4, "h": 10.6, "l": 10.2, "c": 10.5, "v": 1e6},
        {"d": "2026-12-11", "o": 10.5, "h": 10.9, "l": 10.3, "c": 10.8, "v": 1e6},
        {"d": "2026-12-14", "o": 10.8, "h": 11.2, "l": 10.7, "c": 11.0, "v": 1e6},
    ]


def test_decision_window_excludes_future_bars():
    got = backtest._bars_upto(_bars(), "2026-12-10")
    assert [b["d"] for b in got] == ["2026-12-08", "2026-12-09", "2026-12-10"]


def test_resolution_window_includes_future_bars():
    got = backtest._bars_for_resolution(_bars(), "2026-12-10")
    assert got[-1]["d"] == "2026-12-14"
    assert len(got) == len(_bars())


def _days(bars=None):
    """两天的最小回测输入。

    ``regime`` 需要至少两个可用因子，否则整轮会被判 ``DATA_MISSING`` 并跳过
    （那不是被测逻辑的问题）——所以这里把四个因子都给全。
    """
    common = {"streak_max": 2, "persist_ratio": 0.6, "concentration": 0.6,
              "dominance": 0.5, "prev_limit_up": 55}
    return [{
        "date": "2026-12-10",
        "breadth": {"up": 3200, "down": 1900, "n": 5500, "limit_up": 62,
                    "limit_down": 3, "fail_limit": 10, "up_ratio": 0.63},
        **common,
        "cards": [],
        "plans": [{"code": "600001", "name": "X",
                   "entry": {"zone": [10.0, 10.3]},
                   "stop": {"price": 9.6, "pct": -8.0}}],
        "bars": {"600001": bars or _bars()},
    }, {
        "date": "2026-12-11",
        "breadth": {"up": 3300, "down": 1800, "n": 5500, "limit_up": 60,
                    "limit_down": 4, "fail_limit": 12, "up_ratio": 0.64},
        **common,
        "cards": [],
        "plans": [{"code": "600001", "name": "X",
                   "entry": {"zone": [10.0, 10.3]},
                   "stop": {"price": 9.6, "pct": -8.0}}],
        "bars": {"600001": bars or _bars()},
    }]


def test_future_close_does_not_change_decision():
    """把未来收盘改成暴涨：决策（regime/门控/买点）必须一字不变。"""
    base = backtest.run_backtest(_days())
    spiked = _bars()
    spiked[3] = {**spiked[3], "c": 14.0, "h": 14.0}
    spiked[4] = {**spiked[4], "c": 20.0, "h": 20.0}
    after = backtest.run_backtest(_days(spiked))

    def decisions(res):
        return [(d["date"], d["regime"], d["gate"], d["max_total"], d["action"])
                for d in res["per_day"]]

    assert decisions(base) == decisions(after), "决策侧看到了未来日线（典型未来函数）"


def test_resolution_does_change_with_future_close():
    """反过来：兑现必须随未来收盘变化——否则说明兑现根本没看数据。"""
    base = backtest.run_backtest(_days())
    spiked = _bars()
    spiked[3] = {**spiked[3], "c": 14.0, "h": 14.0}
    after = backtest.run_backtest(_days(spiked))
    r1_base = base["per_day"][0]["signals"][0].get("returns", {}).get("1")
    r1_after = after["per_day"][0]["signals"][0].get("returns", {}).get("1")
    assert r1_base != r1_after


def test_backtest_respects_stop_from_plan():
    """回测链路也要吃到止损口径：破止损的那笔不能被记成盈利。"""
    bars = _bars()
    bars[3] = {"d": "2026-12-11", "o": 10.5, "h": 10.6, "l": 9.0, "c": 10.4, "v": 1e6}
    res = backtest.run_backtest(_days(bars))
    sig = res["per_day"][0]["signals"][0]
    assert sig["status"] == "filled"
    assert sig["win"] is False
    assert "止损" in (sig.get("note") or "")