"""ETF 代码的市场判定（修复：沪市 5xxxxx ETF 被当成深市导致个股页全空）。"""

from __future__ import annotations

from kagent.data.enums import MARKET

from kagent.data.intraday_store import _old_symbol_to_instrument
from kagent.data.normalize import market_of_code
from kagent.data.catalog import symbol_of
from kagent.live.service import market_of


def test_etf_market_inference_covers_sh_sz_and_bj():
    assert market_of_code("510300") == "SH"
    assert market_of_code("588000") == "SH"
    assert market_of_code("159915") == "SZ"
    assert market_of_code("159788") == "SZ"
    # 北交所 92xxxx 必须先于沪市 9 开头判断
    assert market_of_code("920023") == "BJ"
    assert market_of_code("SH510300") == "SH"
    assert market_of_code("510300.SH") == "SH"
    assert market_of_code("CN.SH.510300") == "SH"


def test_service_market_of_accepts_etf():
    assert market_of("510300") is MARKET.SH
    assert market_of("588000") is MARKET.SH
    assert market_of("159915") is MARKET.SZ
    assert market_of("920023") is MARKET.BJ


def test_tdxview_symbol_and_old_intraday_keys_cover_etf():
    assert symbol_of("510300") == "CN.SH.510300"
    assert symbol_of("159915") == "CN.SZ.159915"
    assert _old_symbol_to_instrument("510300") == "CN.SH.510300"
    assert _old_symbol_to_instrument("159915") == "CN.SZ.159915"


def test_live_intraday_fetch_passes_market_enum(monkeypatch):
    """stock_tick_chart 需要 MARKET 枚举；传 'SH.510300' 字符串会静默返回 0 条。"""
    from kagent.live import api_iv_chart

    seen: dict = {}

    class _Client:
        def stock_tick_chart(self, mk, code):
            seen["mk"], seen["code"] = mk, code
            return [{"time": "09:30", "price": 1.0, "vol": 100}]

    class _Svc:
        def client(self):
            return _Client()

        def _retry(self, fn, **kwargs):
            return fn()

    import kagent.live.api as live_api

    monkeypatch.setattr(live_api, "get_service", lambda: _Svc())
    rows = api_iv_chart._fetch_live_intraday("510300")
    assert len(rows) == 1
    assert seen == {"mk": MARKET.SH, "code": "510300"}
