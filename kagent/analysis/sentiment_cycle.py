"""Area 10 §10.3.1：情绪周期精细指标。

五阶段情绪周期判定（冰点/预热/高潮/过热/退潮）。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SentimentMetrics(BaseModel):
    """单日情绪原始指标。"""

    promotion_rate: float = 0.0       # 晋级率：昨日涨停→今日继续涨停(%)
    loss_effect: float = 0.0          # 亏钱效应：昨日涨停今日平均跌幅(%)
    limit_down_seal: float = 0.0      # 跌停封单强度(亿元)
    consecutive_limit_up: int = 0     # 最高连板高度
    breadth_ratio: float = 0.5        # 上涨家数占比(0-1)
    fail_rate: float = 0.0            # 炸板率(%)


class SentimentResult(BaseModel):
    """情绪周期判定结果。"""

    phase: Literal["ice", "warmup", "hot", "overheat", "cooling"]
    score: float = 0.0                # 综合情绪分数(0-100)
    description: str = ""             # 自然语言描述
    metrics: SentimentMetrics


# ---------- 内部辅助 ----------

_PHASE_SCORE: dict[str, float] = {
    "ice": 0.0,
    "warmup": 25.0,
    "hot": 50.0,
    "overheat": 75.0,
    "cooling": 40.0,
}

_PHASE_DESC: dict[str, str] = {
    "ice": "市场情绪冰点，亏钱效应显著，建议空仓或极轻仓观望。",
    "warmup": "情绪开始回暖，局部机会出现，可小仓位试错。",
    "hot": "情绪高涨，赚钱效应扩散，可适当加仓参与主线。",
    "overheat": "情绪过热，高位分歧加大，注意控制仓位与止盈。",
    "cooling": "情绪退潮，热点切换频繁，建议降低仓位等待企稳。",
}


def _check_overheat(m: SentimentMetrics) -> bool:
    return (m.promotion_rate > 70 and m.limit_down_seal > 0) or m.fail_rate > 40


def _check_hot(m: SentimentMetrics) -> bool:
    return m.promotion_rate > 50 and m.consecutive_limit_up >= 5 and m.breadth_ratio > 0.6


def _check_ice(m: SentimentMetrics) -> bool:
    cond_a = m.promotion_rate < 20 and m.loss_effect > 3
    cond_b = m.breadth_ratio < 0.3 and m.consecutive_limit_up <= 2
    return cond_a or cond_b


def _check_warmup(m: SentimentMetrics) -> bool:
    return (
        20 <= m.promotion_rate <= 40
        and m.consecutive_limit_up <= 3
        and 0.3 <= m.breadth_ratio <= 0.5
    )


def _check_cooling(m: SentimentMetrics) -> bool:
    return m.promotion_rate < 40 and m.fail_rate > 25


def compute_sentiment_cycle(metrics: SentimentMetrics) -> SentimentResult:
    """五阶段情绪周期判定（纯规则）。

    优先级：overheat > hot > ice > warmup > cooling（按严重程度排序）。
    若均不满足则兜底为 cooling。
    """
    if _check_overheat(metrics):
        phase = "overheat"
    elif _check_hot(metrics):
        phase = "hot"
    elif _check_ice(metrics):
        phase = "ice"
    elif _check_warmup(metrics):
        phase = "warmup"
    else:
        phase = "cooling"

    return SentimentResult(
        phase=phase,
        score=_PHASE_SCORE[phase],
        description=_PHASE_DESC[phase],
        metrics=metrics,
    )
