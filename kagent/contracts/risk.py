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

    code: str
    direction: str = Field(..., description="buy | sell")
    reason: str = Field(..., max_length=300)
    signal_ref: str = Field(..., description="关联的 SignalEvent.event_id")
    risk_approved: bool = Field(..., description="必须 risk.passed=True 才能为 True")
    timestamp: datetime = Field(default_factory=datetime.now)
