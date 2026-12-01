"""反馈写入封装（Agent 侧便捷入口）。

把「构造 AnalysisRecord → 写入 store」收敛为一次调用，供 ReviewAgent /
PlanAgent / 结构假设卡生成处调用。LLM 只填充 ``core_logic`` 等文本段；
``id`` / ``timestamp`` / ``outcome`` 由本模块与 OutcomeTracker 写入。

硬边界（plan §0 协议）：
- 不在此处判定方向 / 收益（那是 OutcomeTracker 的职责）。
- ``core_logic`` 必须是可证伪陈述（「若{条件}则{结果}」），禁止「可能上涨」类模糊表述。
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from .contracts import (
    ANALYSIS_TYPE,
    AnalysisOutcome,
    AnalysisRecord,
    TargetPrediction,
)
from .store import FeedbackStore

# RSI 当日自增序号（可读性；唯一性由 uuid 后缀保证）
_counters: dict[str, int] = {}


def next_feedback_id(date: str, seq: int | None = None) -> str:
    """生成唯一反馈记录 id：``RSI-{YYYYMMDD}-{seq:03d}``。

    入参 ``date`` 支持 ``YYYY-MM-DD``（自动去连字符）或 ``YYYYMMDD``。
    """
    clean = date.replace("-", "")
    n = seq if seq is not None else _counters.get(clean, 0) + 1
    _counters[clean] = n
    return f"RSI-{clean}-{n:03d}"


def reset_counters() -> None:
    """测试隔离：清空当日序号计数器。"""
    _counters.clear()


class FeedbackWriter:
    """分析反馈记录的写入入口。"""

    def __init__(self, store: FeedbackStore) -> None:
        self.store = store

    def record(
        self,
        analysis_type: ANALYSIS_TYPE,
        core_logic: str,
        *,
        user_query: str = "",
        key_signals: Iterable[str] | None = None,
        confidence: float = 0.0,
        expected_horizon_days: int = 3,
        market_context: dict | None = None,
        input_refs: Iterable[str] | None = None,
        rsi_tags: Iterable[str] | None = None,
        targets: Iterable[TargetPrediction] | None = None,
        record_id: str | None = None,
        date: str | None = None,
    ) -> AnalysisRecord:
        """写入一条分析反馈记录并返回。

        :param analysis_type: 分析类型。
        :param core_logic: 可证伪的核心逻辑陈述。
        :param targets: 对单只标的的预测列表（可选；无目标则只做逻辑验证）。
        :param record_id: 自定义 id；缺省按日期自增生成。
        :param date: 分析日期（``YYYY-MM-DD``）；缺省取今天，用于 id 与回填窗口。
        """
        today = date or datetime.now().strftime("%Y-%m-%d")
        rid = record_id or next_feedback_id(today)
        now = datetime.now()
        record = AnalysisRecord(
            id=rid,
            timestamp=now,
            analysis_type=analysis_type,
            user_query=user_query[:1000],
            core_logic=core_logic[:1000],
            key_signals=list(key_signals or []),
            confidence=confidence,
            expected_horizon_days=expected_horizon_days,
            market_context=market_context or {},
            input_refs=list(input_refs or []),
            rsi_tags=list(rsi_tags or []),
            outcome=AnalysisOutcome(targets=list(targets or [])),
        )
        self.store.create_record(record)
        return self.store.get_record(rid)
