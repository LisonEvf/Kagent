"""分时筹码：读 canonical（不再读已退役的 data/intraday）且按旧→新计算。"""

from __future__ import annotations

import pandas as pd

from kagent.live import chip_intraday as mod


def _frame(prices: list[float]) -> pd.DataFrame:
    return pd.DataFrame({
        "time": [f"{9 + (i + 30) // 60:02d}:{(i + 30) % 60:02d}" for i in range(len(prices))],
        "price": prices,
        "vol": [100.0] * len(prices),
    })


def test_intraday_chip_reads_canonical_and_orders_days_old_to_new(monkeypatch):
    seen: list[tuple[str, str]] = []
    frames = {
        "2026-12-23": _frame([8.0 + i * 0.01 for i in range(12)]),
        "2026-12-24": _frame([9.0 + i * 0.01 for i in range(12)]),
    }

    from kagent.data import api as market_data

    monkeypatch.setattr(market_data, "available_days", lambda *a, **kw: sorted(frames))
    monkeypatch.setattr(
        market_data, "load_symbol_day_frame",
        lambda code, day, **kw: seen.append((code, day)) or frames[day],
    )

    out = mod.intraday_chip("510300", days_n=2)
    assert out is not None
    assert seen == [("510300", "2026-12-23"), ("510300", "2026-12-24")]
    # 「最新收盘」必须来自最新一天；旧实现把最近两天倒序拼接会拿到旧日收盘。
    assert out["last_close"] == round(9.0 + 11 * 0.01, 2)
    assert out["days"] == ["2026-12-24", "2026-12-23"]
    assert out["as_of"] == "2026-12-24"
    assert out["bars_used"] == 24
    assert out["window_src"] == "tdxview:md.intraday_minute"
    assert out["method"] == "intraday-volume-profile"


def test_intraday_chip_returns_none_without_days(monkeypatch):
    from kagent.data import api as market_data

    monkeypatch.setattr(market_data, "available_days", lambda *a, **kw: [])
    assert mod.intraday_chip("510300") is None


def test_intraday_chip_returns_none_without_minutes(monkeypatch):
    from kagent.data import api as market_data

    monkeypatch.setattr(market_data, "available_days", lambda *a, **kw: ["2026-12-24"])
    monkeypatch.setattr(market_data, "load_symbol_day_frame", lambda *a, **kw: None)
    assert mod.intraday_chip("510300") is None
