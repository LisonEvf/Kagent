"""RSI —— Recursive Self-Improvement（递归自我改进）元学习层。

RSI 不参与盘中判定，而是把每一次市场分析 / 交易假设当作「可证伪的预测」：

1. **记录**（FeedbackWriter）：分析发出时写入 :class:`AnalysisRecord`（只记假设）。
2. **回填**（OutcomeTracker）：按 T+N 偏移向行情源拉取实际收益，判定方向、
   回填 ``outcome``（数据决定，LLM 只解释）。
3. **归因**（Phase 1+）：复盘 Agent 读取全部记录做统计归因，提炼 :class:`InsightRule`，
   经人工确认后注入动态 System Prompt，反哺分析框架。

Phase 0 交付：反馈契约（contracts）+ 存储（store）+ 结果追踪（outcome_tracker）
+ 写入封装（writer）。

用法::

    from kagent.rsi import FeedbackWriter, OutcomeTracker, InMemoryFeedbackStore
    from kagent.rsi.outcome_tracker import TargetReturn

    store = InMemoryFeedbackStore()
    w = FeedbackWriter(store)
    rec = w.record(
        analysis_type="structure_hypothesis",
        core_logic="若机器人板块竞价高开家数≥50% 则抱团延续，否则撤退",
        targets=[TargetPrediction(code="600588", direction="up")],
        rsi_tags=["机器人", "抱团", "竞价"],
    )
    # 收盘后
    tracker = OutcomeTracker(store, quote_provider=MyQuoteProvider())
    tracker.run_checks()
"""

from __future__ import annotations

from .contracts import (
    ANALYSIS_TYPE,
    AnalysisOutcome,
    AnalysisRecord,
    InsightRule,
    TargetPrediction,
)
from .outcome_tracker import OutcomeTracker, QuoteProvider, TargetReturn
from .store import (
    FeedbackStore,
    InMemoryFeedbackStore,
    JSONFileFeedbackStore,
    build_store,
)
from .writer import FeedbackWriter, next_feedback_id, reset_counters

__all__ = [
    "ANALYSIS_TYPE",
    "AnalysisRecord",
    "AnalysisOutcome",
    "TargetPrediction",
    "InsightRule",
    "FeedbackStore",
    "InMemoryFeedbackStore",
    "JSONFileFeedbackStore",
    "build_store",
    "OutcomeTracker",
    "QuoteProvider",
    "TargetReturn",
    "FeedbackWriter",
    "next_feedback_id",
    "reset_counters",
]
