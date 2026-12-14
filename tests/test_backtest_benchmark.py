"""回测必须有对照基准（第 0c 步）。

## 为什么

``summary`` 原来只输出一个绝对收益（如 −6.77%）。没有对照，
「−6.77% 是好是坏」根本无法回答——同期全 A 等权可能是 −9%，也可能是 +30%。

这里钉三件事：

1. ``run_backtest`` 支持传入 ``benchmarks``（每日、每只票的次日收益），
   汇总里出现 ``vs_benchmark`` 一栏；
2. 基准口径必须和策略同口径：**同一批成交日、同一个 T+1 窗口**，
   否则「策略 vs 基准」比较的是两件不同的事；
3. 没有给基准时如实标 ``available=False``，不编一个 0 出来。
"""
from __future__ import annotations

from kagent.strategy import backtest


def _bars(code, closes):
    out = []
    prev = None
    for d, c in closes:
        o = prev if prev is not None else c
        out.append({"d": d, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99,
                    "c": c, "v": 1e6, "amount": 1e7})
        prev = c
    return out


def _day(date, plans, bars, *, breadth=None):
    return {
        "date": date,
        "breadth": breadth or {"up": 3200, "down": 1900, "n": 5500, "limit_up": 62,
                               "limit_down": 3, "fail_limit": 10, "up_ratio": 0.63},
        "streak_max": 2, "persist_ratio": 0.6, "concentration": 0.6,
        "dominance": 0.5, "prev_limit_up": 55,
        "cards": [],
        "plans": plans,
        "bars": bars,
    }


def _plan(code, close, stop_pct=-6.0):
    return {"code": code, "name": code, "close": close,
            "entry": {"zone": [round(close * 0.94, 2), round(close * 0.98, 2)]},
            "stop": {"price": round(close * 0.94, 2), "pct": stop_pct}}


def _days():
    a = _bars("600001", [("2026-12-10", 10.0), ("2026-12-11", 10.5), ("2026-12-14", 10.8)])
    b = _bars("600002", [("2026-12-10", 20.0), ("2026-12-11", 19.6), ("2026-12-14", 19.2)])
    return [
        _day("2026-12-10", [_plan("600001", 10.0), _plan("600002", 20.0)],
             {"600001": a, "600002": b}),
        _day("2026-12-11", [_plan("600001", 10.5), _plan("600002", 19.6)],
             {"600001": a, "600002": b}),
    ]


def test_without_benchmark_marks_unavailable():
    res = backtest.run_backtest(_days())
    vb = res["summary"]["vs_benchmark"]
    assert vb["available"] is False
    assert "基准" in vb["note"]


def test_with_benchmark_reports_excess():
    """给了基准：按「同一批成交日的等权收益」算超额。"""
    # 基准：600001 这天等权 +1.0%，600002 −2.0%
    bench = {"2026-12-10": {"600001": 1.0, "600002": -2.0},
             "2026-12-11": {"600001": 0.5, "600002": -1.0}}
    res = backtest.run_backtest(_days(), benchmarks=bench)
    vb = res["summary"]["vs_benchmark"]
    assert vb["available"] is True
    assert vb["days"] >= 1
    # 超额 = 策略当日加权收益 − 当日基准等权收益
    assert "excess_pct" in vb and "benchmark_pct" in vb and "strategy_pct" in vb
    assert vb["excess_pct"] == round(vb["strategy_pct"] - vb["benchmark_pct"], 4)


def test_benchmark_uses_only_days_with_fills():
    """基准只统计「策略真的成交了」的日子，否则两边不是同一批样本。"""
    bench = {"2026-12-10": {"600001": 1.0, "600002": -2.0},
             "2026-12-11": {"600001": 0.5, "600002": -1.0},
             "2026-12-99": {"600001": 99.0}}          # 策略没成交的日子
    res = backtest.run_backtest(_days(), benchmarks=bench)
    vb = res["summary"]["vs_benchmark"]
    assert vb["days"] <= len(res["per_day"])


# ---------------------------------------------------------------- 持仓窗口要真的生效

def test_hold_days_changes_summary():
    """``hold_days=N`` 必须改变汇总——不能只改了逐笔明细、汇总还读 ``returns["1"]``。

    实测踩到：``summarize`` 里硬编码 ``(s.get("returns") or {}).get("1")``，
    于是 T+2/T+3/T+5 跑出来与 T+1 **一模一样**（胜率、期望、累计全相同），
    看起来「持有更久没用」，实际是压根没被计入。
    """
    # 止损放在 −30%（远低于任何一天的最低价），保证这三笔都不会被止损打断，
    # 从而真正走到 T+3 收盘——否则测的是「止损」而不是「持有期」。
    a = _bars("600001", [("2026-12-10", 10.0), ("2026-12-11", 9.0),
                         ("2026-12-14", 11.0), ("2026-12-15", 12.0)])
    b = _bars("600002", [("2026-12-10", 20.0), ("2026-12-11", 19.0),
                         ("2026-12-14", 21.0), ("2026-12-15", 22.0)])
    pa = _plan("600001", 10.0)
    pa["stop"] = {"price": 7.0, "pct": -30.0}      # 远低于最低价
    pb = _plan("600002", 20.0)
    pb["stop"] = {"price": 14.0, "pct": -30.0}
    days = [
        _day("2026-12-10", [pa, pb], {"600001": a, "600002": b}),
    ]
    res1 = backtest.run_backtest(days, hold_days=1, entry_mode="open")
    res3 = backtest.run_backtest(days, hold_days=3, entry_mode="open")
    s1, s3 = res1["summary"], res3["summary"]
    assert s1["filled_n"] == s3["filled_n"], "成交笔数不该随持有期变化"
    # 明细里的收益键必须跟着持有期走
    sig1 = res1["per_day"][0]["signals"][0]
    sig3 = res3["per_day"][0]["signals"][0]
    assert list(sig3["returns"].keys()) == ["1", "2", "3"], sig3["returns"]
    assert sig1["exit_day"] != sig3["exit_day"]
    # 汇总必须用「离场那一天的收益」，而不是硬编码 T+1：
    # 600001 的 T+1 收益为负、T+3 为正，所以两种持有期的逐笔均值必须不同
    assert s1["per_trade_raw_pct"] != s3["per_trade_raw_pct"], (
        "hold_days 没有影响汇总——summarize 仍在校定 returns[1]")
    assert s1["per_trade_raw_pct"] < 0 < s3["per_trade_raw_pct"]
    assert s3["exit_histogram"].get("close") == 2


def test_summary_uses_exit_return_not_t1():
    """汇总口径 = 离场那天的收益；并用 ``exit_histogram`` 把出口分布摆出来。"""
    res = backtest.run_backtest(_days(), entry_mode="open")
    s = res["summary"]
    assert "exit_histogram" in s
    keys = set(s["exit_histogram"].keys())
    assert keys <= {"target", "stop", "gap_stop", "close", "data_end", ""}, keys