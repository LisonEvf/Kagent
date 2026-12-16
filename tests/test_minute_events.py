"""分钟事件抽取（纯函数）回归。"""

from __future__ import annotations

from kagent.live import minute_events as me


def _rows(prices, start="09:30"):
    h, m = (int(x) for x in start.split(":"))
    out = []
    for p in prices:
        out.append({"time": f"{h:02d}:{m:02d}", "price": p, "vol": 100.0})
        m += 1
    return out


def _extract(prices, **kw):
    kw.setdefault("code", "603119")
    kw.setdefault("name", "浙江荣泰")
    kw.setdefault("date", "2026-12-15")
    kw.setdefault("pre_close", 10.0)
    kw.setdefault("limit_up_price", 11.0)
    kw.setdefault("limit_down_price", 9.0)
    return me.extract_stock_events(_rows(prices), **kw)


def test_first_limit_up_break_reseal_state_machine():
    p = _extract([10.2, 10.8, 11.0, 11.0, 10.8, 10.9, 11.0, 11.0])
    assert p["first_limit_up"] == "09:32"
    assert p["limit_up_break_count"] == 1
    assert p["limit_up_reseal_count"] == 1
    assert p["limit_up_sealed_close"] is True
    assert p["limit_up_failed"] is False
    # 09:32、09:33、09:36、09:37 四分钟在涨停价上
    assert p["limit_up_sealed_minutes"] == 4
    types = [e["type"] for e in p["events"]]
    assert types == ["first_limit_up", "limit_up_break", "limit_up_reseal"]
    assert p["events"][0]["id"] == "EVT-20261215-603119-01"
    assert p["events"][1]["time"] == "09:34"
    assert p["events"][2]["time"] == "09:36"


def test_failed_limit_up_no_reseal():
    p = _extract([10.0, 11.0, 10.9, 10.8])
    assert p["first_limit_up"] == "09:31"
    assert p["limit_up_break_count"] == 1
    assert p["limit_up_failed"] is True
    assert p["limit_up_sealed_close"] is False


def test_limit_down_open_reseal():
    p = _extract([9.6, 9.0, 9.2, 9.0])
    assert p["first_limit_down"] == "09:31"
    assert p["limit_down_open_count"] == 1
    assert p["limit_down_reseal_count"] == 1
    types = [e["type"] for e in p["events"]]
    assert types == ["first_limit_down", "limit_down_open", "limit_down_reseal"]
    assert p["events"][1]["time"] == "09:32"


def test_turn_red_and_fade():
    # 10 → 9.5(水下) → 10.2(翻红) → 10.5(高) → 10.0(回落 4.8%)
    p = _extract([10.0, 9.5, 10.2, 10.5, 10.0])
    tr = next(e for e in p["events"] if e["type"] == "turn_red")
    assert tr["time"] == "09:32"
    assert tr["low_pct_before"] == -5.0
    fade = next(e for e in p["events"] if e["type"] == "fade_from_high")
    assert fade["time"] == "09:34"
    assert fade["drawdown_pct"] == 4.76


def test_no_limit_prices_still_turn_red_and_stats():
    p = _extract([10.1, 9.9, 10.2], limit_up_price=None, limit_down_price=None)
    assert p["first_limit_up"] is None
    assert p["limit_up_sealed_close"] is False
    assert p["limit_up_failed"] is False
    assert any(e["type"] == "turn_red" for e in p["events"])
    assert p["high"] == 10.2 and p["high_time"] == "09:32"
    assert p["close_pct"] == 2.0


def test_board_label_and_hhmm():
    assert me.board_label(1) == "首板"
    assert me.board_label(2) == "二板"
    assert me.board_label(5) == "五板"
    assert me.board_label(0) == ""
    assert me.hhmm("9:42") == "09:42"
    assert me.hhmm("09:42:00") == "09:42"
    from datetime import time

    assert me.hhmm(time(9, 42)) == "09:42"


def test_tuples_accepted_as_rows():
    p = me.extract_stock_events(
        [("09:30", 10.0, 1.0), ("09:31", 11.0, 2.0)],
        code="603119", date="2026-12-15", pre_close=10.0, limit_up_price=11.0,
    )
    assert p["first_limit_up"] == "09:31"
    assert p["events"][0]["type"] == "first_limit_up"
