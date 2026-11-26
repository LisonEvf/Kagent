"""行情快照契约（DataAdapter 输出，对应 plan §7.2 / §13.1）。

DataAdapter 把 opentdx 原始响应归一化为 :class:`MarketSnapshot`，
供规则引擎 R_STRUCT / R_SECTOR / R_TIMING 判定使用。
"""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field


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
    timestamp: datetime = Field(default_factory=datetime.now)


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
    """板块异动计数（plan §3.2 get_sector_anomaly_count：≥3 同时异动）。"""

    board_symbol: str
    board_name: str
    anomaly_count: int = 0
    codes: list[str] = Field(default_factory=list)


class YesterdayLimitPremium(BaseModel):
    """昨日涨停溢价（plan §3.2 get_yesterday_limit_premium）。"""

    date: str
    avg_premium: float = 0.0  # 今日相对昨日涨停价的平均涨跌幅 %
    count: int = 0
