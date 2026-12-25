import struct
from opentdx_protocol.parser.baseParser import BaseParser, register_parser


@register_parser(0x1215, 1)
class FileList(BaseParser):
    def __init__(self, filename: str, offset: int = 0):
        self.body = struct.pack('<I70s30x', offset, filename.encode('gbk'))

    def deserialize(self, data):
        offset, size, flag, hash = struct.unpack_from('<IIb32s', data)
        return {
            'offset': offset,
            'size': size,
            'flag': flag,
            'hash': hash.decode('ascii', errors='replace').rstrip('\x00'),
        }


@register_parser(0x1217, 1)
class FileDownload(BaseParser):
    def __init__(self, filename: str, index: int = 1, offset: int = 0, size: int = 30000):
        self.body = struct.pack('<III70s30x', index, offset, size, filename.encode('gbk'))

    def deserialize(self, data):
        if len(data) < 8:
            return None
        index, size = struct.unpack_from('<II', data, 0)
        # 必须返回 bytes：.dat 板块文件是二进制，GBK 解码/再编码会不可逆损坏
        # （0x80/0x81/0xFD 等会变成 0x3F）。
        return {
            'index': index,
            'size': size,
            'content': bytes(data[8:]),
        }
