"""风控与交易意图契约（对应 plan §7.7 / §13.6）。

:class:`RiskVerdict` 由风控 Agent 生成，拥有**否决权**（硬边界：风控有否决权）。
:class:`TradeIntent` 是唯一输出，**不接券商下单 API**（硬边界 1）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RiskCheckResult(BaseModel):
    """单条风控规则判定。"""

    rule_id: str = Field(..., description="如 RISK_01 仓位上限 / RISK_02 标的状态")
    passed: bool
    detail: str = Field(..., max_length=200)


class RiskVerdict(BaseModel):
    """风控裁决：blocked 时 TradingAgent 不得生成 TradeIntent。"""

    passed: bool  # 否决权：False = 拦截
    blocks: list[RiskCheckResult] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=datetime.now)


class TradeIntent(BaseModel):
    """交易意图：唯一输出，不含任何下单执行。

    硬边界：本系统不接券商下单 API，只输出 TradeIntent 供人工确认后执行。
    """

    # §7.9 新字段（plan）
    event_id: str = Field(default="", description="关联事件 id，如 EVT-20261126-1420-001")
    type: str = Field(default="", description="意图类型，如 T_SELL / T_BUY")
    target: dict = Field(default_factory=dict, description="目标标的 {code, name}")
    size_ratio: float = Field(default=0.0, ge=0.0, le=1.0, description="本次调整仓位比例")
    must_close_today: bool = Field(default=False, description="是否当日必须了结")
    falsify: str = Field(default="", max_length=300, description="T 的证伪条件")
    reason: str = Field(default="", max_length=300)
    risk_precheck: str = Field(default="", description="风控预检结果，如 PASS")
    # 旧字段（兼容生产方迁移）
    code: str | None = None
    direction: str | None = Field(default=None, description="buy | sell")
    signal_ref: str | None = None
    risk_approved: bool = False
    timestamp: datetime = Field(default_factory=datetime.now)
