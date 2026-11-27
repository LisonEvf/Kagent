"""验证裁决契约（对应 plan §7.5 / §13.4）。

三段验证：AuctionAgent（竞价）、Open30Agent（开盘30分钟）、
IntradaySentinel（盘中）。每段产出 :class:`VerificationVerdict`，
由规则引擎判定 confirmed/falsified/pending，LLM 仅生成说明文本。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .base import ChartMark, STRUCTURE_TYPE, VERDICT_TYPE, UnifiedEnvelope

# 白名单指标（plan 附录 B）：验证点按 ``metric`` 从对应阶段数据取值。
# 竞价：leader_open_pct / auction_volume_ratio / sector_high_open_ratio / premium
# 开盘30：sector_limit_up / leader_board_time_ok / fail_limit_rate / advance_non_main
# 盘中：size_bias_minutes / sector_anomaly_count
VERIFICATION_METRICS: frozenset[str] = frozenset({
    "leader_open_pct", "auction_volume_ratio", "sector_high_open_ratio", "premium",
    "sector_limit_up", "leader_board_time_ok", "fail_limit_rate", "advance_non_main",
    "size_bias_minutes", "sector_anomaly_count",
})


class VerifyPoint(BaseModel):
    """结构化验证点（plan 附录 B / C5）。

    验证 Agent 遍历 ``hypothesis.verify_points.{stage}``，每点按 ``metric``
    从对应阶段数据取值，用 ``comparator`` + ``threshold_ref`` 判定命中 / 未命中。
    ``metric`` 必须在 :data:`VERIFICATION_METRICS` 白名单内。
    """

    stage: Literal["auction", "open30", "intraday"]
    text: str = Field(..., description="展示文案（如“龙头高开≥2%且有量”）")
    metric: str = Field(..., description="白名单指标名（见 VERIFICATION_METRICS）")
    comparator: Literal["ge", "le", "eq", "bool"] = Field(default="ge")
    threshold_ref: str | None = Field(
        default=None, description="threshold_config 键名；None=纯 bool/文本"
    )
    optional: bool = Field(
        default=False, description="可选点：缺失不记 pending（仅影响降级口径）"
    )

    @field_validator("metric")
    @classmethod
    def _metric_whitelist(cls, v: str) -> str:
        if v not in VERIFICATION_METRICS:
            raise ValueError(f"验证指标 {v!r} 不在白名单 VERIFICATION_METRICS")
        return v


class VerificationVerdict(BaseModel):
    """单段验证裁决。

    confirmed 数 ≥ 2 且无 falsified → confirmed；否则 falsified；否则 pending。
    （对应 plan §12.2 判定规则）
    """

    stage: str = Field(..., description="auction | open30 | intraday")
    hypothesis_id: str = Field(..., description="被验证的假设卡 id（H-YYYYMMDD）")
    # C11/O-05：写者白名单（B4/002 硬边界——徽章只能由验证 Agent 写入）+
    # superseded_by（旧卡被新结构证伪时置空→迁移 recompute，旧卡保留不删除）。
    written_by: str | None = Field(
        default=None,
        description="写者 Agent（AuctionAgent/Open30Agent/IntradaySentinel 白名单）",
    )
    superseded_by: str | None = Field(
        default=None,
        description="取代本卡的新的假设卡 id；非空且徽章为 confirmed 时迁移 recompute",
    )
    # §7.3 放宽：plan §7.5 的裁决不携带结构类型（由结论卡统一判定）。
    structure_type: str | None = None
    confirmed: int = 0
    falsified: int = 0
    pending: int = 0
    result: VERDICT_TYPE
    matched_points: list[str] = Field(default_factory=list)
    failed_points: list[str] = Field(default_factory=list)
    # M-12 拆两字段：new_structure_hint 是结构枚举（规则写，仅 Open30Agent 填），
    # hint_text 是 LLM/降级说明文本（LLM 写）。confirmed 时 new_structure_hint=None。
    new_structure_hint: STRUCTURE_TYPE | None = Field(
        default=None, description="证伪后的备选结构枚举（规则写；confirmed 时为 None）"
    )
    hint_text: str = Field(default="", description="LLM/降级说明文本（仅 Open30Agent 填）")
    suggested_action: str = Field(default="", description="动作建议（≤仓位数字，仅说明）")
    evidence_refs: list[str] = Field(default_factory=list)
    event_id: str = Field(
        default="", description="本段验证事件 id（ids.next_event_id 生成，供图表核验）"
    )
    # E 阶段核验面板：每段验证带图表标记（time/stage/result/event_id）。
    chart_marks: list[ChartMark] = Field(default_factory=list)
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
