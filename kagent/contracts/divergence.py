"""阈值/规则偏差告解契约（对应 plan §7.9 / §13.8）。

:class:`DivergenceFlag` 记录"实际表现 vs 规则阈值"的偏差，
供后续阈值调整（需人工确认）参考。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class DivergenceFlag(BaseModel):
    """阈值/规则偏差标记。"""

    target: str = Field(..., description="目标：阈值名或规则 id，如 limit_up_threshold")
    # §7.10 新字段（plan）
    level: str = Field(default="", description="层级：sector / stock")
    type: str = Field(default="", description="背离类型，如 price_up_flow_out")
    evidence: str = Field(default="", description="观测证据叙述")
    note: str = Field(default="", max_length=300, description="备注")
    derived: bool = Field(default=False, description="是否派生标注")
    # 旧字段（兼容生产方迁移）
    observed: float | None = None
    configured: float | None = None
    gap_pct: float | None = None
    direction: str | None = None
    suggestion: str | None = Field(default=None, max_length=300)
    confirmed: bool = False  # 阈值变更需人工确认
    timestamp: datetime = Field(default_factory=datetime.now)
