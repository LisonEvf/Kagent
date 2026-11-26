"""共享契约基础类型（对应 plan §7.1 / §16.6）。

所有 Agent 输出都包裹在 :class:`UnifiedEnvelope` 中，强制携带
``input_refs`` / ``reasoning_chain`` / ``rules_hit`` 三要素，缺一 UI 不渲染徽章。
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
    summary: str = Field(..., max_length=500, description="摘要，供证据抽屉展示")


class ReasoningChainStep(BaseModel):
    """推理链单步：每步必须引用具体 input_field，禁止无来源表述。"""

    step: int
    input_field: str = Field(..., description="输入白名单中的具体字段名")
    rule: str = Field(..., description="命中规则如 R_STRUCT_02")
    conclusion: str = Field(..., max_length=300)


class RuleHit(BaseModel):
    """规则命中记录。"""

    rule_id: str = Field(..., description="如 R_STRUCT_02")
    result: bool
    detail: str = Field(..., max_length=300)
    evidence: list[str] = Field(default_factory=list, description="证据字段名列表")


T = TypeVar("T")


class UnifiedEnvelope(BaseModel):
    """包裹所有 Agent 输出的信封，强制三要素。

    子 Agent 不得修改 ``verdict`` / ``structure_type``（由规则引擎写入），
    只能填充 ``parsed_output``。
    """

    agent_id: AGENT_ID
    input_refs: list[InputRecord] = Field(..., description="引用过的原始输入")
    reasoning_chain: list[ReasoningChainStep] = Field(default_factory=list)
    rules_hit: list[RuleHit] = Field(default_factory=list)
    verdict: Optional[VERDICT_TYPE] = None
    structure_type: Optional[STRUCTURE_TYPE] = None
    conflict: bool = Field(default=False, description="LLM 输出与规则引擎冲突时标 true")
    parsed_output: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=datetime.now)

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
            "verdict": self.verdict,
            "structure_type": self.structure_type,
            "conflict": self.conflict,
            "rules_hit_count": len(self.rules_hit),
            "reasoning_steps": len(self.reasoning_chain),
            "input_refs": [r.input_id for r in self.input_refs],
            "parsed_output": self.parsed_output,
            "timestamp": self.timestamp.isoformat(),
        }
