from datetime import date, datetime, time
import struct
from opentdx_protocol.const import MARKET, EX_MARKET
from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x123E, 1)
class TickCharts(BaseParser):
    def __init__(self, market: MARKET | EX_MARKET, code: str, query_date: date = None, days: int = 5):
        self.is_ex = isinstance(market, EX_MARKET)
        start_day = query_date.year * 10000 + query_date.month * 100 + query_date.day if query_date else 0
        self.body = struct.pack('<H22sIHH6x', market.value, code.encode('gbk'), start_day, days, 1)

    def deserialize(self, data):
        market, code = struct.unpack_from('<H22s', data, 0)

        pre_closes = struct.unpack_from('<5I5f', data, 24)
        # [64:66] 天数 [66] 标志(=1) [67:69] 每日点数(A股=240) [69:71] 总点数
        count, send_last, page_size, total = struct.unpack_from('<HBHH', data, 64)
        page_size = max(page_size, 1)
        # 防服务器异常 count/page_size 越界
        count = min(count, max(0, (len(data) - 71) // (page_size * 14)))

        charts = []
        for d in range(count):
            ticks = []
            for t in range(page_size):
                index = d * page_size + t
                # vol 为 32 位(原 H+H 拆分错误: 大单分钟 vol 会超过 65535, 高 16 位被误当保留字段)
                minutes, price, avg, vol = struct.unpack_from('<HffI', data, 71 + index * 14)

                ticks.append({
                    'minutes': time(minutes // 60, minutes % 60),
                    'price': price,
                    'avg': avg,
                    'vol': vol,
                })
            charts.append({
                'date': date(pre_closes[d] // 10000, (pre_closes[d] % 10000) // 100, pre_closes[d] % 100),
                'pre_close': pre_closes[d + 5],
                'ticks': ticks
            })

        tail_offset = 71 + count * page_size * 14
        # 尾部块 120 字节(与K线/分时协议共用): 原 5x 跳过区中前 4 字节实为一个未知 float
        name, decimal, category, vol_unit, unknown_tail, date_raw, time_raw, pre_close, open, high, low, close, momentum, vol, amount, tail_pad2, turnover, avg, industry = struct.unpack_from("<44sBHffx2I5ffIf12s2fI", data, tail_offset)

        return {
            'market': MARKET(market) if not self.is_ex else EX_MARKET(market),
            'code': code.decode('gbk').rstrip('\x00'),
            'name': name.decode('gbk').rstrip('\x00'),
            'decimal': decimal,
            'category': category,
            'vol_unit': vol_unit,
            'time': datetime(date_raw // 10000, (date_raw % 10000) // 100, date_raw % 100, time_raw // 10000, (time_raw % 10000) // 100, time_raw % 100),
            'pre_close': pre_close,
            'open': open,
            'high': high,
            'low': low,
            'close': close,
            'momentum': momentum,
            'vol': vol,
            'amount': amount,
            'turnover': turnover,
            'avg': avg,
            'industry': industry,
            'charts': charts,
            'send_last': send_last,
            'total': total,
            'unknown_tail': unknown_tail,
            'tail_pad': tail_pad2.hex(),
        }
