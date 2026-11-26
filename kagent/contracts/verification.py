"""验证裁决契约（对应 plan §7.5 / §13.4）。

三段验证：AuctionAgent（竞价）、Open30Agent（开盘30分钟）、
IntradaySentinel（盘中）。每段产出 :class:`VerificationVerdict`，
由规则引擎判定 confirmed/falsified/pending，LLM 仅生成说明文本。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from .base import VERDICT_TYPE, UnifiedEnvelope


class VerificationVerdict(BaseModel):
    """单段验证裁决。

    confirmed 数 ≥ 2 且无 falsified → confirmed；否则 falsified；否则 pending。
    （对应 plan §12.2 判定规则）
    """

    stage: str = Field(..., description="auction | open30 | intraday")
    hypothesis_id: str = Field(..., description="被验证的假设卡 id（H-YYYYMMDD）")
    # §7.3 放宽：plan §7.5 的裁决不携带结构类型（由结论卡统一判定）。
    structure_type: str | None = None
    confirmed: int = 0
    falsified: int = 0
    pending: int = 0
    result: VERDICT_TYPE
    matched_points: list[str] = Field(default_factory=list)
    failed_points: list[str] = Field(default_factory=list)
    new_structure_hint: str = Field(default="", description="证伪后的备选结构（仅 Open30Agent 填）")
    suggested_action: str = Field(default="", description="动作建议（≤仓位数字，仅说明）")
    evidence_refs: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=datetime.now)

    def to_envelope(self, hint_text: str = "", agent: str = "Open30Agent") -> UnifiedEnvelope:
        """包装为信封；verdict 由规则引擎回填，LLM 仅填充 hint_text。"""
        return UnifiedEnvelope(
            agent_id=agent,
            input_refs=[],
            reasoning_chain=[],
            rules_hit=[],
            verdict=self.result,
            structure_type=self.structure_type,
            parsed_output={"hint_text": hint_text, "stage": self.stage,
                           "hypothesis_id": self.hypothesis_id,
                           "new_structure_hint": self.new_structure_hint,
                           "suggested_action": self.suggested_action},
        )


class VerificationResult(BaseModel):
    """三段验证汇总：用于结论卡徽章与证伪回写。"""

    structure_type: str
    auction: VerificationVerdict | None = None
    open30: VerificationVerdict | None = None
    intraday: VerificationVerdict | None = None
    overall: VERDICT_TYPE = "pending"
    falsified_writes_back: list[dict] = Field(default_factory=list,
        description="被证伪的假设卡，回写验证记录（仅验证 Agent 可写）")
    timestamp: datetime = Field(default_factory=datetime.now)
