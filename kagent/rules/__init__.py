"""规则引擎（plan §6）。

R_STRUCT 结构类型判定：复盘时点由规则引擎（非 LLM）判定结构类型，
LLM 只生成 ``guess`` / ``reasoning_chain`` 摘要，结构类型由引擎传入。

硬边界（plan §0 协议 2）：规则引擎判定结构/风控，LLM 不得越界判定。
"""

from __future__ import annotations

from kagent.rules.engine import RuleEngine, RuleResult
from kagent.rules.quality_gate import (
    QualityLevel,
    QualityVerdict,
    force_pending_on_degraded,
    guard,
)
from kagent.rules.thresholds import threshold_config

__all__ = [
    "RuleEngine",
    "RuleResult",
    "QualityLevel",
    "QualityVerdict",
    "guard",
    "force_pending_on_degraded",
    "threshold_config",
]
