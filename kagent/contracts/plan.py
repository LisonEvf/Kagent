"""三档预案契约（对应 plan §7.4 / §13.3）。

:class:`ScenarioPlan` 是 PlanAgent 输出：超预期/符合预期/低于预期三档
“如果…就…”动作预案，每档含至少一条证伪条件。动作不得含具体下单指令。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from .base import UnifiedEnvelope


class ScenarioAction(BaseModel):
    """Area 7 §7.3.4：结构化动作指令（替代自由文本 action）。

    向后兼容：旧字符串格式自动包装为 ScenarioAction(description=old_str)。
    """

    description: str = Field(default="", max_length=300, description="原自由文本（保留兼容）")
    action_type: str = Field(default="WAIT", description="ADD/REDUCE/HOLD/CLOSE/WAIT")
    target_codes: list[str] = Field(default_factory=list, description="标的列表")
    size_ratio: float | None = Field(default=None, ge=0.0, le=1.0, description="目标仓位比例")
    stop_loss: float | None = Field(default=None, description="止损价")
    take_profit: float | None = Field(default=None, description="止盈价")
    falsify: str = Field(default="", max_length=300, description="证伪条件")


class Scenario(BaseModel):
    """单档预案：如果{条件}就{动作}，含证伪条件。"""

    condition: str = Field(..., max_length=300, description="如果…（可观察条件）")
    action: str = Field(..., max_length=300, description="就…（非指令性动作描述）")
    # Area 7：结构化动作指令（可选，向后兼容）
    structured_action: ScenarioAction | None = Field(default=None, description="结构化动作指令")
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

    # §7.7 新字段（plan）：date / base_position_cap / watchlist；
    # scenarios 放宽为联合类型（plan 每档不含 falsify，旧版要求每档至少一条）。
    scenarios: ScenarioPlanThreeGears | dict
    date: str = Field(default="", description="预案日期 YYYY-MM-DD")
    base_position_cap: float = Field(default=0.0, ge=0.0, le=1.0, description="基准仓位上限")
    watchlist: dict = Field(default_factory=dict, description="观察池分层清单 L1/L2/L3")
    # 旧字段（兼容生产方迁移）
    structure_hypothesis_ref: str | None = None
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
