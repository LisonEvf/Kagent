"""RSI 反馈数据契约（Recursive Self-Improvement · Phase 0 数据基础）。

RSI 是覆盖在 Kagent 交易体系之上的「元学习」层：它不直接参与盘中判定，
而是把每一次市场分析 / 交易假设当作一次「可证伪的预测」，记录、事后回填结果、
再统计归因，反哺 Agent 的分析框架与规则。

本模块定义反馈闭环的核心数据结构：

- :class:`TargetPrediction` —— 对单只标的的方向 / 收益预测。
- :class:`AnalysisOutcome` —— 事后回填的结果（实际收益、方向命中率、逻辑证伪）。
- :class:`AnalysisRecord` —— 一条完整的结构化反馈记录（一次分析/一次假设）。
- :class:`InsightRule` —— 从历史反馈中提炼出的、可被注入 System Prompt 的洞见。

设计原则（沿用 plan §0 协议）：
- 只追加：一条 ``AnalysisRecord`` 一旦写入，``outcome`` 只回填不覆盖（逐目标增量更新）。
- 可追溯：每条记录携带 ``input_refs``，可定位到原始复盘卡 / 假设卡。
- LLM 只解释：``outcome.logic_validation`` 由 LLM 生成，方向判定由数据决定，
  不反过。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# 分析类型（供 RSI 在复盘时聚类统计）
ANALYSIS_TYPE = Literal[
    "market_analysis",   # 大盘 / 市场结构分析
    "trade_signal",      # 具体交易信号
    "sector_review",     # 板块复盘
    "structure_hypothesis",  # 结构假设卡（对接 plan §7.2）
]

# 预测方向
DIRECTION = Literal["up", "down", "sideways", "outperform", "underperform"]
OBSERVED_DIRECTION = Literal["up", "down", "sideways"]

# 结果状态
OUTCOME_STATUS = Literal["pending", "verified", "expired"]


class TargetPrediction(BaseModel):
    """对单只标的的预测（一次分析可含多个目标）。"""

    code: str = Field(..., description="股票代码，如 600588")
    name: str = Field(default="", description="标的名称")
    direction: Optional[DIRECTION] = Field(
        default=None,
        description="预测方向：up / down / sideways / outperform / underperform",
    )
    expected_return_pct: Optional[float] = Field(
        default=None, ge=-1.0, le=10.0,
        description="期望收益率（%），可选，用于量化校准",
    )
    expected_by_day: int = Field(
        default=3, ge=1, le=30,
        description="期望在 N 个交易日内兑现（对接 OutcomeTracker 的 T+N）",
    )

    # ── 事后回填（由 OutcomeTracker 写入，分析发出时为空）──
    actual_return_pct: Optional[float] = Field(
        default=None, description="区间实际收益率（%）",
    )
    observed_direction: Optional[OBSERVED_DIRECTION] = Field(
        default=None, description="实际观测方向",
    )
    direction_correct: Optional[bool] = Field(
        default=None,
        description="预测方向与实际是否一致（由数据判定，非 LLM）",
    )
    checked_at: Optional[str] = Field(
        default=None, description="回填时间 ISO 格式",
    )


class AnalysisOutcome(BaseModel):
    """一次分析的事后结果（由 OutcomeTracker 增量回填）。"""

    status: OUTCOME_STATUS = Field(
        default="pending", description="pending → verified → expired",
    )
    targets: list[TargetPrediction] = Field(
        default_factory=list, description="各标的的实际结果回填",
    )
    aggregate_return_pct: Optional[float] = Field(
        default=None, description="目标组合加权平均实际收益",
    )
    direction_accuracy: Optional[float] = Field(
        default=None, ge=0.0, le=1.0,
        description="方向命中率（0~1），用于置信度校准",
    )
    checked_offsets: list[int] = Field(
        default_factory=list, description="已回填的 T+N 偏移列表",
    )
    logic_validation: str = Field(
        default="", max_length=500,
        description="LLM 对「逻辑是否与结果一致」的解释（可追溯）",
    )
    verified_at: Optional[str] = Field(default=None, description="最终验证时间")

    @field_validator("targets")
    @classmethod
    def _no_duplicate_codes(cls, v: list[TargetPrediction]) -> list[TargetPrediction]:
        codes = [t.code for t in v]
        if len(codes) != len(set(codes)):
            raise ValueError("targets.code 不可重复")
        return v

    def target_by_code(self, code: str) -> TargetPrediction | None:
        for t in self.targets:
            if t.code == code:
                return t
        return None


class AnalysisRecord(BaseModel):
    """一条完整的结构化反馈记录（一次分析 / 一次假设）。

    这是 RSI 数据基础的原子单元。分析发出时写入 ``hypothesis`` 段；
    事后由 OutcomeTracker 回填 ``outcome`` 段；复盘 Agent 读取全部记录做统计归因。
    """

    id: str = Field(..., description="唯一 id：RSI-YYYYMMDD-HHMMSS-NNN")
    timestamp: datetime = Field(default_factory=datetime.now)
    analysis_type: ANALYSIS_TYPE = Field(..., description="分析类型")

    # ── 分析发出时写入（hypothesis 段）──
    user_query: str = Field(default="", max_length=1000, description="用户原始问题")
    core_logic: str = Field(..., max_length=1000, description="核心逻辑（可证伪陈述）")
    key_signals: list[str] = Field(default_factory=list, description="关键信号清单")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="分析时给出的置信度")
    expected_horizon_days: int = Field(
        default=3, ge=1, le=30, description="预期验证周期（交易日）",
    )
    market_context: dict = Field(
        default_factory=dict, description="分析时的市场快照（指数 / 情绪等）",
    )
    input_refs: list[str] = Field(
        default_factory=list,
        description="引用键，定位原始复盘卡 / 假设卡 / 事件（可追溯）",
    )
    rsi_tags: list[str] = Field(
        default_factory=list,
        description="供复盘聚类的标签，如 [半导体, 龙头, 竞价]",
    )

    # ── 事后回填（outcome 段）──
    outcome: AnalysisOutcome = Field(default_factory=AnalysisOutcome)

    # ── 自我反思（由 ReviewAgent / JournalAgent 回填）──
    self_reflection: dict = Field(
        default_factory=dict,
        description="rating / errors / lessons，供元学习",
    )

    # ── 派生属性 ──
    @property
    def is_verified(self) -> bool:
        return self.outcome.status == "verified"

    @property
    def direction_correct_count(self) -> int:
        """方向判定正确的目标数。"""
        return sum(1 for t in self.outcome.targets if t.direction_correct is True)

    @property
    def direction_total(self) -> int:
        """有方向判定的目标总数。"""
        return sum(1 for t in self.outcome.targets if t.direction_correct is not None)

    def snapshot(self) -> dict:
        """供复盘统计的扁平视图（不含 outcome 内部细节）。"""
        return {
            "id": self.id,
            "analysis_type": self.analysis_type,
            "core_logic": self.core_logic,
            "confidence": self.confidence,
            "expected_horizon_days": self.expected_horizon_days,
            "rsi_tags": list(self.rsi_tags),
            "input_refs": list(self.input_refs),
            "direction_correct": self.direction_correct_count,
            "direction_total": self.direction_total,
            "aggregate_return_pct": self.outcome.aggregate_return_pct,
            "direction_accuracy": self.outcome.direction_accuracy,
            "verified": self.is_verified,
        }


class InsightRule(BaseModel):
    """从历史反馈提炼的洞见规则（可注入 SYSTEM_INSIGHTS.md）。

    RSI 复盘的产出物：把统计显著的规律编码为结构化规则，
    经人工确认后注入 Agent 的动态 System Prompt。
    """

    id: str = Field(..., description="INSIGHT-YYYYMMDD-NNN")
    kind: Literal["caution", "reinforce", "calibration", "new_pattern"] = Field(
        ..., description="caution=盲区 / reinforce=优势 / calibration=校准 / new_pattern=新信号",
    )
    statement: str = Field(..., max_length=500, description="洞见陈述")
    evidence: dict = Field(
        default_factory=dict,
        description="支撑数据：样本数 / 胜率 / 盈亏比 / IC 等",
    )
    applies_to: list[str] = Field(
        default_factory=list,
        description="适用标签 / 信号 / 标的类别，如 [半导体, 弱链类]",
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="规则可信度（基于样本量）")
    requires_human_confirm: bool = Field(
        default=True, description="注入 System Prompt 前需人工确认（plan §0 协议）",
    )
    effective_version: str = Field(
        default="", description="关联规则版本号（对接程序记忆）",
    )
    created_at: datetime = Field(default_factory=datetime.now)
