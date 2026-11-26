"""图表与证伪标记契约（对应 plan §7.5 / §13.10）。

:class:`ChartData` 是 IntradaySentinel / adapter 输出的单只标的盘中图数据：
K 线 bars + 关键价位 key_levels + 三段验证标记 verification_marks，
供证据抽屉“图表”TAB 展示证伪点与链接。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ChartTarget(BaseModel):
    """图表目标标的。"""

    code: str = Field(..., description="股票代码")
    name: str = Field(default="", description="股票名称")


class Candlestick(BaseModel):
    """单根 K 线（plan §7.5 bars[]）。"""

    t: str = Field(..., description="时间 HH:MM（或 YYYY-MM-DD HH:MM）")
    o: float = Field(..., ge=0.0, description="开盘价")
    h: float = Field(..., ge=0.0, description="最高价")
    l: float = Field(..., ge=0.0, description="最低价")
    c: float = Field(..., ge=0.0, description="收盘价")
    v: int = Field(default=0, ge=0, description="成交量")
    amt: float = Field(default=0.0, ge=0.0, description="成交额")


class KeyLevel(BaseModel):
    """关键价位（plan §7.5 key_levels[]）。"""

    type: str = Field(..., description="prev_high / open / prev_low / vwap 等")
    value: float = Field(..., ge=0.0, description="价位")
    source: str = Field(default="", description="来源，如 ReviewCard / 今日开盘")


class VerificationMark(BaseModel):
    """三段验证标记（plan §7.5 verification_marks[]）。"""

    time: str = Field(..., description="时间 HH:MM")
    stage: str = Field(..., description="auction | open30 | intraday")
    result: str = Field(..., description="pending | confirmed | falsified")
    event_id: str = Field(default="", description="关联 SignalEvent.event_id")
    evidence: str = Field(default="", max_length=300, description="证伪证据，如 板块涨停9→4")
    link: str = Field(default="", description="关联假设卡，如 H-01")


class SectorRole(BaseModel):
    """标的在板块中的角色（plan §7.5 sector_role）。"""

    sector: str = Field(..., description="所属板块，如 机器人")
    role: str = Field(..., description="龙头 / 先锋 / 中军 / 跟风")
    boards: int = Field(default=0, ge=0, description="连板高度")


class ChartData(BaseModel):
    """单只标的盘中图数据（plan §7.5）。"""

    target: ChartTarget = Field(..., description="图表目标标的")
    period: str = Field(..., description="周期，如 intraday / daily / weekly")
    bars: list[Candlestick] = Field(default_factory=list, description="K 线序列（升序）")
    key_levels: list[KeyLevel] = Field(default_factory=list, description="关键价位")
    verification_marks: list[VerificationMark] = Field(default_factory=list,
        description="三段验证标记（含证伪点）")
    sector_role: SectorRole = Field(..., description="标的在板块中的角色")
    related_conclusions: list[str] = Field(default_factory=list,
        description="关联的假设卡 id（H-YYYYMMDD）")
