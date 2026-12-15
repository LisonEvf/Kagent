"""契约层：plan §7 + §16.6 的全部 JSON Schema（pydantic v2 实现）。

所有模型均为不可变优先的 pydantic BaseModel；Agent 侧只读不写
``verdict`` / ``structure_type``（由规则引擎回填）。

导出表 ::

    base:        UnifiedEnvelope, InputRecord, ReasoningChainStep, RuleHit
    market:      MarketSnapshot, KlinePoint, SectorMember ...
    review:      ReviewCard, StructureHypothesis
    plan:        ScenarioPlan, ScenarioPlanThreeGears, Scenario
    verification: VerificationVerdict, VerificationResult, VerifyPoint
    signal:      SignalEvent
    risk:        RiskVerdict, TradeIntent, RiskCheckResult
    journal:     JournalEntry, DeviationRecord
    divergence:  DivergenceFlag
    llm:         LLMCallRecord, LLMValidation
    stock_analysis: StockAnalysis, FactRef, WatchItem
"""

from __future__ import annotations

from .base import (
    InputRecord,
    ReasoningChainStep,
    RuleHit,
    STATUS_BADGE,
    STRUCTURE_TYPE,
    UnifiedEnvelope,
    VERDICT_TYPE,
)
from .divergence import DivergenceFlag
from .human_decision import HumanDecision
from .journal import DeviationRecord, JournalEntry
from .llm import LLMCallRecord, LLMValidation
# noqa: F401 —— 这些是 ``kagent.contracts`` 的**公开导出**（``from kagent.contracts
# import MarketSnapshot`` 等），不是「未使用的 import」。ruff 只看本文件内是否用到，
# 看不到包级 API 的语义。**不要**用 ``ruff --fix`` 删它们。
from .market import (  # noqa: F401
    AuctionPoint,
    BelongBoard,
    CapitalFlow,
    FlowDivergence,
    IntradayPoint,
    KeyLevels,
    LimitUpStock,
    KlinePoint,
    MarketSnapshot,
    MarketState,
    SectorAnomaly,
    SectorLimitStats,
    SectorMember,
    YesterdayLimitPremium,
    SizeBiasTimer,
)
from .plan import Scenario, ScenarioPlan, ScenarioPlanThreeGears
from .review import ReviewCard, StructureHypothesis
from .risk import RiskCheckResult, RiskVerdict, TradeIntent
from .signal import SignalEvent
from .stock_analysis import (
    ACTION_LABEL,
    ACTION_URGENCY,
    FactRef,
    StockAnalysis,
    WatchItem,
)
from .verification import VerificationResult, VerificationVerdict, VerifyPoint

__all__ = [
    "InputRecord", "ReasoningChainStep", "RuleHit", "UnifiedEnvelope",
    "STATUS_BADGE", "STRUCTURE_TYPE", "VERDICT_TYPE",
    "MarketSnapshot", "MarketState", "KlinePoint", "IntradayPoint", "AuctionPoint",
    "CapitalFlow", "BelongBoard", "SectorMember", "KeyLevels",
    "ReviewCard", "StructureHypothesis",
    "ScenarioPlan", "ScenarioPlanThreeGears", "Scenario",
    "VerificationVerdict", "VerificationResult", "VerifyPoint",
    "SignalEvent",
    "RiskVerdict", "TradeIntent", "RiskCheckResult",
    "JournalEntry", "DeviationRecord",
    "DivergenceFlag", "HumanDecision",
    "LLMCallRecord", "LLMValidation",
    # 个股单票分析（P_STOCK_01）
    "StockAnalysis", "FactRef", "WatchItem", "ACTION_LABEL", "ACTION_URGENCY",
]
