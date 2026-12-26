"""Native structured opentdxd transport: adapters + live parity with legacy frames."""

from __future__ import annotations

import struct
from datetime import date, datetime, time

import pytest

from opentdx.client.structured_docs import (
    auction_result,
    board_list_items,
    kline_charts,
    quote_rows,
    symbol_info,
    tick_charts,
)
from opentdx.const import MARKET, PERIOD


def test_kline_adapter_builds_legacy_shaped_charts():
    doc = {"charts": [{
        "ymd": 20261225, "time_num": 0,
        "open": 10.38, "high": 10.60, "low": 10.38, "close": 10.50,
        "vol": 46418372, "amount": 487937792, "float_shares": 3330583.75,
    }]}
    out = kline_charts(doc, period=PERIOD.DAILY, requested_market=MARKET.SH, hk_lot=False)
    assert out == [{
        "datetime": datetime(2026, 12, 25),
        "open": 10.38, "high": 10.60, "low": 10.38, "close": 10.50,
        "vol": 46418372.0, "amount": 487937792.0,
        "float_shares": 33305837500.0, "turnover": 0.14,
    }]


def test_tick_auction_and_board_adapters():
    tick = tick_charts({"charts": [{"minutes": 570, "price": 10.84, "avg": 10.83,
                                     "vol": 6648, "momentum": 0.0}]})
    assert tick == [{"time": time(9, 30), "price": 10.84, "avg": 10.83,
                     "vol": 6648, "momentum": 0.0}]

    auction = auction_result({
        "market": 1, "code_hex": "363030303030", "items": [
            {"time_sec": 33300, "price": 10.74, "matched": 35, "unmatched": 56}
        ],
    }, MARKET.SH)
    assert auction["market"] is MARKET.SH
    assert auction["code"] == "600000"
    assert auction["items"] == [{"time": time(9, 15), "price": 10.74,
                                 "matched": 35, "unmatched": 56}]

    board = board_list_items({"items": [{
        "market": 1, "code_hex": "383831333935",
        "name_hex": "b1a3cfd5" + "00" * 16,
        "price": 1423.48, "rise_speed": -0.12, "pre_close": 1400.47,
        "symbol_market": 1, "symbol_code_hex": "363031333139",
        "symbol_name_hex": "d6d0b9fac8cbb1a3" + "00" * 16,
        "symbol_price": 7.49, "symbol_rise_speed": 0.13, "symbol_pre_close": 7.22,
        "pad1_hex": "00" * 16, "pad2_hex": "00" * 16,
    }]})
    assert board[0]["code"] == "881395" and board[0]["name"] == "保险"
    assert board[0]["symbol_code"] == "601319" and board[0]["symbol_name"] == "中国人保"
    assert board[0]["market"] is MARKET.SH


def test_quote_row_adapter_decodes_names_and_normalizes_shares():
    doc = {"stocks": [{
        "market": 1, "code_hex": "363030303030" + "00" * 6,
        "name_hex": "c6d6b7a2d2f8d0d0" + "00" * 16,
        "pre_close": 10.81, "pre_close_bits": 1093465539,
        "total_shares": 3330583.75, "total_shares_bits": 1246447711,
        "float_shares": 3330583.75, "float_shares_bits": 1246447711,
        "ah_code": "601318",
    }]}
    row = quote_rows(doc)[0]
    assert row["market"] is MARKET.SH
    assert row["code"] == "600000" and row["name"] == "浦发银行"
    assert row["total_shares"] == 33305837500.0
    assert row["float_shares"] == 33305837500.0
    assert "pre_close_bits" not in row and "total_shares_bits" not in row
    assert row["ah_code"] == "601318"


def test_symbol_info_adapter_restores_fields_from_padding_hex():
    pad1 = bytearray(20)
    pad1[0] = 2
    struct.pack_into("<f", pad1, 1, 100.0)
    struct.pack_into("<I", pad1, 14, 2260)
    pad2 = bytearray(20)
    struct.pack_into("<f", pad2, 4, 3330583.75)
    trailing = bytearray(22)
    struct.pack_into("<f", trailing, 16, 25400.0)
    doc = {
        "market": 1, "code_hex": "363030303030" + "00" * 6,
        "name_hex": "c6d6b7a2d2f8d0d0" + "00" * 16,
        "date_raw": 20261225, "time_raw": 153002, "activity": 4062,
        "pre_close": 10.81, "open": 10.83, "high": 11.0, "low": 10.81, "close": 10.9,
        "momentum": 0.0, "vol": 401137, "amount": 438503616,
        "inside_volume": 160734, "outside_volume": 240404, "decimal": 2,
        "a": 71, "b": 33305837568.0, "c": 47138,
        "vr": 0.7395, "turnover": 0.1204, "avg": 10.93,
        "pad1_hex": pad1.hex(), "pad2_hex": pad2.hex(), "trailing_hex": trailing.hex(),
    }
    out = symbol_info(doc, MARKET.SH)
    assert out["code"] == "600000" and out["name"] == "浦发银行"
    assert out["time"] == datetime(2026, 12, 25, 15, 30, 2)
    assert out["price_decimals"] == 2
    assert out["per_hand"] == 100.0
    assert out["nav"] == 3330583.75
    assert out["extra"] == [71, 33305837568.0, 2260, 25400.0]


@pytest.mark.live
def test_live_structured_replies_match_legacy_frames(monkeypatch, tmp_path):
    """Network + real opentdxd binary; excluded from default pytest."""
    from opentdx import ADJUST, BOARD_TYPE, TdxClient
    from opentdx.utils.bitmap import PresetField

    from kagent.data import opentdxd

    monkeypatch.setenv("KAGENT_OPENTDXD_STATE_DB", str(tmp_path / "state.duckdb"))
    monkeypatch.setenv("KAGENT_OPENTDXD_LOG", str(tmp_path / "daemon.log"))
    handle = opentdxd.ensure_started()
    if handle is None:
        pytest.skip("opentdxd binary unavailable")
    old = TdxClient(share_connection=False, endpoint=handle.endpoint)
    new = TdxClient(share_connection=False, endpoint=handle.endpoint, structured_docs=True)
    old.__enter__()
    new.__enter__()
    try:
        cases = [
            lambda c: c.stock_kline(MARKET.SH, "600000", PERIOD.DAILY, count=5, adjust=ADJUST.QFQ),
            lambda c: c.stock_tick_chart(MARKET.SH, "600000"),
            lambda c: c.stock_tick_chart(MARKET.SH, "600000", query_date=date(2026, 12, 18)),
            lambda c: c.stock_auction(MARKET.SH, "600000"),
            lambda c: c.stock_board_list(BOARD_TYPE.ALL, count=10),
            lambda c: c.stock_board_members("881001", count=20),
            lambda c: c.stock_belong_board(MARKET.SH, "600000"),
            lambda c: c.stock_capital_flow(MARKET.SH, "600000"),
            lambda c: c.stock_quotes_fields([(MARKET.SH, "600000")]),
            lambda c: c.stock_quotes_fields([(MARKET.SH, "600000")], PresetField.HANDICAP),
            lambda c: c.stock_symbol_info(MARKET.SH, "600000"),
        ]
        for call in cases:
            assert call(new) == call(old)
    finally:
        new.__exit__(None, None, None)
        old.__exit__(None, None, None)
        opentdxd.stop()
