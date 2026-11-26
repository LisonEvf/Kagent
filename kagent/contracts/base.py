"""共享契约基础类型（对应 plan §7.1 / §16.6）。

所有 Agent 输出都包裹在 :class:`UnifiedEnvelope` 中，强制携带
``input_refs`` / ``reasoning_chain`` / ``rules_hit`` 三要素，缺一 UI 不渲染徽章。

迁移说明（B3.1 加法式迁移）：
- ``input_refs`` 由 ``list[InputRecord]`` 放宽为 ``list[str | InputRecord]``
  （plan §7.1 为字符串数组，内部仍兼容 InputRecord）；
- ``RuleHit.result`` 放宽为 ``bool | str``（plan §7.1 为 "fail"/"pass"）；
- ``ReasoningChainStep`` 新增 ``input`` 字段（``input_field`` 保留以兼容生产方）；
- 新增 ``event_id / rule_version / inputs / llm_raw / conclusion /
  verification_of / badge_update / ui_links``，旧字段保留为可选。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional, TypeVar

from pydantic import BaseModel, Field, field_validator

# Agent 标识（白名单，防止自由文本）
AGENT_ID = Literal[
    "Orchestrator", "ReviewAgent", "PlanAgent", "PreMarketAgent",
    "AuctionAgent", "Open30Agent", "IntradaySentinel",
    "TTradingAgent", "RiskAgent", "JournalAgent",
]
# 结论状态徽章
STATUS_BADGE = Literal["pending", "confirmed", "falsified", "warning", "recompute"]
# 结构类型（plan §6.1）：trend_continuation=普涨 / grouping=抱团 /
# euphoria=情绪高潮 / reversal=撤退 / speculation=妖股炒作 / chaos=混沌 /
# range_bound=震荡 / weak=弱
STRUCTURE_TYPE = Literal[
    "trend_continuation", "grouping", "euphoria", "reversal",
    "speculation", "chaos", "range_bound", "weak",
]
# 验证裁决
VERDICT_TYPE = Literal["confirmed", "falsified", "pending"]


class InputRecord(BaseModel):
    """可溯源输入：一个被 Agent 引用过的原始数据单元。"""

    input_id: str = Field(..., description="如 kline_20261125_1500")
    kind: Literal["kline", "intraday", "auction", "flow", "sector_stats", "snapshot", "announcement", "signal", "verdict"]
    ref: str = Field(..., description="指向记忆层/快照的引用键")
    summary: str = Field(default="", max_length=500, description="摘要，供证据抽屉展示")


class InputItem(BaseModel):
    """单次输入明细：plan §7.1 ``inputs[]`` 的元素。"""

    field: str = Field(..., description="字段名，如 sector_limit_up")
    value: Any = Field(default=None, description="字段值")
    source: str = Field(default="", description="数据来源，如 opentdx")
    collected_at: str = Field(default="", description="采集时间 HH:MM:SS")
    quality: str = Field(default="", description="质量标记，如 ok")
    derived: bool = Field(default=False, description="是否派生字段")


class ReasoningChainStep(BaseModel):
    """推理链单步：每步必须引用具体输入（input / input_field）。"""

    step: int
    input: str = Field(default="", description="输入源，如 sector_limit_up=4（plan §7.1）")
    input_field: str = Field(default="", description="旧字段：输入白名单中的具体字段名（兼容生产方）")
    rule: str = Field(..., description="命中规则如 R_STRUCT_02")
    conclusion: str = Field(default="", max_length=300)


class RuleHit(BaseModel):
    """规则命中记录。"""

    rule_id: str = Field(..., description="如 R_STRUCT_02")
    result: bool | str = Field(..., description="判定：bool（内部）或 'fail'/'pass'（plan §7.1）")
    detail: str = Field(default="", max_length=300)
    evidence: list[str] = Field(default_factory=list, description="证据字段名列表")


class Conclusion(BaseModel):
    """结论（plan §7.1 ``conclusion``）：判定 + 置信度 + 备选结构。"""

    judgement: VERDICT_TYPE = Field(..., description="confirmed / falsified / pending")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    new_structure_hint: str = Field(default="", description="证伪后的备选结构（中文标签，如 撤退）")


class BadgeUpdate(BaseModel):
    """徽章回写（plan §7.1 ``badge_update``）。"""

    target: str = Field(..., description="被回写的假设卡/目标 id")
    from_: str = Field(alias="from", description="原徽章 emoji")
    to: str = Field(..., description="新徽章 emoji")


class ChartMark(BaseModel):
    """图表标记（plan §7.1 ``ui_links.chart_marks``）。

    C6：验证段（open30 等）的 chart_marks 携带 stage/result/event_id，
    供 E 阶段核验面板回溯裁决。
    """

    time: str = Field(..., description="时间 HH:MM")
    type: str = Field(..., description="标记类型，如 falsify / confirmed")
    stage: str | None = Field(default=None, description="验证阶段（auction/open30/intraday）")
    result: str | None = Field(default=None, description="裁决结果（confirmed/falsified/pending）")
    event_id: str = Field(default="", description="关联验证事件 id（供核验面板回溯）")


class UILinks(BaseModel):
    """UI 链接（plan §7.1 ``ui_links``）。"""

    chart_marks: list[ChartMark] = Field(default_factory=list)
    evidence_ref: str | None = None


T = TypeVar("T")


class UnifiedEnvelope(BaseModel):
    """包裹所有 Agent 输出的信封（plan §7.1）。

    子 Agent 不得修改 ``conclusion.judgement`` / ``conclusion.new_structure_hint``
    （由规则引擎写入），只能填充 ``parsed_output``。
    """

    agent_id: AGENT_ID
    event_id: str = Field(default="", description="唯一事件 id（EVT-YYYYMMDD-HHMMSS-NNN）")
    timestamp: datetime = Field(default_factory=datetime.now)
    rule_version: str = Field(default="v1.0", description="规则版本号")
    input_refs: list[str | InputRecord] = Field(
        default_factory=list,
        description="引用过的原始输入（plan §7.1 为字符串数组；内部仍可用 InputRecord）",
    )
    inputs: list[InputItem] = Field(default_factory=list, description="本次引用的原始输入明细")
    reasoning_chain: list[ReasoningChainStep] = Field(default_factory=list)
    llm_raw: dict[str, Any] = Field(default_factory=dict, description="LLM 原始输出（脱敏）")
    rules_hit: list[RuleHit] = Field(default_factory=list)
    conclusion: Conclusion | None = None
    verification_of: str = Field(default="", description="被验证的假设卡 id（H-YYYYMMDD）")
    badge_update: BadgeUpdate | None = None
    ui_links: UILinks | None = None
    # 旧字段（兼容生产方迁移；严格模式下由规则引擎回填 conclusion）
    verdict: Optional[VERDICT_TYPE] = None
    structure_type: Optional[STRUCTURE_TYPE] = None
    conflict: bool = Field(default=False, description="LLM 输出与规则引擎冲突时标 true")
    parsed_output: dict[str, Any] = Field(default_factory=dict)

    @field_validator("reasoning_chain")
    @classmethod
    def _steps_sequential(cls, v: list[ReasoningChainStep]) -> list[ReasoningChainStep]:
        for i, step in enumerate(v, start=1):
            if step.step != i:
                raise ValueError(f"reasoning_chain.step 必须从 1 连续递增，第 {i} 步为 {step.step}")
        return v

    def to_summary(self) -> dict[str, Any]:
        """供 UI 渲染结论卡的摘要（含徽章）。"""
        return {
            "agent_id": self.agent_id,
            "event_id": self.event_id,
            "verdict": self.verdict,
            "conclusion": self.conclusion.model_dump() if self.conclusion else None,
            "structure_type": self.structure_type,
            "conflict": self.conflict,
            "rules_hit_count": len(self.rules_hit),
            "reasoning_steps": len(self.reasoning_chain),
            "input_refs": [r.input_id if isinstance(r, InputRecord) else r for r in self.input_refs],
            "parsed_output": self.parsed_output,
            "timestamp": self.timestamp.isoformat(),
        }
