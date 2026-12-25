import struct
from typing import override

from opentdx_protocol.parser.baseParser import BaseParser, register_parser

MAX_COUNT = 1000


@register_parser(0x2562, 1)
class GoodsList(BaseParser):
    """扩展市场商品列表 — 返回期货/期权/股票/ETF 等品种、分类、代码信息

    记录布局 (48 字节): category(H) + name(23s) + u(H) + index(I) + switch(B)
                        + 尾部 16 字节(布局随 u 漂移, 见下)

    尾部 16 字节 (struct '<fffHH'):
      普通型 (u∈{31,32}, 股票/农产品期货):  f1=涨跌幅%, f2≈0, f3=最新价
      特殊型 (u 其他, ETF/工业品期货):     f1=最新价,  f2=成交量, f3=0
      解析时用启发式 (|f1|<100 且 f3>0 → 普通型) 区分, 鲁棒于 u 值域扩展。
    """

    def __init__(self, market: int, start: int = 0, count: int = 600):
        if count > MAX_COUNT:
            raise ValueError(f"count 不能超过 {MAX_COUNT}，当前: {count}")
        self.body = struct.pack('<HII', market, start, count)

    @override
    def deserialize(self, data):
        count, = struct.unpack('<H', data[:2])
        count = min(count, max(0, (len(data) - 2) // 48))  # 防服务器异常 count 越界
        result = []

        for i in range(count):
            offset = 2 + i * 48
            category, name, u, index, switch, f1, f2, f3, h1, h2 = struct.unpack_from(
                '<H23sHIBfffHH', data, offset,
            )
            # 普通型: f1=涨跌幅%(通常 |x|<100) 且 f3=最新价(>0)；否则特殊型: f1=最新价, f2=成交量
            if abs(f1) < 100 and f3 > 0:
                price, volume, change_pct = f3, 0, f1
            else:
                price, volume, change_pct = f1, f2, 0.0
            result.append({
                'name': name.decode('gbk').rstrip('\x00'),
                'category': category,
                'u': u,
                'index': index,
                'switch': switch,
                'price': price,
                'volume': volume,
                'change_pct': change_pct,
                'h1': h1,   # 语义待确认（观测: 股票/期货 3840~5376, ETF 4096）
                'h2': h2,   # 语义待确认（观测: 股票/期货 5900/0, ETF 9）
            })

        return result
