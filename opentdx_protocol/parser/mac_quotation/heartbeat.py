from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x1200, 1)
class HeartBeat(BaseParser):
    """MAC 协议心跳检测（0x1200）"""

    def __init__(self):
        self.body = bytearray(b'\x00' * 10)

    def deserialize(self, data):
        if len(data) < 2:
            return None
        return {'heartbeat': data[:2].hex()}
