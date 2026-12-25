from datetime import datetime
import struct
from opentdx_protocol.const import MARKET, EX_MARKET
from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x122A, 1)
class SymbolInfo(BaseParser):
    def __init__(self, market: MARKET | EX_MARKET, code: str):
        self.is_ex = isinstance(market, EX_MARKET)
        self.body = struct.pack('<H22sI12x', market.value, code.encode('gbk'), 1)

    def deserialize(self, data):
        # data[0:4]: 记录数(=1), data[4:8]: 保留(全零)
        rec_count, = struct.unpack_from('<I', data, 0)
        market, code, name = struct.unpack_from('<H22s44s', data, 8)

        # data[76:96]: 品种静态参数(此前误注为全零填充)
        #   [76]    B  价格小数位: 股票=2, ETF等基金=3
        #   [77:81] f  每手股数(=100.0)
        #   [81:85] f  价格单位系数(=1.0)
        #   [85]    B  标志(=1)
        #   [86:90] I  保留(=0)
        #   [90:94] I  未知(随品种变化, 观测值 000001=5435/600519=284/510050=50748)
        #   [94:96] H  常量(=5)
        price_decimals, per_hand, price_unit, static_flag, _, u_static, _ = struct.unpack_from('<BffBIIH', data, 76)

        date_raw, time_raw, activity, pre_close, open, high, low, close, momentum, vol, amount, inside_volume, outside_volume = struct.unpack_from('<III5ffIfII', data, 96)
        # data[148:194]: decimal(H) a(I) b(f) + 未知区 + c=总笔数(I) 量比 换手率 均价
        #   [158:162] 保留(=0)
        #   [162:166] f  ETF=净值IOPV近似(510050=3.0625/159915=3.5045, 略低于现价);
        #             个股含义未知(600519 观测 125008.16, 000001=0); 指数=0
        #   [166:170] I  指数观测到 20(999999), 其余=0; [170:178] 保留(=0)
        decimal, a, b, nav, c, vr, turnover, avg = struct.unpack_from('<HIf4xf12xI3f', data, 148)
        # data[194:216]: 尾部, [210:214] 有一个未知 float(与K线/分时尾部块同源, ×100 的整数)
        #   指数(999999)观测: [202:206]=258 [206:210]=2071, 其余品种全零
        unknown_tail, = struct.unpack_from('<f', data, 210) if len(data) >= 214 else (0.0,)

        return {
            'market': MARKET(market) if not self.is_ex else EX_MARKET(market),
            'code': code.decode("gbk").rstrip('\x00'),
            'name': name.decode("gbk").rstrip('\x00'),
            'time': datetime(year=date_raw // 10000, month=(date_raw % 10000) // 100, day=date_raw % 100, hour=time_raw // 10000, minute=(time_raw % 10000) // 100, second=time_raw % 100),
            'activity': activity,
            'pre_close': pre_close,
            'open': open,
            'high': high,
            'low': low,
            'close': close,
            'momentum': momentum,
            'vol': vol,
            'amount': amount,
            'inside_volume': inside_volume,
            'outside_volume': outside_volume,
            'decimal': decimal,
            'price_decimals': price_decimals,
            'per_hand': per_hand,
            'trade_count': c,   # 总成交笔数(与 vol/avg 交叉验证)
            'vr': vr,
            'turnover': turnover,
            'avg': avg,
            'nav': nav,
            'extra': [a, b, u_static, unknown_tail],
        }
