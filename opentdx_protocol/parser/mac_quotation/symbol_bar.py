from datetime import datetime
import struct
from typing import override

from opentdx_protocol.const import EX_MARKET, MARKET, PERIOD, ADJUST
from opentdx_protocol.parser.baseParser import BaseParser, register_parser
from opentdx_protocol.help import combine_to_datetime


@register_parser(0x122E, 1)
class SymbolBar(BaseParser):
    def __init__(self, market: MARKET | EX_MARKET, code: str, period: PERIOD, times: int = 1, start: int = 0, count: int = 700, fq: ADJUST = ADJUST.NONE):
        self.body = struct.pack("<H22sHH I HH bbb bH4s", market.value, code.encode("gbk"), period.value, times, start, count, fq.value, 1, 1, 0, 1, 0, b"")
        self.is_ex = isinstance(market, EX_MARKET)

    @override
    def deserialize(self, data):
        # 头部: market(H) symbol(12s) 10字节保留 period回显(B) pad(x) times回显(B) count(H) start(I)
        market, symbol, period, times, count, start = struct.unpack_from("<H12s10xBxBHI", data)
        count = min(count, max(0, (len(data) - 33) // 36))  # 防服务器异常 count 越界

        charts = []
        for i in range(count):
            ymd, time_num, open, high, low, close, amount, vol, float_shares = struct.unpack_from("<II7f", data, 33 + i * 36)

            charts.append({
                "datetime": combine_to_datetime(ymd, time_num, period < 4 or period == 7 or period == 8),
                "open": open,
                "high": high,
                "low": low,
                "close": close,
                "vol": vol,
                "amount": amount,
                "float_shares": float_shares,
            })

        tail_offset = 33 + count * 36
        # 尾部块 120 字节(与分时/多日分时协议共用): 原 5x 跳过区中前 4 字节实为一个未知 float
        # (×100 的整数, 观测值 000001=100400/600519=900/510050=215700, 含义待确认)
        name, decimal, category, vol_unit, unknown_tail, date_raw, time_raw, pre_close, open, high, low, close, momentum, vol, amount, tail_pad2, turnover, avg, industry = struct.unpack_from("<44sBHffx2I5ffIf12s2fI", data, tail_offset)

        return {
            "market": MARKET(market) if not self.is_ex else EX_MARKET(market),
            "code": symbol.decode("gbk").rstrip('\x00'),
            "name": name.decode("gbk").rstrip('\x00'),
            "decimal": decimal,
            "category": category,
            "vol_unit": vol_unit,
            "time": datetime(date_raw // 10000, (date_raw % 10000) // 100, date_raw % 100, time_raw // 10000, (time_raw % 10000) // 100, time_raw % 100),
            "pre_close": pre_close,
            "open": open,
            "high": high,
            "low": low,
            "close": close,
            "momentum": momentum,
            "vol": vol,
            "amount": amount,
            "turnover": turnover,
            "avg": avg,
            "industry": industry,
            "period": PERIOD(period),
            "times": times,
            "count": count,
            "start": start,
            "charts": charts,
            "unknown_tail": unknown_tail,
            "tail_pad": tail_pad2.hex(),
        }
