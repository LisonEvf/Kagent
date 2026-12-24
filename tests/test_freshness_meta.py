"""统一新鲜度 meta：语义单测 + 个股构建器不把响应时刻当观测时刻（2026-12-24）。"""

from __future__ import annotations

from datetime import time

from kagent.live.freshness import add_ttl, stamp
from kagent.live.service import LiveMarketService


def test_stamp_live_has_expires_and_finalized_has_none():
    live = stamp(observed_at="2026-12-24T10:00:00", ttl_s=45,
                 finalized=False, stale=False, source="opentdx", quality="ok")
    assert live["expires_at"].startswith("2026-12-24T10:00:45")
    assert live["finalized"] is False and live["stale"] is False
    assert live["request_id"].startswith("req-")
    hist = stamp(observed_at="2026-12-20T00:00:00", ttl_s=45, finalized=True)
    assert hist["expires_at"] is None and hist["finalized"] is True
    assert add_ttl(None, 45) is None


class _FakeClient:
    def stock_symbol_info(self, mk, code):
        return [{"name": "测试股", "pre_close": 10.0, "close": 10.5, "open": 10.1,
                 "high": 10.8, "low": 9.9, "amount": 1.0e8, "turnover": 1.2,
                 "vr": 1.1, "bid_price": 10.4, "bid_volume": 100,
                 "ask_price": 10.5, "ask_volume": 80, "bid_ask_ratio": 1.2}]

    def stock_kline(self, *a, **k):
        return [{"datetime": f"2026-12-{d:02d}", "open": 10.0, "high": 10.8,
                 "low": 9.9, "close": 10.2 + i * 0.01, "vol": 1e6,
                 "amount": 1e7, "turnover": 1.0} for i, d in enumerate(range(1, 31))]

    def stock_tick_chart(self, mk, code):
        return [{"time": time(9, 30 + i), "price": 10.2 + i * 0.001, "vol": 100}
                for i in range(10)]

    def stock_capital_flow(self, mk, code):
        return {"今日主力净流入": 1.0e7}

    def stock_belong_board(self, mk, code):
        return []


def test_build_stock_meta_observed_at_is_build_time_not_response_time(tmp_path):
    svc = LiveMarketService(ttl_s=90, cache_dir=tmp_path)
    svc._client = _FakeClient()
    out = svc._build_stock("600000", {"as_of": "2026-12-23"}, ttl_s=45)
    meta = out["meta"]
    assert meta["observed_at"] == out["data_quality"]["collected_at"]
    assert meta["finalized"] is False and meta["stale"] is False
    assert meta["ttl_s"] == 45
    assert meta["expires_at"] and meta["expires_at"] > meta["observed_at"]
    assert meta["quality"] == "ok" and out["data_quality"]["quality"] == "ok"
    assert meta["request_id"].startswith("req-")


def test_build_stock_marks_degraded_when_core_data_missing(tmp_path):
    svc = LiveMarketService(ttl_s=90, cache_dir=tmp_path)

    class _Missing(_FakeClient):
        def stock_kline(self, *a, **k):
            return []

    svc._client = _Missing()
    out = svc._build_stock("600000", {"as_of": "2026-12-23"}, ttl_s=45)
    assert out["data_quality"]["quality"] == "degraded"
    assert out["meta"]["quality"] == "degraded"
    assert "kline" in out["meta"].get("quality_reason", "")

