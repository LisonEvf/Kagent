# coding=utf-8

from datetime import date, datetime, timedelta
import struct

from opentdx_protocol.const import EX_MARKET, MARKET
from opentdx_protocol.enums import IndustryCode
from opentdx_protocol.log import log

def combine_to_datetime(ymd, date_num, format_tdx_time=False):
    """把 TDX 的 YYYYMMDD + 当日秒数组合成 datetime。

    注意必须保留秒：PERIOD.SECONDS（10 秒线）的 date_num 不是整分钟，
    只取时/分会让同一分钟内的多根 K 线时间戳重复。
    """
    date_str = str(ymd)
    year, month, day = int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])
    hours = date_num // 3600
    minutes = (date_num % 3600) // 60
    seconds = date_num % 60
    dt = datetime(year, month, day, hours, minutes, seconds)
    if format_tdx_time and 0 <= dt.hour <= 5:
        dt += timedelta(days=1)
    return dt

def query_market(code) -> MARKET | None:
    """
    0 - 深圳， 1 - 上海
    """
    if code.startswith(("50", "51", "60", "68", "90", "110", "113", "132", "204")):
        return MARKET.SH
    elif code.startswith(("00", "12", "13", "15", "16", "18", "20", "30", "39", "115", "1318")):
        return MARKET.SZ
    elif code.startswith(("5", "6", "7", "9")):
        return MARKET.SH
    elif code.startswith(("4", "8")):
        return MARKET.BJ
    log.error("unknown market code: %s", code)
    return None


# 根据可视化的板块id获取到系统需要的真实板块code
def exchange_board_code(board_symbol):
    from opentdx_protocol.const import CATEGORY

    # 允许直接传 CATEGORY 名称（"A" / "SZ" / "SH" / "BJ" / "ETF" ...），
    # 避免 "A" 走到 int() 抛 ValueError 后被上层吞成 None。
    if isinstance(board_symbol, str) and board_symbol.upper() in CATEGORY.__members__:
        return CATEGORY[board_symbol.upper()].code

    if board_symbol.startswith("US"):
        # US0401 => 30401
        board_code = 30000 + int(board_symbol.replace("US", ""))
    elif board_symbol.startswith("HK"):
        # HK0283 => 20283
        board_code = 20000 + int(board_symbol.replace("HK", ""))
    elif board_symbol.startswith("000"):
        # 000686 => 31686
        board_code = 31000 + int(board_symbol)
    elif board_symbol.startswith("399") and len(board_symbol) == 6:
        # 399372 => 30399
        board_code = int(board_symbol) - 399000 + 30000
    elif board_symbol.startswith("899") and len(board_symbol) == 6:
        # 899050 => 32050
        board_code = int(board_symbol) - 899000 + 32000
    elif board_symbol.startswith("88") and len(board_symbol) == 6:
        # 880686 => 20686
        board_code = int(board_symbol) - 880000 + 20000
    else:
        # 由于数字过大,可能查询到其他的板块
        board_code = int(board_symbol)

    return board_code

def industry_to_board_symbol(industry_value) -> str:
    """将 industry 原始值转换为板块代码，兼容已转换的板块代码直接透传"""
    industry_str = str(industry_value).strip()
    if not industry_str:
        return ""

    # 已经是板块代码（88xxxx），直接返回
    if industry_str.startswith("88") and len(industry_str) == 6:
        return industry_str

    # 从原始值（如 83005）提取后4位，拼接为 X3005 查找
    suffix = industry_str[-4:]
    key = f"X{suffix}"
    try:
        return str(IndustryCode[key].value)
    except KeyError:
        return ""
    
def ah_code_to_symbol(ah_code:str, market:str) -> str:
    """
        将ah_code转换为symbol, 补齐0
                        
        Example:
            >>> rs = client.get_board_members_quotes(board_symbol="881394",count=100, fields=PresetField.AH_CODE)
                df = pd.DataFrame(rs)
                df['ah_symbol'] = df.apply(lambda row: ah_code_to_symbol(row['ah_code'], row['market']), axis=1)
    """
    
    # ah_code 可能是 0 / "0" / ""（FieldBit 后处理会把 0 变成空串）
    try:
        if not ah_code or int(ah_code) == 0:
            return ""
    except (TypeError, ValueError):
        return ""
    
    if market in [MARKET.SZ, MARKET.SH, MARKET.BJ]:
        # 国内市场（A股）：ah_code 对应的是港股，需要格式化为5位，不足前面补0
        ah_symbol = str(ah_code).zfill(5)
    else:
        # 港股市场：ah_code 对应的是A股，需要格式化为6位，不足前面补0
        ah_symbol = str(ah_code).zfill(6)
    
    return ah_symbol
    
def lot_size_to_symbol(lotsize:str) -> str:
    """
        将lotsize转换为symbol, 补齐前缀
                        
    """
    if lotsize == 0:
        return ""
    
    dq_symbol = 880200 + int(lotsize)
    
    return str(dq_symbol)


def unpack_by_type(unusual_type: int, data: bytearray) -> tuple[str, str, int, float, float, float]:
    v1, v2, v3, v4 = struct.unpack('<B2fI', data)
    desc = ""
    val = ""
    if unusual_type == 0x03:
        desc = f"主力{'买入' if v1 == 0x00 else '卖出'}"
        val = f"{v2:.2f}/{v3:.2f}"
    elif unusual_type == 0x04:
        desc = "加速拉升"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x05:
        desc = "加速下跌"
    elif unusual_type == 0x06:
        desc = "低位反弹"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x07:
        desc = "高位回落"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x08:
        desc = "撑杆跳高"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x09:
        desc = "平台跳水"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x0a:
        desc = f"单笔冲{'跌' if v2 < 0 else '涨'}"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x0b:
        desc = f"区间放量{'平' if v3 == 0 else '跌' if v3 < 0 else '涨'}"
        val = f"{v2:.1f}倍{'' if v3 == 0 else f'{v3*100:.2f}%'}"
    elif unusual_type == 0x0c:
        desc = "区间缩量"
    elif unusual_type == 0x10:
        desc = "大单托盘"
        val = f"{v4:.2f}/{v3:.2f}"
    elif unusual_type == 0x11:
        desc = "大单压盘"
        val = f"{v2:.2f}/{v3:.2f}"
    elif unusual_type == 0x12:
        desc = "大单锁盘"
    elif unusual_type == 0x13:
        desc = "竞价试买"
        val = f"{v2:.2f}/{v3:.2f}"
    elif unusual_type == 0x14:
        sub_type, v2, v3 = struct.unpack('<Bff', data[1:10])
        direction = "涨" if v1 == 0x00 else "跌"
        if sub_type == 0x01:
            desc = f"逼近{direction}停"
        elif sub_type == 0x02:
            desc = f"封{direction}停板"
        elif sub_type == 0x04:
            desc = f"封{direction}大减"
        elif sub_type == 0x05:
            desc = f"打开{direction}停"
        val = f"{v2:.2f}/{v3:.2f}"
    elif unusual_type == 0x15:
        if v1 == 0x00:
            desc = "尾盘??"
        elif v1 == 0x01:
            desc = "尾盘对倒"
        elif v1 == 0x02:
            desc = "尾盘拉升"
        else:
            desc = "尾盘打压"
        val = f"{v2*100:.2f}%/{v3:.2f}"
    elif unusual_type == 0x16:
        desc = f"盘中{'弱' if v2 < 0x00 else '强'}势"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x1d:
        desc = "急速拉升"
        val = f"{v2*100:.2f}%"
    elif unusual_type == 0x1e:
        desc = "急速下跌"
        val = f"{v2*100:.2f}%"
    return desc, val, v1, v2, v3, v4


STOCK_TAG_FLAGS_LABELS: dict[int, str] = {
    1 << 0:  '沪深港通大盘',
    1 << 1:  '融资融券',
    1 << 2:  '沪港通',
    1 << 3:  '深港通',
    1 << 14: '含GDR',
    1 << 15: '沪深港通小盘',
    1 << 17: '沪深港通中盘',
    1 << 20: 'ST/*ST',
}


def decode_stock_tag_flags(flags: int) -> list[str]:
    """将 STOCK_TAG_FLAGS 位图解码为可读标签列表"""
    return [label for bit, label in STOCK_TAG_FLAGS_LABELS.items() if flags & bit]



