"""行情快照契约（DataAdapter 输出，对应 plan §7.2 / §13.1）。

DataAdapter 把 opentdx 原始响应归一化为 :class:`MarketSnapshot`，
供规则引擎 R_STRUCT / R_SECTOR / R_TIMING 判定使用。
"""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field

from kagent.contracts.provenance import Provenance


class KlinePoint(BaseModel):
    datetime: str
    open: float
    high: float
    low: float
    close: float
    vol: float
    amount: float
    turnover: float | None = None


class IntradayPoint(BaseModel):
    time: str
    price: float
    avg: float
    vol: float


class AuctionPoint(BaseModel):
    time: str
    price: float
    matched: float
    unmatched: float


class CapitalFlow(BaseModel):
    main_net: float | None = None
    super_large_net: float | None = None
    large_net: float | None = None
    medium_net: float | None = None
    small_net: float | None = None
    main_net_ratio: float | None = None


class BelongBoard(BaseModel):
    board_symbol: str
    board_name: str
    change_pct: float | None = None


class SectorMember(BaseModel):
    code: str
    name: str
    change_pct: float
    amount: float
    main_net: float | None = None
    is_limit_up: bool = False
    is_limit_down: bool = False


class MarketState(BaseModel):
    """运行时市场状态（RiskAgent 从上下文取参，plan §6.3 R3/R6/R7）。

    由 Orchestrator 从 ``state`` 组装（current_position / plan_scenario /
    market_trend），杜绝 fail-open（C7 / 审计 A-03/M-13）。
    """

    current_position: float = Field(0.0, ge=0.0, le=1.0, description="当前已用仓位")
    scenario: str = Field("inline", description="预案档 above / inline / below")
    trend: str = Field("normal", description="市场趋势 accelerate / normal / retreat")


class MarketSnapshot(BaseModel):
    """复盘时点的全市场快照（用于涨跌家数、大小盘差、炸板率等派生）。"""

    as_of: str = Field(..., description="快照时点 YYYY-MM-DD HH:MM:SS")
    limit_up: int = 0
    limit_down: int = 0
    fail_limit: int = 0
    limit_up_ratio: float = 0.0
    advance_decline: float = 0.0
    advance_count: int = 0
    decline_count: int = 0
    large_cap_change: float = 0.0
    small_cap_change: float = 0.0
    large_small_diff: float = 0.0
    top_sectors: list[SectorMember] = Field(default_factory=list)
    sector_inflow: dict[str, float] = Field(default_factory=dict)
    sector_stats: list[SectorStats] = Field(default_factory=list)   # A3：板块级统计
    limit_up_st: int = 0                                             # A3：ST 涨停数
    limit_up_ex_st: int = 0                                          # A3：非 ST 涨停数
    golden_sample: bool = False                                      # A3：测试 golden 标记
    # D11-04：全市场股票总数。给了它，规则引擎才能把「上涨 ≥3500 家」这类
    # 绝对家数阈值换算成**占比**——A 股从 4000 只扩到 5500 只时，同一个
    # 「上涨 3500 家」的含义完全不同。缺省 0 表示未知，引擎自动退回绝对家数。
    total_count: int = 0
    timestamp: datetime = Field(default_factory=datetime.now)

    @property
    def up_ratio(self) -> float:
        """上涨占比（分母 = 上涨 + 下跌，或 total_count 中较大者）。"""
        denom = max(self.advance_count + self.decline_count, self.total_count, 0)
        return round(self.advance_count / denom, 4) if denom else 0.0

    @property
    def limit_up_share(self) -> float:
        """涨停家数占全市场比例（无 total_count 时为 0）。"""
        return round(self.limit_up / self.total_count, 4) if self.total_count else 0.0


class LimitUpStock(BaseModel):
    """涨停池单只（plan §3.3 / §13.10 limit_up_pool 表）。

    ``boards`` 为连板高度（由历史推导）；``is_st`` 标记 ST（单独规则）。
    """

    code: str
    name: str
    date: str
    boards: int = 1
    is_st: bool = False
    amount: float = 0.0


class SectorStats(BaseModel):
    """板块级统计（plan A3 全 A 快照）：逐板块的涨停数 / 连板 / 领涨股。

    ``limit_up_count`` 不含 ST；``limit_up_st_count`` 单独统计 ST 涨停。
    ``leader_code`` 领涨（涨幅最大）、``vanguard_code`` 首板先锋、
    ``mid_cap_code`` 中盘代表（按成交额中位附近）。
    """

    board_symbol: str
    board_name: str
    member_count: int = 0
    limit_up_count: int = 0
    limit_up_st_count: int = 0
    max_boards: int = 0
    change_pct: float = 0.0
    inflow: float | None = None
    leader_code: str | None = None
    vanguard_code: str | None = None
    mid_cap_code: str | None = None
    provenance: Provenance | None = None


class SectorLimitStats(BaseModel):
    """板块涨停统计（plan §3.2 get_sector_limit_stats）。"""

    board_symbol: str
    board_name: str
    limit_up_count: int = 0
    member_count: int = 0
    leaders: list[str] = Field(default_factory=list)  # 连板≥2 的龙头代码


class FlowDivergence(BaseModel):
    """资金背离标注（plan §3.2 / §7.10）：只交叉验证，不触发交易。"""

    code: str
    name: str
    type: str  # price_up_flow_out / price_down_flow_in / neutral
    note: str = ""
    confirmed: bool = False  # 板块级需后续确认


class SizeBiasTimer(BaseModel):
    """大小盘背离计时（plan §3.2 get_size_bias_timer）。"""

    timestamp: str
    large_cap_change: float
    small_cap_change: float
    diff: float  # small - large
    minutes_consecutive: int = 0
    direction: str = "none"  # small_hot / large_hot / none


class SectorAnomaly(BaseModel):
    """板块异动计数（plan §3.2 get_sector_anomaly_count：≥3 同时异动）。

    ``window_min`` 为异动统计窗口（plan §6.2：5min 内 ≥3 只异动 → 结构维度）。
    """

    board_symbol: str
    board_name: str
    anomaly_count: int = 0
    codes: list[str] = Field(default_factory=list)
    window_min: float = Field(5.0, gt=0.0, description="异动统计窗口（分钟），默认 5")


class KeyLevels(BaseModel):
    """单标的关键位（plan §5.3 get_key_levels / §6.2 诱多诱空按标的检测）。

    ``breakout_ref`` 取 ``prev_high``（突破参考位）；``tests_count`` 供关键位
    第三次测试（O-29 / TTradingAgent 场景 3）。
    """

    code: str
    prev_high: float | None = None   # 昨高（突破参考位）
    open: float | None = None        # 今开
    intraday_ma: float | None = None  # 分时均线
    tests_count: int = 0             # 关键位已测试次数
    last_test_price: float | None = None


class YesterdayLimitPremium(BaseModel):
    """昨日涨停溢价（plan §3.2 get_yesterday_limit_premium）。"""

    date: str
    avg_premium: float = 0.0  # 今日相对昨日涨停价的平均涨跌幅 %
    count: int = 0
