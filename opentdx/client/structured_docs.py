"""Adapters for opentdxd native structured document replies.

The C++ service already parsed the upstream TDX document into named JSON
fields.  These helpers turn that document into the same Python shapes the
legacy binary parsers return, so Kagent's public API stays unchanged while
skipping C++ TDX assembly and the Python binary deserializer.
"""

from __future__ import annotations

import json
import struct
from datetime import datetime, time

from opentdx.const import ADJUST, EX_MARKET, MARKET, PERIOD, SORT_ORDER, SORT_TYPE
from opentdx.parser.mac_quotation import (
    Auction, BoardList, BoardMembersQuotes, SymbolBar, SymbolInfo,
    SymbolBelongBoard, SymbolCapitalFlow, SymbolQuotes, SymbolTickChart,
)
from opentdx.utils.bitmap import PresetField
from opentdx_protocol.help import combine_to_datetime


def _decode_gbk_hex(value: str | None, *, rstrip: bool = False) -> str:
    raw = bytes.fromhex(value or "")
    text = raw.decode("gbk", errors="ignore")
    return text.rstrip("\x00") if rstrip else text.replace("\x00", "")


def _market_enum(value):
    try:
        return MARKET(value) if int(value) <= 3 else EX_MARKET(value)
    except ValueError:
        try:
            return EX_MARKET(value)
        except ValueError:
            return EX_MARKET.TEMP_STOCK


def _market_for_requested(value, requested_market):
    try:
        return EX_MARKET(value) if isinstance(requested_market, EX_MARKET) else MARKET(value)
    except ValueError:
        return _market_enum(value)


def _f32(value) -> float:
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def kline_charts(doc: dict, *, period, requested_market, hk_lot: bool) -> list[dict]:
    p = period.value if isinstance(period, PERIOD) else int(period)
    daily_flag = p < 4 or p == 7 or p == 8
    out: list[dict] = []
    for c in doc.get("charts") or []:
        bar = {
            "datetime": combine_to_datetime(int(c["ymd"]), int(c["time_num"]), daily_flag),
            "open": c.get("open"),
            "high": c.get("high"),
            "low": c.get("low"),
            "close": c.get("close"),
            "vol": float(c.get("vol") or 0),
            "amount": float(c.get("amount") or 0),
            "float_shares": c.get("float_shares"),
        }
        if hk_lot and bar.get("vol"):
            bar["vol"] = bar["vol"] * 100
        fs = (bar.get("float_shares") or 0) * 10000
        bar["float_shares"] = fs
        bar["turnover"] = round(bar["vol"] / fs * 100, 2) if fs > 1 and bar.get("vol") else 0
        out.append(bar)
    return out


def tick_charts(doc: dict) -> list[dict]:
    out: list[dict] = []
    for c in doc.get("charts") or []:
        minutes = int(c.get("minutes") or 0)
        out.append({
            "time": time(minutes // 60 % 24, minutes % 60),
            "price": c.get("price"),
            "avg": c.get("avg"),
            "vol": c.get("vol"),
            "momentum": c.get("momentum", 0.0),
        })
    return out


def auction_result(doc: dict, requested_market) -> dict:
    return {
        "market": _market_for_requested(doc.get("market"), requested_market),
        "code": _decode_gbk_hex(doc.get("code_hex")) or str(doc.get("code") or ""),
        "items": [
            {
                "time": time(int(i.get("time_sec") or 0) // 3600,
                             (int(i.get("time_sec") or 0) % 3600) // 60,
                             int(i.get("time_sec") or 0) % 60),
                "price": i.get("price"),
                "matched": i.get("matched"),
                "unmatched": i.get("unmatched"),
            }
            for i in doc.get("items") or []
        ],
    }


def board_list_items(doc: dict) -> list[dict]:
    return [
        {
            "market": _market_enum(it.get("market")),
            "code": _decode_gbk_hex(it.get("code_hex")),
            "name": _decode_gbk_hex(it.get("name_hex")),
            "price": it.get("price"),
            "rise_speed": it.get("rise_speed"),
            "pre_close": it.get("pre_close"),
            "symbol_market": _market_enum(it.get("symbol_market")),
            "symbol_code": _decode_gbk_hex(it.get("symbol_code_hex")),
            "symbol_name": _decode_gbk_hex(it.get("symbol_name_hex")),
            "symbol_price": it.get("symbol_price"),
            "symbol_rise_speed": it.get("symbol_rise_speed"),
            "symbol_pre_close": it.get("symbol_pre_close"),
            "pad1": it.get("pad1_hex", ""),
            "pad2": it.get("pad2_hex", ""),
        }
        for it in doc.get("items") or []
    ]


def _quote_row(row: dict) -> dict:
    out: dict = {
        "market": _market_enum(row.get("market")),
        "code": _decode_gbk_hex(row.get("code_hex")),
        "name": _decode_gbk_hex(row.get("name_hex")),
    }
    for key, value in row.items():
        if key in ("market", "code_hex", "name_hex") or key.endswith("_bits"):
            continue
        if key == "ah_code" and isinstance(value, str) and value:
            # Mirrors bitmap._post_ah_code: A-share board codes are 5 digits,
            # extended-market codes are 6.
            width = 5 if row.get("market") in (0, 1, 2) else 6
            out[key] = value.zfill(width)
        else:
            out[key] = value
    for key in ("total_shares", "float_shares"):
        if out.get(key):
            out[key] = out[key] * 10000
    return out


def quote_rows(doc: dict) -> list[dict]:
    return [_quote_row(r) for r in doc.get("stocks") or []]


def symbol_info(doc: dict, requested_market) -> dict:
    pad1 = bytes.fromhex(doc.get("pad1_hex") or "")
    pad2 = bytes.fromhex(doc.get("pad2_hex") or "")
    trailing = bytes.fromhex(doc.get("trailing_hex") or "")
    price_decimals = pad1[0] if len(pad1) >= 1 else 0
    per_hand = struct.unpack_from("<f", pad1, 1)[0] if len(pad1) >= 5 else 0.0
    u_static = struct.unpack_from("<I", pad1, 14)[0] if len(pad1) >= 18 else 0
    nav = struct.unpack_from("<f", pad2, 4)[0] if len(pad2) >= 8 else 0.0
    unknown_tail = struct.unpack_from("<f", trailing, 16)[0] if len(trailing) >= 20 else 0.0
    date_raw = int(doc.get("date_raw") or 0)
    time_raw = int(doc.get("time_raw") or 0)
    return {
        "market": _market_for_requested(doc.get("market"), requested_market),
        "code": _decode_gbk_hex(doc.get("code_hex")).rstrip("\x00"),
        "name": _decode_gbk_hex(doc.get("name_hex")).rstrip("\x00"),
        "time": datetime(date_raw // 10000, (date_raw % 10000) // 100, date_raw % 100,
                         time_raw // 10000, (time_raw % 10000) // 100, time_raw % 100),
        "activity": doc.get("activity"),
        "pre_close": doc.get("pre_close"),
        "open": doc.get("open"),
        "high": doc.get("high"),
        "low": doc.get("low"),
        "close": doc.get("close"),
        "momentum": doc.get("momentum"),
        "vol": doc.get("vol"),
        "amount": doc.get("amount"),
        "inside_volume": doc.get("inside_volume"),
        "outside_volume": doc.get("outside_volume"),
        "decimal": doc.get("decimal"),
        "price_decimals": price_decimals,
        "per_hand": per_hand,
        "trade_count": doc.get("c"),
        "vr": doc.get("vr"),
        "turnover": doc.get("turnover"),
        "avg": doc.get("avg"),
        "nav": nav,
        "extra": [doc.get("a"), doc.get("b"), u_static, unknown_tail],
    }


def get_kline_charts(client, *, market, code, period, times=1, start=0, count=700,
                     adjust=ADJUST.NONE, hk_lot=False) -> list[dict]:
    parser = SymbolBar(market=market, code=code, period=period, times=times,
                       start=start, count=count, fq=adjust)
    doc = client.call_structured(parser)
    if not doc:
        return []
    return kline_charts(doc, period=period, requested_market=market, hk_lot=hk_lot)


def get_tick_charts(client, *, market, code, query_date=None) -> list[dict]:
    parser = SymbolTickChart(market=market, code=code, query_date=query_date)
    doc = client.call_structured(parser)
    if not doc:
        return []
    return tick_charts(doc)


def get_auction(client, *, market, code, start=0, count=500) -> dict | None:
    parser = Auction(market, code, start, count)
    doc = client.call_structured(parser)
    if not doc:
        return None
    return auction_result(doc, market)


def get_board_list_page(client, *, market, start=0, page_size=150) -> list[dict]:
    parser = BoardList(board_type=market, start=start, page_size=page_size)
    doc = client.call_structured(parser)
    if not doc:
        return []
    return board_list_items(doc)


def get_board_members_page(client, *, board_symbol, start=0, page_size=80, sort_type=None,
                           sort_order=None, fields=None, exclude_flags=None) -> list[dict]:
    parser = BoardMembersQuotes(
        board_symbol=board_symbol,
        sort_type=sort_type if sort_type is not None else SORT_TYPE.CHANGE_PCT,
        start=start,
        page_size=page_size,
        sort_order=sort_order if sort_order is not None else SORT_ORDER.NONE,
        fields=fields if fields else PresetField.COMMON,
        exclude_flags=exclude_flags,
    )
    doc = client.call_structured(parser)
    if not doc:
        return []
    return quote_rows(doc)


def get_quotes_page(client, *, pairs, fields=None) -> list[dict]:
    parser = SymbolQuotes(code_list=pairs, fields=fields if fields else PresetField.COMMON)
    doc = client.call_structured(parser)
    if not doc:
        return []
    return quote_rows(doc)


def get_symbol_info(client, *, market, code) -> dict | None:
    parser = SymbolInfo(market, code)
    doc = client.call_structured(parser)
    if not doc:
        return None
    return symbol_info(doc, market)


def get_belong_board_doc(client, *, market, code) -> dict | None:
    parser = SymbolBelongBoard(symbol=code, market=market)
    doc = client.call_structured(parser)
    if not doc:
        return None
    raw = bytes.fromhex(doc.get("json_text_hex") or "").decode("gbk", errors="replace")
    rows = json.loads(raw)
    data = []
    if rows:
        n = len(rows[0])
        keys = None
        if n == 9:
            keys = ["board_type", "market", "board_symbol", "board_symbol_name",
                    "close", "pre_close", "涨停数", "跌停数", "最相似"]
        elif n == 13:
            keys = ["board_type", "market", "board_symbol", "board_symbol_name",
                    "close", "pre_close", "speed_pct", "symbol_market", "symbol",
                    "symbol_name", "symbol_close", "symbol_pre_close", "symbol_speed_pct"]
        if keys:
            for row in rows:
                d = dict(zip(keys, row))
                for col in ("close", "pre_close"):
                    if col in d:
                        try:
                            d[col] = float(d[col])
                        except (ValueError, TypeError):
                            pass
                data.append(d)
        else:
            data = rows
    return {"data": data}


def get_capital_flow_doc(client, *, market, code) -> dict | None:
    parser = SymbolCapitalFlow(symbol=code, market=market)
    doc = client.call_structured(parser)
    if not doc:
        return None
    raw = bytes.fromhex(doc.get("json_text_hex") or "").decode("gbk", errors="replace")
    rows = json.loads(raw)
    data = None
    if len(rows) >= 2:
        keys = ["今日主力流入", "今日主力流出", "今日散户流入", "今日散户流出",
                "5日主买", "5日主卖", "5日超大单净额", "5日大单净额", "5日中单净额", "5日小单净额"]
        d = dict(zip(keys, rows[0] + rows[1]))
        for k in keys:
            try:
                d[k] = float(d[k])
            except (ValueError, TypeError):
                pass
        d["今日主力净流入"] = d["今日主力流入"] - d["今日主力流出"]
        d["今日散户净流入"] = d["今日散户流入"] - d["今日散户流出"]
        d["5日主力净流入"] = d["5日主买"] - d["5日主卖"]
        data = d
    return {"data": data}
