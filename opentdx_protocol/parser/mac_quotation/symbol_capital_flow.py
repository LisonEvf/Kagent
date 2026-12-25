import json
import struct
from typing import override

from opentdx_protocol.const import MARKET
from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x1218, 2)
class SymbolCapitalFlow(BaseParser):
    def __init__(self, symbol: str, market: MARKET):
        self.body = struct.pack("<H8s16x21s", market.value, symbol.encode("gbk"), "Stock_ZJLX".encode("ascii"))

    @override
    def deserialize(self, data):
        # 头部 27 字节: market(H) key回显(12s) 7字节保留 记录数(H,=1) JSON长度(I)
        market, key, rec_count, json_len = struct.unpack("<H12s7xHI", data[:27])

        list_raw = data[27:27 + json_len]
        python_list = json.loads(list_raw.decode("gbk"))

        result = {
            "data": None,
            "key": key.decode("ascii", errors="replace").rstrip('\x00'),
            "rec_count": rec_count,
        }

        if len(python_list) >= 2:
            today_data = python_list[0]
            five_days_data = python_list[1]
            keys = [
                "今日主力流入", "今日主力流出", "今日散户流入", "今日散户流出",
                "5日主买", "5日主卖", "5日超大单净额", "5日大单净额", "5日中单净额", "5日小单净额",
            ]
            merged_data = today_data + five_days_data
            d = dict(zip(keys, merged_data))
            for k in keys:
                try:
                    d[k] = float(d[k])
                except (ValueError, TypeError):
                    pass
            d["今日主力净流入"] = d["今日主力流入"] - d["今日主力流出"]
            d["今日散户净流入"] = d["今日散户流入"] - d["今日散户流出"]
            d["5日主力净流入"] = d["5日主买"] - d["5日主卖"]
            result["data"] = d

        return result
