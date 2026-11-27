"""复盘与偏差契约（对应 plan §7.8 / §13.7）。

:class:`JournalEntry` 是 JournalAgent 的复盘摘要；
:class:`DeviationRecord` 是"计划 vs 实际"偏差记录，情景记忆只追加。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class JournalEntry(BaseModel):
    """复盘讨论流摘要。"""

    session_id: str
    summary: str = Field(..., max_length=800)
    deviation_narrative: str = Field(..., max_length=500)
    cited_event_ids: list[str] = Field(default_factory=list, description="引用 event_id")
    verify_hit_rate: float | None = None
    timestamp: datetime = Field(default_factory=datetime.now)


class DeviationRecord(BaseModel):
    """计划 vs 实际执行偏差（人工确认后写入，只追加）。"""

    # §7.11 新字段（plan）
    date: str = Field(default="", description="复盘日期 YYYY-MM-DD")
    expected_scenario: str = Field(default="", description="预案档：above | inline | below")
    plan_vs_execution: str = Field(default="", max_length=500, description="计划 vs 实际执行对比")
    hypothesis_accuracy: dict = Field(default_factory=dict, description="结构/证伪命中评估")
    threshold_suggestion: str = Field(default="", max_length=300, description="阈值调整建议（待人工确认）")
    # 旧字段（兼容生产方迁移）
    plan_scenario: str | None = None
    actual_scenario: str | None = None
    deviation: str = Field(default="", max_length=500, description="偏差叙述")
    cause: str | None = None
    expected_verify: str | None = None
    actual_verify: str | None = None
    approved_by: str | None = Field(default=None, description="确认人工号")
    degraded: bool = Field(default=False, description="数据缺失/降级（N-16：实际档未知时标 True）")
    timestamp: datetime = Field(default_factory=datetime.now)


class ThresholdProposal(BaseModel):
    """阈值调整提案（O-06：由规则统计生成，LLM 只写 reason；人工采纳前不生效）。

    ``direction``：``raise``=提高阈值 / ``lower``=降低阈值。``approved_by=None`` 表示
    仅待确认（进 pending 表），未采纳前不写入语义记忆、不改变生效阈值。
    """

    date: str = Field(..., description="复盘日期 YYYY-MM-DD")
    metric: str = Field(..., description="阈值指标，如 fail_rate")
    current_value: float = Field(..., description="当前统计值")
    threshold: float = Field(..., description="当前生效阈值")
    direction: str = Field(..., description="raise | lower")
    reason: str = Field(..., max_length=300, description="规则统计生成的原因")
    approved_by: str | None = Field(default=None, description="采纳人工号（None=待确认）")
    timestamp: datetime = Field(default_factory=datetime.now)
