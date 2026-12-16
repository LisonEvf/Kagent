"""分钟复盘中间件（落盘 / 题材序列 / 叙事引用）回归。"""

from __future__ import annotations

import pandas as pd

from kagent.live import minute_review as mr


def _write_intraday(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_parquet(path, index=False)


def _rows(code, prices):
    times = ["09:30", "09:31", "09:32", "09:33", "09:34", "09:35"]
    return [
        {"symbol_key": f"SH.{code}", "time": t, "price": p, "vol": 100.0}
        for t, p in zip(times, prices)
    ]


def test_build_day_event_and_theme_series(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_MINUTE_DIR", str(tmp_path / "minute"))
    monkeypatch.setenv("IV_INTRADAY_DIR", str(tmp_path / "intraday"))
    date = "2099-01-05"
    rows = _rows("603119", [10.0, 11.0, 11.0, 10.5, 11.0, 11.0])
    rows += _rows("300278", [10.0, 10.2, 10.4, 10.6, 10.8, 11.0])
    _write_intraday(tmp_path / "intraday" / f"{date}.parquet", rows)

    state = {
        "date": date, "source": "test",
        "items": {
            "603119": {"name": "浙江荣泰", "pre_close": 10.0, "limit_pct": 10.0,
                       "limit_up_price": 11.0, "limit_down_price": 9.0},
            "300278": {"name": "华昌达", "pre_close": 10.0, "limit_pct": 10.0,
                       "limit_up_price": 11.0, "limit_down_price": 9.0},
        },
    }
    mr._write_json_atomic(mr._state_path(date), state)

    doc = mr.build_day(date, force=True, theme_members={"机器人": ["603119", "300278"]})
    assert doc["available"] is True
    assert doc["date"] == date
    assert doc["coverage"]["first_limit_up"] == 2
    assert doc["coverage"]["limit_up_sealed"] == 2
    assert doc["coverage"]["themes"] == 1
    assert doc["quality"] == "warn"  # 只有 6 分钟，不是 240 → 显式告警

    evs = [e for e in doc["events"] if e["code"] == "603119"]
    assert [e["type"] for e in evs] == ["first_limit_up", "limit_up_break", "limit_up_reseal"]
    assert all(e["id"].startswith("EVT-20990105-603119-") for e in evs)
    assert all(e["themes"] == ["机器人"] for e in evs)

    th = doc["themes"][0]
    assert th["name"] == "机器人"
    assert th["stats"]["matched_n"] == 2
    assert th["stats"]["first_limit_up_time"] == "09:31"
    assert len(th["series"]["times"]) == 6
    assert th["series"]["new_limit_up"][1] == 1       # 09:31 浙江荣泰首封
    assert th["series"]["break"][3] == 1              # 09:33 浙江荣泰炸板
    assert th["series"]["reseal"][4] == 1             # 09:34 回封
    assert th["series"]["sealed"][0] == 0
    assert th["series"]["sealed"][1] == 1

    narr = doc["narrative"][0]
    assert narr["theme"] == "机器人"
    assert narr["event_ids"]
    assert "浙江荣泰" in narr["sentence"]

    # 同一天重复 build 默认读缓存而不是重算
    again = mr.build_day(date)
    assert again["generated_at"] == doc["generated_at"]
    # 不存在的日期 → available=False，不编造
    miss = mr.build_day("2098-01-01")
    assert miss["available"] is False
    assert "intraday" in miss["reason"]


def test_stale_st_limit_pct_is_reconciled_from_minute_price():
    """12-16 的快照说 ST 是 5%；但 12-15 分钟价已到 5.32 > 5.28 → 5% 口径过时。"""
    state = {"600289": {"name": "ST信通", "pre_close": 5.03, "limit_pct": 5.0,
                        "limit_up_price": 5.28, "limit_down_price": 4.78}}
    df = pd.DataFrame({"code": ["600289", "600289"],
                       "price": [5.0, 5.32]})
    corrections = mr._reconcile_limit_prices(df, state)
    assert "600289" in corrections
    assert state["600289"]["limit_pct"] == 10.0
    assert state["600289"]["limit_up_price"] == 5.53


def test_limit_prices_round_half_up_after_normalizing_preclose():
    """7.8499999 的浮点前收要先规整成 7.85；否则 7.85×0.9 会被算成 7.06。"""
    up, down = mr._limit_prices(7.849999904632568, 10.0)
    assert up == 8.64
    assert down == 7.07


def test_theme_focus_prefers_board_height_and_keeps_ids():
    events = [
        {"id": "e1", "time": "09:30", "type": "first_limit_up", "code": "a", "themes": ["x"], "boards": 0},
        {"id": "e2", "time": "09:42", "type": "first_limit_up", "code": "b", "themes": ["x"], "boards": 2},
        {"id": "e3", "time": "09:43", "type": "first_limit_up", "code": "c", "themes": ["x"], "boards": 1},
        {"id": "e4", "time": "10:01", "type": "limit_up_break", "code": "b", "themes": ["x"]},
        {"id": "e5", "time": "10:05", "type": "limit_up_reseal", "code": "b", "themes": ["x"]},
        {"id": "e6", "time": "10:06", "type": "first_limit_up", "code": "z", "themes": ["y"], "boards": 5},
    ]
    focus = mr._theme_focus_events("x", events)
    ids = [e["id"] for e in focus]
    assert "e2" in ids and "e4" in ids and "e5" in ids
    assert "e6" not in ids
    assert ids == sorted(ids, key=lambda i: next(e["time"] for e in events if e["id"] == i))
