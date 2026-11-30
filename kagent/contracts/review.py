"""复盘卡契约（对应 plan §7.3 / §13.2）。

:class:`ReviewCard` 是 ReviewAgent 的完整输出；
:class:`StructureHypothesis` 是可证伪的市场结构判断，含 guess + 三段验证点 + 证伪条件。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from .base import STRUCTURE_TYPE, UnifiedEnvelope
from .verification import VerifyPoint


class StructureHypothesis(BaseModel):
    """可证伪的市场结构判断。

    guess 格式硬性约束：``若{可观察条件}则{结构类型}延续，否则{备选结构}``。
    verify_points 是三段结构化验证点（竞价/开盘30/盘中），每点含 metric 白名单；
    falsify_conditions 是可证伪条件。
    """

    guess: str = Field(..., max_length=300,
                        description="若{可观察条件}则{结构}延续，否则{备选结构}")
    # §7.2 新字段（plan）：date / structure_confidence / evidence / size_bias / sector_flow。
    date: str = Field(default="", description="判断日期 YYYY-MM-DD")
    structure_confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="结构置信度（经 Area 3 校准器，样本不足时=原始值）")
    # Area 3：校准器输入（pre-calibration）——供影子运行事后记录样本、量化 ECE before/after。
    raw_structure_confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="结构置信度原始值（校准前）")
    # Area 7：置信度三档标签 + 自然语言详情（供 UI 展示）
    confidence_label: str = Field(default="MEDIUM", description="HIGH/MEDIUM/LOW")
    confidence_detail: str = Field(default="", description="自然语言置信度详情")
    evidence: dict = Field(default_factory=dict, description="证据：涨停/炸板/涨跌家数/集中度")
    size_bias: dict = Field(default_factory=dict, description="大小盘偏向")
    sector_flow: dict = Field(default_factory=dict, description="板块资金流向（outflow/inflow/switch）")
    structure_type: STRUCTURE_TYPE | str
    # fallback_structure 放宽：plan §7.2 用中文备选结构标签。
    fallback_structure: STRUCTURE_TYPE | str
    # verify_points：三段结构化验证点（plan 附录 B / C5）；每点含 metric 白名单。
    verify_points: dict[str, list[VerifyPoint]] = Field(
        default_factory=dict, description="三段验证点：竞价/开盘30/盘中"
    )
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

    # §7.6 新字段（plan）：date / market / main_sectors / flow_divergence / self_review。
    date: str = Field(default="", description="复盘日期 YYYY-MM-DD")
    market: dict = Field(default_factory=dict, description="大盘快照（指数/量能/涨跌家数/炸板率）")
    main_sectors: list[dict] = Field(default_factory=list, description="主线板块（含 leader/vanguard/中军）")
    flow_divergence: list[dict] = Field(default_factory=list, description="资金背离标注（仅交叉验证）")
    self_review: dict = Field(default_factory=dict, description="自我复核（预案执行/冲动单/盈亏流程）")
    # 旧字段（兼容生产方迁移）
    structure_hypothesis: StructureHypothesis | None = None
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
            structure_type=self.structure_hypothesis.structure_type if self.structure_hypothesis else None,
        )
