"""opentdx_protocol —— 通达信 MAC 协议的纯协议层。

只做字节 ↔ 结构化记录的编解码：不持有连接、不做重试、不碰缓存/存储。
opentdx 客户端与 tdx_gateway 都依赖它；可以单独安装/单独移植。
"""
__version__ = "1.0.0"
