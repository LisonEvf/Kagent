"""H-009（D15-19）：entry_mode_override 必须能覆盖 plan 自带的 entry_mode。

此前：judgement 的 plan 自带 ``entry_mode="limit"``，于是
``run_backtest(..., entry_mode="open")`` 的显式参数**被 plan 盖掉** ——
H-009 想测「把入场改成 T+1 开盘价」必须有一个 override，否则测的其实是
同一条 limit 基线。
"""

from __future__ import annotations

from kagent.strategy import backtest


def _day():
    bars = [
        {"d": "2026-12-10", "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.0,
         "v": 1e6, "amount": 1e7},
        {"d": "2026-12-11", "o": 10.5, "h": 10.8, "l": 10.4, "c": 10.6,
         "v": 1e6, "amount": 1e7},
        {"d": "2026-12-14", "o": 10.7, "h": 10.9, "l": 10.5, "c": 10.6,
         "v": 1e6, "amount": 1e7},
    ]
    plan = {"code": "600001", "name": "测试", "close": 10.0,
            "entry": {"zone": [9.9, 10.1]},
            "stop": {"price": 9.5, "pct": -5.0},
            "entry_mode": "limit", "kind": "回踩确认", "score": 50}
    return {
        "date": "2026-12-10",
        "breadth": {"up": 3200, "down": 1900, "n": 5500, "limit_up": 62,
                    "limit_down": 3, "fail_limit": 10, "up_ratio": 0.63},
        "streak_max": 2, "persist_ratio": 0.6, "concentration": 0.6,
        "dominance": 0.5, "prev_limit_up": 55,
        "cards": [], "plans": [plan],
        "bars": {"600001": bars},
    }


def test_default_plan_limit_does_not_fill():
    """低 10.4 > 买点上沿 10.1 → limit 挂单没成交。"""
    res = backtest.run_backtest([_day()])
    assert res["summary"]["filled_n"] == 0


def test_entry_mode_override_open_ignores_plan_limit():
    res = backtest.run_backtest([_day()], entry_mode_override="open")
    assert res["summary"]["filled_n"] == 1, (
        "override=open 必须覆盖 plan 自带的 entry_mode=limit")
    sig = res["per_day"][0]["signals"][0]
    assert sig["status"] == "filled"
