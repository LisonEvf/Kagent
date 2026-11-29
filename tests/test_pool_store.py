"""涨停池 / 竞价量持久化与昨日涨停溢价测试。"""

from __future__ import annotations

import pytest

from kagent.live import pool_store


@pytest.fixture(autouse=True)
def tmp_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(pool_store, "DIR", tmp_path / "pool")
    yield


def test_save_and_prev_limit_up():
    pool_store.save_limit_up("2026-11-26", [
        {"code": "300308", "name": "中际旭创", "close": 430.18, "chg": 19.98, "amount_yi": 333.97},
        {"code": "300502", "name": "新易盛", "close": 200.0, "chg": 20.0, "amount_yi": 269.24},
    ])
    d, rows = pool_store.prev_limit_up("2026-11-27")
    assert d == "2026-11-26"
    assert [r["code"] for r in rows] == ["300308", "300502"]
    assert pool_store.prev_limit_up("2026-11-26") == (None, [])


def test_premium_uses_prev_pool_and_today_rows():
    pool_store.save_limit_up("2026-11-26", [
        {"code": "300308", "name": "中际旭创", "close": 430.18, "chg": 19.98},
        {"code": "300502", "name": "新易盛", "close": 200.0, "chg": 20.0},
        {"code": "999999", "name": "缺失股", "close": 10.0, "chg": 10.0},
    ])
    today = [
        {"code": "300308", "open": 434.95, "pre_close": 430.18, "close": 516.15},
        {"code": "300502", "open": 210.0, "pre_close": 200.0, "close": 226.84},
    ]
    p = pool_store.premium("2026-11-27", today)
    assert p is not None
    assert p["base_date"] == "2026-11-26"
    assert p["pool_n"] == 3 and p["matched_n"] == 2
    assert p["avg_open"] == pytest.approx((1.11 + 5.0) / 2, abs=0.01)
    assert p["positive"] is True
    assert p["samples"][0]["code"] == "300502"   # 开盘溢价更大
    # 没有前一日池 → None
    assert pool_store.premium("2026-11-26", today) is None


def test_auction_save_and_prev():
    pool_store.save_auction("2026-11-26", [
        {"code": "300308", "name": "中际旭创", "pre_close": 430.18, "matched": 2000, "price": 434.95},
        {"code": "300502", "name": "新易盛", "pre_close": 200.0, "matched": 0, "price": 0},
    ])
    prev = pool_store.prev_auction("2026-11-27")
    assert list(prev) == ["300308"]              # 无量的不落库
    assert prev["300308"]["matched"] == 2000
    assert pool_store.prev_auction("2026-11-26") == {}


def test_dates_sorted_and_prev_ignores_future():
    for d in ("2026-11-24", "2026-11-25", "2026-11-27"):
        pool_store.save_limit_up(d, [{"code": "000001", "name": "x", "close": 1, "chg": 1}])
    assert pool_store.prev_limit_up("2026-11-26")[0] == "2026-11-25"
    assert pool_store.prev_limit_up("2026-11-27")[0] == "2026-11-25"
    assert pool_store.prev_limit_up("2026-11-24") == (None, [])
