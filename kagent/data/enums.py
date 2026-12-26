"""Kagent 本地行情协议枚举（原 opentdx_protocol.const）。

运行时不再依赖 Python opentdx；这些枚举值来自 TDX 协议定义，C++ opentdxd 的
方法级 RPC 只接收它们的数值。
"""

# coding=utf-8
from enum import Enum


class MARKET(Enum):
    # 0 - 深圳， 1 - 上海
    SZ = 0
    SH = 1
    BJ = 2

    
#获取方式 tcpdump port 7709 or 7727 -X |grep 2c12 -C 10 |grep "000e"
#页面点击获取数据 [沪股通]
#0x0040:  f92a 0000 0000 0000 0000 0000 000e 0000
#因为是小端数据, 所以把前4个字节复制 [f92a]下来,然后翻转 [2af9] 
# TODO 类似 EX_CATEGORY 添加扩展属性
class CATEGORY(Enum):
    SH = 0      # 上证A
    SZ = 2      # 深证A
    A = 6       # A股
    B = 7       # B股
    KCB = 8     # 科创板
    BJ = 12     # 北证A
    CYB = 14    # 创业板

    BOARD_ALL = 10000           #全部板块 559个
    BOARD_HY = 10001            #127 通达信普通行业一级分类
    BOARD_HY2 = 10002           #344 通达信普通行业二级分类
    BOARD_GN = 10004            #269
    BOARD_FG = 10005            #158
    BOARD_DQ = 10006            #32
    BOARD_OTHER = 10007         #其他 397个
    
    BOARD_YJ_LEVEL1 = 10008     #研究板一级分类 30个
    BOARD_YJ_LEVEL2 = 10009     #研究板二级分类 127个
    BOARD_YJ_LEVEL3 = 10010     #研究板三级分类 344个

    
    HGT = 0x2af9    #沪股通
    SGT = 0x2b01    #深股通
    FXJS = 0x2aff   #风险警示
    ETF = 0x2afd   #ETF基金
    LOF = 0x2b04   #LOF基金
    
    ZS = 0x2b2c   #沪深系列指数
    
    @property
    def code(self):
        """返回真实的数字code,预留,避免结构变化"""
        return self.value


class EX_CATEGORY(Enum):
    HK =      (0x001f, "香港主板")
    HK_GEM =  (0x0030, "香港创业板")
    GGT =     (0x0047, "港股通")
    US =      (0x004a, "美股")
    # 完全兼容 EX_MARKET 的value
    HSI =     (0x2ee1, "恒指成分股")
    HSHC =    (0x2ee2, "恒生红筹")
    HSGQ =    (0x2ee4, "恒生国企")
    HSGZ =    (0x2ee7, "恒生国指")
    HSKJ =    (0x2eec, "恒生科技")
    USZGG =   (0x32c9, "美股中概股")
    USZM =    (0x32ca, "知名美股")
    
    def __init__(self, code: int, display_name: str):
        self._code = code
        self._display_name = display_name
    
    @property
    def code(self):
        """返回真实的数字code"""
        return self._code

    @property
    def display_name(self):
        """返回显示名称"""
        return self._display_name

    @classmethod
    def has_code(cls, code):
        """
        传入一个数字code，判断是否是枚举里的值
        :return: True / False
        """

        return int(code) in {item.code for item in cls}

    
class PERIOD(Enum):
    MIN_1   = 7     # 1 分钟K 线
    MIN_5   = 0     # 5 分钟K 线
    MIN_15  = 1     # 15分钟K 线
    MIN_30  = 2     # 30分钟K 线
    MIN_60  = 3     # 60分钟K 线
    DAILY   = 4     # 日K 线
    WEEKLY  = 5     # 周K 线
    MONTHLY = 6     # 月K 线
    MINS    = 8     # 多分钟K 线 e.g. 10分钟
    DAYS    = 9     # 多日K 线 e.g. 45日
    QUARTERLY = 10  # 季K 线
    YEARLY  = 11    # 年K 线
    SECONDS = 13    # 多秒K 线 e.g. 5秒 15秒

class ADJUST(Enum):
    NONE = 0        #不复权
    QFQ = 1         #前复权
    HFQ = 2         #后复权


class FILTER_TYPE(Enum):
    """行情列表/板块成员过滤类型 — 位图值, 可组合

    用于旧协议 QuotesList 的 filter 和 MAC 协议 BoardMembersQuotes 的 exclude_flags。
    旧协议仅 HK_CONNECT 无效, 其余7位均可用; MAC协议全8位可用。
    """
    NEW         = 1     # 排除N新股 (bit0)
    KC          = 2     # 排除科创板 (bit1)
    ST          = 4     # 排除ST股票 (bit2)
    CY          = 8     # 排除创业板 (bit3)
    HK_CONNECT  = 16    # 排除互联互通标的(仅核准制, 注册制互联互通不受此位影响) (bit4)
    BJ          = 32    # 排除北交所 (bit5)
    APPROVAL    = 64    # 排除核准制股票 (bit6)
    REGISTRATION = 128  # 排除注册制股票 (bit7)

class SORT_TYPE(Enum):
    CODE = 0
    NAME = 0x1
    PRE_CLOSE = 0x2 # 昨收
    OPEN = 0x3 # 今开
    HIGH = 0x4 # 最高
    LOW = 0x5 # 最低
    PRICE = 0x6 # 现价
    BID = 0x7 # 买价
    ASK = 0x8 # 卖价
    VOLUME = 0x9 # 总量
    TOTAL_AMOUNT = 0xa # 总金额
    LAST_VOLUME = 0xb # 现量
    CHANGE = 0xc # 涨跌
    INDUSTRY = 0xd # 行业分类

    CHANGE_PCT = 0xe # 涨幅%
    AMPLITUDE_PCT = 0xf # 振幅%
    AVG = 0x10 # 均价
    PE_DYNAMIC = 0x11 # 市盈(动)
    ENTRUST_RATIO = 0x12 # 委比%
    INSIDE_VOLUME = 0x13 # 内盘
    OUTSIDE_VOLUME = 0x14 # 外盘
    IN_OUT_RATIO = 0x15 # 内外比

    BID_VOLUME = 0x17 # 买量
    ASK_VOLUME = 0x18 # 卖量

    LOCKED_RATIO = 0x1b # 封成比
    LOCKED_AMOUNT = 0x1c # 封单额
    OPEN_AMOUNT = 0x1d # 开盘金额
    OPEN_TURNOVER_PCT = 0x1e # 开盘换手%

    VOL_RATIO = 0x23 # 量比
    TURNOVER_RATE = 0x24 # 换手%
    FLOAT_SHARES = 0x25 # 流通股(亿)
    FLOAT_MARKET_CAP = 0x26 # 流通市值
    TOTAL_MARKET_CAP_AB = 0x27 # AB股总市值

    UNMATCHED_VOLUME = 0x2a # 未匹配量
    STRENGTH_PCT = 0x2d # 强弱度%
    SPEED_PCT = 0x2e # 涨速%
    ACTIVITY = 0x2f # 活跃度

    SHORT_TURNOVER_PCT = 0xcc # 短换手%
    VOL_SPEED_PCT = 0xd0 # 量涨速%
    CHANGE_5D_PCT = 0xd1 # 5日涨幅%
    CHANGE_10D_PCT = 0xd2 # 10日涨幅%
    MAIN_NET_AMOUNT = 0xd4 # 主力净额
    MAIN_NET_RATIO = 0xd7 # 主力净比%
    AUCTION_LIMIT_BUY = 0x102 # 竞价涨停买
    AMOUNT_2M = 0x10c # 2分钟金额
    OPEN_SNATCH_PCT = 0x10a # 开盘抢筹%
    OPEN_PCT = 0x119 # 开盘%
    HIGH_PCT = 0x11a # 最高%
    LOW_PCT = 0x11b # 最低%
    AVG_CHANGE_PCT = 0x11c # 均涨幅%
    DRAWDOWN_PCT = 0x11e # 回撤%
    ATTACK_PCT = 0x11f # 攻击%

    YTD_PCT = 0x121 # 年初至今%
    CONSECUTIVE_UP_DAYS = 0x138 # 连涨天
    CHANGE_3D_PCT = 0x139 # 3日涨幅%
    DIVIDEND_YIELD_RATE = 0x13a # 股息率%

    CHANGE_20D_PCT = 0x172 # 20日涨幅%
    CHANGE_60D_PCT = 0x173 # 60日涨幅%

    PREV_CHANGE_PCT = 0x17e # 昨涨幅%

    MTD_PCT = 0x19c # 月初至今%
    CHANGE_1Y_PCT = 0x19d # 一年涨幅%

    PE_TTM = 0x3ee # 市盈(TTM)
    PE_STATIC = 0x3ef # 市盈率(静)

    # --- 以下为占位注释(待探测), 值=0x0 表示未知 ---
    # REGION = 0x0 # 地区
    # PREMIUM_PCT = 0x0 # 溢价%
    # PREV_TURNOVER = 0x0 # 昨成交额
    # OPEN_RATIO = 0x0 # 开盘比%
    # OPEN_TIME_RATIO = 0x0 # 开盘时比%
    # OPEN_VOL_RATIO = 0x0 # 开盘量比

    # AUCTION_RATIO = 0x0 # 竞价比
    # LOCKED_ORDERS = 0x0 # 封单数

    # CHANGE_30D_PCT = 0x0 # 30日涨幅%
    # YEAR_CHANGE_PCT = 0x0 # 年涨幅%
    # YEAR_CHANGE_DAYS = 0x0 # 年涨幅天数
    # TURNOVER_Z = 0x0 # 换手Z
    # FLOAT_MCAP_Z = 0x0 # 流通市值Z
    # MCAP_CHANGE = 0x0 # 市值增减
    # BETA = 0x0 # 贝塔系数
    # DIST_MA5_PCT = 0x0 # 距5日线%
    # RECENT_INDICATOR = 0x0 # 近日指标提示
    # SHORT_TERM_PATTERN = 0x0 # 短期形态
    # MEDIUM_TERM_PATTERN = 0x0 # 中期形态
    # LONG_TERM_PATTERN = 0x0 # 长期形态

    # FINANCIAL_UPDATE = 0x0 # 财务更新
    # LISTING_DATE = 0x0 # 上市日期
    # TOTAL_SHARES = 0x0 # 总股本(亿)
    # BA_SHARES = 0x0 # B/A股(亿)
    # H_SHARES = 0x0 # H股(亿)
    # REPORT_PERIOD = 0x0 # 报告期
    # TOTAL_ASSETS = 0x0 # 总资产(亿)
    # NET_ASSETS = 0x0 # 净资产(亿)
    # MINORITY_INTEREST = 0x0 # 少数股权(亿)
    # DEBT_TO_ASSETS_RATIO = 0x0 # 资产负债率%
    # CURRENT_ASSETS = 0x0 # 流动资产(亿)
    # FIXED_ASSETS = 0x0 # 固定资产(亿)
    # INTANGIBLE_ASSETS = 0x0 # 无形资产(亿)
    # CURRENT_LIABILITIES = 0x0 # 流动负债(亿)
    # CASH = 0x0 # 货币资金(亿)
    # INVENTORY = 0x0 # 存货(亿)
    # ACCOUNTS_RECEIVABLE = 0x0 # 应收账款(亿)
    # CONTRACT_LIABILITIES = 0x0 # 合同负债(亿)
    # CAPITAL_RESERVE = 0x0 # 资本公积金(亿)
    # OPERATING_REVENUE = 0x0 # 营业收入(亿)
    # OPERATING_COST = 0x0 # 营业成本(亿)
    # OPERATING_PROFIT = 0x0 # 营业利润(亿)
    # INVESTMENT_INCOME = 0x0 # 投资收益(亿)
    # TOTAL_PROFIT = 0x0 # 利润总额(亿)
    # AFTER_TAX_PROFIT = 0x0 # 税后利润(亿)
    # NET_PROFIT = 0x0 # 净利润(亿)
    # CORE_NET_PROFIT = 0x0 # 扣非净利润(亿)
    # RETAINED_EARNINGS = 0x0 # 未分配利润(亿)
    # OPERATING_CASH_FLOW = 0x0 # 经营现金流(亿)
    # TOTAL_CASH_INFLOW = 0x0 # 总现金流入(亿)
    # SHAREHOLDER_COUNT = 0x0 # 股东人数
    # AVG_SHARES_PER_HOLDER = 0x0 # 人均持股
    # AVG_MCAP_PER_HOLDER = 0x0 # 人均市值
    # PROFIT_YOY_PCT = 0x0 # 利润同比%
    # REVENUE_YOY_PCT = 0x0 # 收入同比%
    # PB = 0x0 # 市净率
    # PE_RATIO = 0x0 # 市盈率
    # PS = 0x0 # 市销率
    # DIVIDEND_YIELD = 0x0 # 股息率%
    # EPS = 0x0 # 每股收益
    # BPS = 0x0 # 每股净资产
    # CAPITAL_RESERVE_PS = 0x0 # 每股公积
    # RETAINED_EARNINGS_PS = 0x0 # 每股未分配
    # CASH_FLOW_PS = 0x0 # 每股现金流
    # EQUITY_RATIO = 0x0 # 权益比%
    # NET_MARGIN = 0x0 # 净利率%
    # GROSS_MARGIN = 0x0 # 毛利率%
    # OPERATING_MARGIN = 0x0 # 营业利润率%
    # NET_PROFIT_MARGIN = 0x0 # 净利润率%
    # R_D_EXPENSE = 0x0 # 研发费用(亿)
    # EMPLOYEE_COUNT = 0x0 # 员工人数
    # ISSUE_TYPE = 0x0 # 发行类型
    # TICKER = 0x0 # 交易代码
    # WATCHLIST_DATE = 0x0 # 自选日
    # WATCHLIST_PRICE = 0x0 # 自选价
    # WATCHLIST_RETURN_PCT = 0x0 # 自选收益率%

    # --- 探测发现的可能别名(与PRICE(0x06)排序相同) ---
    # ALIAS_PRICE_1 = 0x19
    # ALIAS_PRICE_2 = 0x1a

    # --- 探测发现产生了非CODE排序但未匹配已知字段(可能使用非FieldBit字段) ---
    # UNKNOWN_1 = 0x28
    # UNKNOWN_2 = 0x6e
    # UNKNOWN_3 = 0x189
    # UNKNOWN_4 = 0x331


class SORT_ORDER(Enum):
    ASC = 2             # 升序
    DESC = 1            # 降序
    NONE = 0            # 不排序

class BOARD_TYPE(Enum):
    HY = 0              #127 通达信普通行业一级分类
    HY2 = 1             #344 通达信普通行业二级分类
    GN = 3              #269
    FG = 4              #158
    DQ = 5              #32
    OTHER = 6           #其他 397个
    
    YJ_LEVEL1 = 7     #研究板一级分类 30个
    YJ_LEVEL2 = 8     #研究板二级分类 127个
    YJ_LEVEL3 = 9     #研究板三级分类 344个
    ALL = 255       #全部板块 559个

class EX_BOARD_TYPE(Enum):
    HK_ALL = 0  # 港股板块
    HK_GN = 1  # 港股概念板块
    HK_HY = 2  # 港股行业板块
    US_ALL = 3  # 美股板块
    US_GN = 4  # 美股概念板块
    US_HY = 5  # 美股行业板块

class EX_MARKET(Enum):
    TEMP_STOCK = 1                  # 临时股
    ZZ_FUTURES_OPTION = 4           # 郑州商品期权
    DL_FUTURES_OPTION = 5           # 大连商品期权
    SH_FUTURES_OPTION = 6           # 上海商品期权
    CFFEX_OPTION = 7                # 中金所期权
    SH_STOCK_OPTION = 8             # 上海股票期权
    SZ_STOCK_OPTION = 9             # 深圳股票期权
    BASIC_FX = 10                   # 基本汇率
    CROSS_FX = 11                   # 交叉汇率
    INTL_INDEX = 12                 # 国际指数
    COMEX_FUTURES = 16              # 纽约COMEX
    NYMEX_FUTURES = 17              # 纽约NYMEX
    CBOT_FUTURES = 18               # 芝加哥CBOT
    HK_FINANCIAL_FUTURES = 23       # 香港金融期货
    HK_FINANCIAL_OPTIONS = 24       # 香港金融期权
    HK_STOCK_FUTURES = 25           # 香港股票期货
    HK_STOCK_OPTIONS = 26           # 香港股票期权
    HK_INDEX = 27                   # 香港指数
    ZZ_FUTURES = 28                 # 郑州商品
    DL_FUTURES = 29                 # 大连商品
    SH_FUTURES = 30                 # 上海期货
    HK_MAIN_BOARD = 31              # 香港主板
    OPEN_END_FUND = 33              # 开放式基金
    MONETARY_FUND = 34              # 货币型基金
    MACRO_INDICATOR = 38            # 宏观指标
    FUTURES_INDEX = 42              # 商品指数
    B_TO_H = 43                     # B股转H股
    NEEQ = 44                       # 股转系统
    SH_GOLD = 46                    # 上海黄金
    CFFEX_FUTURES = 47              # 中金所期货
    HK_GEM = 48                     # 香港创业板
    HK_FUND = 49                    # 香港基金
    TREASURY_VALUATION = 54         # 国债预发行
    SUNSHINE_PRIVATE_FUND = 56      # 阳光私募基金
    BROKER_COLLECTIVE_FINANCE = 57  # 券商集合理财
    BROKER_MONETARY_FINANCE = 58    # 券商货币理财
    MAIN_FUTURES_CONTRACT = 60      # 主力期货合约
    CSI_INDEX = 62                  # 中证指数
    GZ_ARBITRAGE_FUTURES = 65       # 广州套利期货
    GZ_FUTURES = 66                 # 广州期货
    GZ_OPTIONS = 67                 # 广州期权
    RISK_CONTROL_INDEX = 68         # 风控指数
    HUAZHENG_INDEX = 69             # 华证指数
    EXTENDED_SECTOR_INDEX = 70      # 扩展板块指数
    HK_STOCK_GGT = 71               # 港股-港股通
    GE_STOCK = 73                   # 德国股票
    US_STOCK = 74                   # 美国股票
    SG_STOCK = 78                   # 新加坡股票
    MONEY_MARKET = 91               # 资金市场
    FUND_VALUATION = 93             # 基金估值
    HK_DARK_POOL = 98               # 港股暗盘
    CODE_MIRROR = 100               # 代码镜像
    SZSE_INDEX = 102                # 国证指数
__all__ = [
    "ADJUST", "BOARD_TYPE", "CATEGORY", "EX_BOARD_TYPE", "EX_CATEGORY", "EX_MARKET",
    "FILTER_TYPE", "MARKET", "PERIOD", "SORT_ORDER", "SORT_TYPE",
]

# 供 DataAdapter 使用的默认 K 线参数
DEFAULT_KLINE_COUNT = 60
KLINE_ADJUST = ADJUST.QFQ

# 板块默认：按成交额降序
BOARD_SORT_TYPE = SORT_TYPE.TOTAL_AMOUNT
BOARD_SORT_ORDER = SORT_ORDER.DESC
BOARD_COUNT = 80
