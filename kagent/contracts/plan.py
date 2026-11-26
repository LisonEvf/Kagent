"""三档预案契约（对应 plan §7.4 / §13.3）。

:class:`ScenarioPlan` 是 PlanAgent 输出：超预期/符合预期/低于预期三档
“如果…就…”动作预案，每档含至少一条证伪条件。动作不得含具体下单指令。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from .base import UnifiedEnvelope


class Scenario(BaseModel):
    """单档预案：如果{条件}就{动作}，含证伪条件。"""

    condition: str = Field(..., max_length=300, description="如果…（可观察条件）")
    action: str = Field(..., max_length=300, description="就…（非指令性动作描述）")
    falsify: list[str] = Field(..., min_length=1, description="该档的证伪条件（至少一条）")


class ScenarioPlanThreeGears(BaseModel):
    """三档预案：above/inline/below。"""

    above: Scenario        # 超预期
    inline: Scenario       # 符合预期
    below: Scenario        # 低于预期

    @model_validator(mode="after")
    def _each_has_falsify(self) -> "ScenarioPlanThreeGears":
        for gear in (self.above, self.inline, self.below):
            if not gear.falsify:
                raise ValueError("每档预案必须包含至少一条 falsify 条件")
        return self


class ScenarioPlan(BaseModel):
    """完整预案卡：三档预案 + 关联假设卡 + 阈值引用。"""

    scenarios: ScenarioPlanThreeGears
    structure_hypothesis_ref: str = Field(..., description="关联的 StructureHypothesis.input_id")
    threshold_refs: list[str] = Field(default_factory=list,
                                      description="引用的 threshold_config 字段名，不得写死数字")
    timestamp: datetime = Field(default_factory=datetime.now)

    def to_envelope(self, agent_output: dict) -> UnifiedEnvelope:
        return UnifiedEnvelope(
            agent_id="PlanAgent",
            input_refs=[],
            reasoning_chain=[],
            rules_hit=[],
            parsed_output=agent_output,
        )
