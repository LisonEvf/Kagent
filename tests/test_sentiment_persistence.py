"""情绪持续性两维：晋级率（promotion_rate）与亏钱效应（loss_effect）。

背景：这两个指标此前只在 `analysis/sentiment_cycle.py` 里**定义**过
（`SentimentMetrics`），但生产侧从未计算，`breadth` 里根本没有这两个键——
于是「情绪周期」这个能力名义上存在、实际上没有任何输入。

这里锁定三件事：
1. 晋级率 = 昨日涨停今日**仍然涨停** / 匹配样本数（分母排除停牌票）；
2. 亏钱效应 = 昨日涨停股今日平均涨幅的负值（正数=在亏钱）；
3. 没有昨日涨停池时给 None，**不能用 0 冒充**（0% 晋级率 ≠ 没有样本）。
"""

from __future__ import annotations

import pytest

import kagent.live.pool_store as pool_store
from kagent.live.service import LiveMarketService


def _row(code: str, name: str, pre: float, close: float, high: float,
         is_limit_up: bool = False) -> dict:
    return {
        "code": code, "name": name, "pre_close": pre, "close": close,
        "open": pre, "high": high, "low": pre * 0.98, "amount": 1e8,
        "vol": 1e6, "turnover": 1.0, "vol_ratio": 1.0,
        "main_net_amount": 0.0, "total_market_cap_ab": 1e10,
        "is_limit_up": is_limit_up,
    }


# ---------------------------------------------------------------- premium 纯逻辑

def test_promotion_rate_counts_still_limit_up(monkeypatch):
    """晋级 = 今日仍涨停；未涨停（哪怕还涨着）不算晋级。"""
    pool = [{"code": "600001", "name": "A", "close": 10.0, "chg": 10.0, "amount_yi": 1.0},
            {"code": "600002", "name": "B", "close": 20.0, "chg": 10.0, "amount_yi": 1.0},
            {"code": "600003", "name": "C", "close": 30.0, "chg": 10.0, "amount_yi": 1.0}]
    monkeypatch.setattr(pool_store, "prev_limit_up", lambda d: ("2026-12-11", pool))
    today = [
        # 晋级：收盘在涨停价
        _row("600001", "A", 10.0, 11.0, 11.0, is_limit_up=True),
        # 未晋级：收 +2%（还在涨，但不是涨停）
        _row("600002", "B", 10.0, 10.2, 10.6),
        # 未晋级：收 −10%
        _row("600003", "C", 10.0, 9.0, 9.5),
    ]
    r = pool_store.premium("2026-12-14", today)
    assert r["promoted_n"] == 1
    assert r["promotion_rate"] == pytest.approx(100 / 3, abs=0.01)


def test_promotion_rate_excludes_suspended(monkeypatch):
    """停牌（今日无行情）的票不进分母——否则晋级率被系统性压低。"""
    pool = [{"code": "600001", "name": "A", "close": 10.0, "chg": 10.0, "amount_yi": 1.0},
            {"code": "600004", "name": "D", "close": 40.0, "chg": 10.0, "amount_yi": 1.0}]
    monkeypatch.setattr(pool_store, "prev_limit_up", lambda d: ("2026-12-11", pool))
    today = [_row("600001", "A", 10.0, 11.0, 11.0, is_limit_up=True)]  # 600004 停牌
    r = pool_store.premium("2026-12-14", today)
    assert r["matched_n"] == 1
    assert r["promotion_rate"] == 100.0


def test_loss_effect_is_negative_avg_close(monkeypatch):
    """亏钱效应 = 昨日涨停股今日平均涨幅的负值。"""
    pool = [{"code": "600001", "name": "A", "close": 10.0, "chg": 10.0, "amount_yi": 1.0},
            {"code": "600002", "name": "B", "close": 20.0, "chg": 10.0, "amount_yi": 1.0}]
    monkeypatch.setattr(pool_store, "prev_limit_up", lambda d: ("2026-12-11", pool))
    today = [_row("600001", "A", 10.0, 10.5, 10.6),     # +5%
             _row("600002", "B", 10.0, 9.5, 9.6)]       # −5%
    r = pool_store.premium("2026-12-14", today)
    assert r["avg_close"] == pytest.approx(0.0, abs=0.01)


def test_no_prev_pool_returns_none(monkeypatch):
    """没有昨日涨停池时返回 None（而不是一个 0% 的假结果）。"""
    monkeypatch.setattr(pool_store, "prev_limit_up", lambda d: (None, []))
    assert pool_store.premium("2026-12-14", [_row("600001", "A", 10.0, 11.0, 11.0)]) is None


# ---------------------------------------------------------------- 接进 breadth

def _snapshot(tmp_path, monkeypatch, pool):
    """构造一次全A快照，返回 breadth。

    注意：凑数票用 6900xx 号段，**绝不能与上面的 60/61/62 号段撞号**，
    否则 dict 去重会把断言用的票静默替换掉（这个坑真实踩过）。
    """
    monkeypatch.setattr(pool_store, "prev_limit_up", lambda d: ("2026-12-11", pool))

    rows = [_row("600001", "A", 10.0, 11.0, 11.0, is_limit_up=True)]   # 晋级
    rows += [_row(f"69{i:04d}", f"N{i}", 10.0, 10.05, 10.1) for i in range(1100)]
    assert len({r["code"] for r in rows}) == len(rows)

    class _Stub:
        class CATEGORY:
            A = "A"

        def stock_board_members(self, _c):
            return rows

        def __getattr__(self, _n):
            return lambda *a, **k: []

    svc = LiveMarketService(ttl_s=0, cache_dir=tmp_path)
    svc.client = lambda: _Stub()  # type: ignore[method-assign]
    return svc._build_snapshot()["breadth"]


def _build_breadth(tmp_path, monkeypatch, pool):
    """构建一次快照（module 级缓存太重，这里按用例建，但只在需要的用例里用）。"""
    return _snapshot(tmp_path, monkeypatch, pool)


def test_breadth_has_promotion_and_loss(tmp_path, monkeypatch):
    pool = [{"code": "600001", "name": "A", "close": 10.0, "chg": 10.0, "amount_yi": 1.0}]
    b = _build_breadth(tmp_path, monkeypatch, pool)
    assert b["promotion_rate"] == 100.0
    assert b["loss_effect"] == -10.0      # 昨日涨停今日 +10% → 亏钱效应 −10
    assert b["prev_pool_n"] == 1


def test_breadth_none_when_no_pool(tmp_path, monkeypatch):
    """取不到昨日池时必须是 None，不能是 0。"""
    b = _build_breadth(tmp_path, monkeypatch, [])
    assert b["promotion_rate"] is None
    assert b["loss_effect"] is None
