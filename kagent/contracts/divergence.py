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
    observed: float = Field(..., description="实际观测值")
    configured: float = Field(..., description="当前配置值")
    gap_pct: float = Field(..., description="偏差百分比")
    direction: str = Field(..., description="higher | lower")
    suggestion: str = Field(..., max_length=300, description="建议，不含具体数字建议，仅描述趋势")
    confirmed: bool = False  # 阈值变更需人工确认
    timestamp: datetime = Field(default_factory=datetime.now)
