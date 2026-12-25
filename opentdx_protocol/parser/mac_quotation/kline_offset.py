import struct
from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x124A, 1)
class KlineOffset(BaseParser):
    """MAC协议证券代码表查询（0x124A）

    注: 类名沿用历史命名"KlineOffset", 实测该协议与K线无关, 返回的是分页证券代码表。

    请求: struct.pack('<II5x', offset, count)
    实测服务器行为(2026-07 抓包):
      - (offset=0, count=128000): 返回代码表首页 500 条(深市: 395xxx 市场统计/399xxx 指数/个股)
      - offset > 0: 返回 1 字节 0x00(不支持翻页)
      - count 为其他值(2/600/65546 等): 返回 8 字节回显(count 大端序 + 0), 无记录

    响应: offset回显(I) + 记录数n(I) + n × 35字节记录
      记录: flag(B,=0) + code(6s) + name(16s, gbk) + abbr(9s, 拼音缩写) + decimal(B,=2)
            + u1(B, 观测: 395xxx=0, 指数/个股=1) + u2(B, 含义未知, 个股观测 0/1)
    """
    def __init__(self, offset: int = 0, count: int = 128000):
        self.body = struct.pack('<II5x', offset, count)

    def deserialize(self, data):
        # offset > 0 时服务器返回 1 字节 0x00
        if len(data) < 8:
            return None

        offset, count = struct.unpack_from('<II', data, 0)
        count = min(count, max(0, (len(data) - 8) // 35))  # 防服务器异常 count 越界
        results = []
        for i in range(count):
            flag, code, name, abbr, decimal, u1, u2 = struct.unpack_from('<B6s16s9sBBB', data, 8 + 35 * i)
            results.append({
                'code': code.decode('ascii', errors='replace'),
                'name': name.decode('gbk', errors='ignore').rstrip('\x00'),
                'abbr': abbr.decode('gbk', errors='ignore').rstrip('\x00'),
                'decimal': decimal,
                'flags': [flag, u1, u2],
            })
        return {
            'offset': offset,
            'count': count,
            'list': results,
        }
