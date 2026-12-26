"""JSON documents from opentdxd RPC → legacy Kagent response shapes.

No Python opentdx parser is imported here: the C++ service owns request
construction and semantic parsing; this module only restores the small set of
Python conveniences (enums, datetime, share units) that callers expect.
"""

from __future__ import annotations

import json
import struct
from datetime import datetime, time, timedelta

from kagent.data.enums import EX_MARKET, MARKET, PERIOD


def combine_to_datetime(ymd, date_num, format_tdx_time=False):
    s = str(ymd)
    dt = datetime(int(s[:4]), int(s[4:6]), int(s[6:8]), date_num // 3600,
                  (date_num % 3600) // 60, date_num % 60)
    if format_tdx_time and 0 <= dt.hour <= 5:
        dt += timedelta(days=1)
    return dt


def _decode_gbk_hex(value: str | None, *, rstrip: bool = False) -> str:
    text = bytes.fromhex(value or "").decode("gbk", errors="ignore")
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


def kline_charts(doc: dict, *, period, hk_lot: bool) -> list[dict]:
    p = period.value if isinstance(period, PERIOD) else int(period)
    daily_flag = p < 4 or p == 7 or p == 8
    out: list[dict] = []
    for c in doc.get("charts") or []:
        bar = {
            "datetime": combine_to_datetime(int(c["ymd"]), int(c["time_num"]), daily_flag),
            "open": c.get("open"), "high": c.get("high"),
            "low": c.get("low"), "close": c.get("close"),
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
            "price": c.get("price"), "avg": c.get("avg"),
            "vol": c.get("vol"), "momentum": c.get("momentum", 0.0),
        })
    return out


def auction_result(doc: dict, requested_market) -> dict:
    items = []
    for i in doc.get("items") or []:
        sec = int(i.get("time_sec") or 0)
        items.append({
            "time": time(sec // 3600, (sec % 3600) // 60, sec % 60),
            "price": i.get("price"), "matched": i.get("matched"),
            "unmatched": i.get("unmatched"),
        })
    return {
        "market": _market_for_requested(doc.get("market"), requested_market),
        "code": _decode_gbk_hex(doc.get("code_hex")) or str(doc.get("code") or ""),
        "items": items,
    }


def board_list_items(doc: dict) -> list[dict]:
    return [
        {
            "market": _market_enum(it.get("market")),
            "code": _decode_gbk_hex(it.get("code_hex")),
            "name": _decode_gbk_hex(it.get("name_hex")),
            "price": it.get("price"), "rise_speed": it.get("rise_speed"),
            "pre_close": it.get("pre_close"),
            "symbol_market": _market_enum(it.get("symbol_market")),
            "symbol_code": _decode_gbk_hex(it.get("symbol_code_hex")),
            "symbol_name": _decode_gbk_hex(it.get("symbol_name_hex")),
            "symbol_price": it.get("symbol_price"),
            "symbol_rise_speed": it.get("symbol_rise_speed"),
            "symbol_pre_close": it.get("symbol_pre_close"),
            "pad1": it.get("pad1_hex", ""), "pad2": it.get("pad2_hex", ""),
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
        "pre_close": doc.get("pre_close"), "open": doc.get("open"),
        "high": doc.get("high"), "low": doc.get("low"), "close": doc.get("close"),
        "momentum": doc.get("momentum"), "vol": doc.get("vol"),
        "amount": doc.get("amount"), "inside_volume": doc.get("inside_volume"),
        "outside_volume": doc.get("outside_volume"), "decimal": doc.get("decimal"),
        "price_decimals": price_decimals, "per_hand": per_hand,
        "trade_count": doc.get("c"), "vr": doc.get("vr"),
        "turnover": doc.get("turnover"), "avg": doc.get("avg"),
        "nav": nav,
        "extra": [doc.get("a"), doc.get("b"), u_static, unknown_tail],
    }


def belong_board_data(doc: dict) -> list[dict]:
    rows = json.loads(bytes.fromhex(doc.get("json_text_hex") or "").decode("gbk", errors="replace"))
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
    return data


def capital_flow_data(doc: dict) -> dict | None:
    rows = json.loads(bytes.fromhex(doc.get("json_text_hex") or "").decode("gbk", errors="replace"))
    if len(rows) < 2:
        return None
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
    return d
