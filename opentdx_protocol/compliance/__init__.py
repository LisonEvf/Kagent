"""协议一致性测试向量（golden frames）的构造与规范化工具。

golden_frames.json 由 tools/capture_protocol_golden.py 从真实服务器抓取。
这里负责：
  - build_vector_parsers()：按名字重建抓取时使用的 parser（构造参数固定）
  - jsonable()：把解码结果规范成 JSON 可比较的形式
"""
from __future__ import annotations

import base64
import math
from datetime import date, datetime, time
from enum import Enum

from opentdx_protocol.bitmap import PresetField
from opentdx_protocol.const import (ADJUST, BOARD_TYPE, MARKET, PERIOD)
from opentdx_protocol.parser.mac_quotation import (
    Auction, BoardList, BoardMembersQuotes, HeartBeat, ServerInfo,
    SymbolBar, SymbolBelongBoard, SymbolCapitalFlow, SymbolInfo,
    SymbolQuotes, SymbolTickChart, SymbolTransaction, TickCharts, Unusual,
)


def jsonable(o):
    """datetime/Enum/NaN/bytes → JSON 可表示形式（与抓取脚本一致）。"""
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, Enum):
        return o.name
    if isinstance(o, (datetime, date, time)):
        return o.isoformat()
    if isinstance(o, (bytes, bytearray)):
        return {"__b64__": base64.b64encode(bytes(o)).decode()}
    if isinstance(o, float):
        if math.isnan(o) or math.isinf(o):
            return None
        return o
    return o


def build_vector_parsers() -> list[tuple[str, object]]:
    """与 tools/capture_protocol_golden.py 的抓取顺序/参数保持一致。"""
    return [
        ("heartbeat", HeartBeat()),
        ("server_info", ServerInfo()),
        ("symbol_info", SymbolInfo(MARKET.SZ, "000001")),
        ("quotes_common", SymbolQuotes([(MARKET.SZ, "000001")], PresetField.COMMON)),
        ("quotes_handicap", SymbolQuotes([(MARKET.SZ, "000001")],
                                         PresetField.COMMON + PresetField.HANDICAP)),
        ("kline_daily_5", SymbolBar(MARKET.SZ, "000001", PERIOD.DAILY,
                                    times=1, start=0, count=5, fq=ADJUST.NONE)),
        ("tick_chart", SymbolTickChart(MARKET.SZ, "000001")),
        ("trade_30", SymbolTransaction(MARKET.SZ, "000001", count=30)),
        ("auction", Auction(MARKET.SZ, "000001")),
        ("capital_flow", SymbolCapitalFlow("000001", MARKET.SZ)),
        ("belong_board", SymbolBelongBoard("000001", MARKET.SZ)),
        ("board_list", BoardList(BOARD_TYPE.HY, 0, 10)),
        ("board_members", BoardMembersQuotes("881001", page_size=10)),
        ("unusual", Unusual(MARKET.SH, 0, 10)),
        ("tick_charts", TickCharts(MARKET.SZ, "000001")),
    ]
