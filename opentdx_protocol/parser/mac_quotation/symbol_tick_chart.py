from datetime import date, datetime, time
import struct

from opentdx_protocol.const import EX_MARKET, MARKET
from opentdx_protocol.parser.baseParser import BaseParser, register_parser

@register_parser(0x122D, 1)
class SymbolTickChart(BaseParser):
    def __init__(self, market: MARKET | EX_MARKET, code: str, query_date: date = None):
        self.is_ex = isinstance(market, EX_MARKET)
        ymd = query_date.year * 10000 + query_date.month * 100 + query_date.day if query_date else 0
        self.body = struct.pack("<H22sI5H", market.value, code.encode("gbk"), ymd, 1, 0, 0, 0, 0)

    def deserialize(self, data):
        # 头部: market(H) code(22s) 数据日期(I) 标志(B,=1) 昨收(f) count(H)
        market, code, query_date, reserved_flags, pre_close_head, count = struct.unpack("<H22sIBfH", data[:35])
        count = min(count, max(0, (len(data) - 35) // 18))  # 防服务器异常 count 越界

        charts = []
        for i in range(count):
            minutes, price, avg, vol, momentum = struct.unpack("<HffIf", data[35 + i * 18: 35 + (i + 1) * 18])
            charts.append({
                'time': time(minutes // 60 % 24, minutes % 60),
                "price": price,
                "avg": avg,
                "vol": vol,
                "momentum": momentum
            })

        tail_offset = 35 + count * 18
        # 尾部块 120 字节(与K线协议共用): 原 5x 跳过区中前 4 字节实为一个未知 float
        name, decimal, category, vol_unit, unknown_tail, date_raw, time_raw, pre_close, open, high, low, close, momentum, vol, amount, tail_pad2, turnover, avg, industry = struct.unpack_from("<44sBHffx2I5ffIf12s2fI", data, tail_offset)

        return {
            "market": MARKET(market) if not self.is_ex else EX_MARKET(market),
            "code": code.decode("gbk").replace('\x00', ''),
            "name": name.decode("gbk").replace('\x00', ''),
            "decimal": decimal,
            "category": category,
            "vol_unit": vol_unit,
            "time": datetime(date_raw//10000, (date_raw%10000)//100, date_raw%100, time_raw//10000, (time_raw%10000)//100, time_raw%100),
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
            "charts": charts,
            "query_date": query_date,
            "reserved_flags": reserved_flags,
            "ref_price": pre_close_head,  # 头部昨收(与尾部 pre_close 一致)
            "unknown_tail": unknown_tail,
            "tail_pad": tail_pad2.hex(),
        }
