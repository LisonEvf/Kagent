"""复盘卡契约（对应 plan §7.3 / §13.2）。

:class:`ReviewCard` 是 ReviewAgent 的完整输出；
:class:`StructureHypothesis` 是可证伪的市场结构判断，含 guess + 三段验证点 + 证伪条件。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from .base import STRUCTURE_TYPE, UnifiedEnvelope


class StructureHypothesis(BaseModel):
    """可证伪的市场结构判断。

    guess 格式硬性约束：``若{可观察条件}则{结构类型}延续，否则{备选结构}``。
    verify_points 是三段验证点（竞价/开盘30/盘中），falsify_conditions 是可证伪条件。
    """

    guess: str = Field(..., max_length=300,
                        description="若{可观察条件}则{结构}延续，否则{备选结构}")
    structure_type: STRUCTURE_TYPE
    fallback_structure: STRUCTURE_TYPE
    verify_points: list[str] = Field(..., min_length=3, max_length=6,
                                     description="三段验证点：竞价/开盘30/盘中")
    falsify_conditions: list[str] = Field(..., min_length=2, max_length=4,
                                          description="可证伪条件（≥2条）")
    input_id: str = Field(default_factory=lambda: f"H-{datetime.now():%Y%m%d}",
                          description="假设卡唯一标识，供 ScenarioPlan 引用")
    reasoning_chain: list[dict] = Field(default_factory=list,
        description="LLM 推理链摘要（每步引用输入字段名），供证据抽屉展示")
    timestamp: datetime = Field(default_factory=datetime.now)


class ReviewCard(BaseModel):
    """复盘结论卡：结构判断 + 三档预案 + 持仓关联。

    由 ReviewAgent 生成，经规则引擎 R_STRUCT/R_SECTOR/R_TIMING 交叉校验后落库。
    """

    structure_hypothesis: StructureHypothesis
    holdings: list[dict[str, Any]] = Field(default_factory=list,
        description="持仓 {code, role, logic}，用于预案关联")
    timestamp: datetime = Field(default_factory=datetime.now)

    def to_envelope(self, agent_output: dict[str, Any]) -> UnifiedEnvelope:
        """包装为统一信封（verdict/structure_type 由规则引擎回填）。"""
        return UnifiedEnvelope(
            agent_id="ReviewAgent",
            input_refs=[],
            reasoning_chain=[],
            rules_hit=[],
            parsed_output=agent_output,
            structure_type=self.structure_hypothesis.structure_type,
        )
