"""做 T 契约（对应 plan §7.12 / §13.10）。

:class:`TTradeSuggestion` 是 TTradingAgent 的做 T 建议（仅持仓股）；
:class:`TTradeRecord` 是「做 T 建议 → 风控裁决」的落地记录（只追加）。

铁律（plan §5.2 TTradingAgent）：仓位≤1/3；当日了结；必设证伪；
加速行情不做反 T；退潮行情不做正 T；非持仓股不做 T。做 T 100% 经风控（R4）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TTradeSuggestion(BaseModel):
    """做 T 建议：仅持仓股。

    ``direction`` 为第一步动作：``buy``=正 T（低买高卖）、``sell``=反 T（高卖低买）。
    ``position`` 必须 ≤1/3；``settled_today`` 必须为 True（当日了结）。
    """

    code: str
    name: str
    direction: str = Field(..., description="buy(正T) | sell(反T)")
    t_type: str = Field(..., description="positive | reverse")
    reason: str = Field(..., max_length=300)
    falsify: str = Field(..., max_length=200, description="必设证伪条件")
    position: float = Field(..., description="做 T 仓位占比 ≤1/3")
    settled_today: bool = True  # 当日了结
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="建议置信度：偏离中值接近度 × 量能衰减度（plan §5.2，N-12）")
    timestamp: datetime = Field(default_factory=datetime.now)


class TTradeRecord(BaseModel):
    """做 T 落地记录：建议 → 风控裁决（只追加）。"""

    suggestion: TTradeSuggestion
    risk_passed: bool  # 是否经风控通过（R4）
    risk_blocks: list[str] = Field(default_factory=list, description="拦截的 rule_id")
    approved_by: str | None = None  # 人工确认号
    timestamp: datetime = Field(default_factory=datetime.now)
