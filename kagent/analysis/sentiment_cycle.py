"""Area 10 §10.3.1：情绪周期精细指标（W4：unknown / 三态条件）。

五阶段情绪周期判定（冰点/回暖/火热/过热/退潮）+ ``unknown``。
纯规则，不调用 LLM。**不输出建议仓位**——动作只由 strategy.playbook 生成。

W4 修复：
- 缺失指标不再用 0 冒充；条件为三态 ``True / False / None``（None=不可判定）；
- 缺 ``limit_down_seal`` 时 overheat 的第一支路标 unavailable，不静默当成假；
- 没有任何条件命中也**不默认 cooling**，而是 unknown；
- 固定标签分 ``score`` 改名 ``stage_level``（仅阶段序码，不是强度概率）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SentimentMetrics(BaseModel):
    """单日情绪原始指标。未知就是 None，不是 0。"""

    promotion_rate: float | None = None       # 晋级率：昨日涨停→今日继续涨停(%)
    loss_effect: float | None = None          # 亏钱效应：昨日涨停今日平均跌幅(%)
    limit_down_seal: float | None = None      # 跌停封单强度(亿元)，数据源常缺
    consecutive_limit_up: int | None = None   # 最高连板高度
    breadth_ratio: float | None = None        # 上涨家数占比(0-1)
    fail_rate: float | None = None            # 炸板率(%)


class SentimentResult(BaseModel):
    """情绪周期判定结果（phase 是标签，不是概率/收益承诺）。"""

    phase: Literal["ice", "warmup", "hot", "overheat", "cooling", "unknown"]
    #: 阶段序码（0=ice /1=warmup /2=hot /3=overheat /4=cooling /None=unknown）；
    #: 只是标签序号，**不是 0-100 强度分，也不是概率**。
    stage_level: int | None = None
    description: str = ""
    metrics: SentimentMetrics
    #: 每个阶段条件的 tri-state：matched / not_matched / unavailable
    conditions: dict[str, str] = Field(default_factory=dict)
    missing_conditions: list[str] = Field(default_factory=list)


# 仅用于标签序码，不代表强弱数值/概率。
_STAGE_LEVEL: dict[str, int | None] = {
    "ice": 0, "warmup": 1, "hot": 2, "overheat": 3, "cooling": 4,
    "unknown": None,
}

_PHASE_DESC: dict[str, str] = {
    "ice": "市场情绪冰点：亏钱效应显著。",
    "warmup": "情绪开始回暖，局部出现机会。",
    "hot": "情绪高涨，赚钱效应扩散。",
    "overheat": "情绪过热，高位分歧加大。",
    "cooling": "情绪退潮，热点切换频繁。",
    "unknown": "情绪周期未命中明确阶段（条件不足或均未命中），不按退潮处理。",
}

_PRIORITY = ("overheat", "hot", "ice", "warmup", "cooling")


def _cmp(value, op: str, limit) -> bool | None:
    if value is None:
        return None
    if op == ">":
        return value > limit
    if op == ">=":
        return value >= limit
    if op == "<":
        return value < limit
    if op == "<=":
        return value <= limit
    raise ValueError(op)


def _and(*xs: bool | None) -> bool | None:
    if any(x is False for x in xs):
        return False
    if any(x is None for x in xs):
        return None
    return True


def _or(*xs: bool | None) -> bool | None:
    if any(x is True for x in xs):
        return True
    if any(x is None for x in xs):
        return None
    return False


def _checks(m: SentimentMetrics) -> dict[str, bool | None]:
    """每个阶段条件的 tri-state 值。"""
    overheat = _or(
        _and(_cmp(m.promotion_rate, ">", 70), _cmp(m.limit_down_seal, ">", 0)),
        _cmp(m.fail_rate, ">", 40),
    )
    hot = _and(
        _cmp(m.promotion_rate, ">", 50),
        _cmp(m.consecutive_limit_up, ">=", 5),
        _cmp(m.breadth_ratio, ">", 0.6),
    )
    ice = _or(
        _and(_cmp(m.promotion_rate, "<", 20), _cmp(m.loss_effect, ">", 3)),
        _and(_cmp(m.breadth_ratio, "<", 0.3), _cmp(m.consecutive_limit_up, "<=", 2)),
    )
    warmup = _and(
        _cmp(m.promotion_rate, ">=", 20), _cmp(m.promotion_rate, "<=", 40),
        _cmp(m.consecutive_limit_up, "<=", 3),
        _cmp(m.breadth_ratio, ">=", 0.3), _cmp(m.breadth_ratio, "<=", 0.5),
    )
    cooling = _and(_cmp(m.promotion_rate, "<", 40), _cmp(m.fail_rate, ">", 25))
    return {"overheat": overheat, "hot": hot, "ice": ice,
            "warmup": warmup, "cooling": cooling}


def compute_sentiment_cycle(metrics: SentimentMetrics) -> SentimentResult:
    """五阶段 + unknown（纯规则）。

    按 ``overheat > hot > ice > warmup > cooling`` 顺序判定：
    - 第一个 True → 该阶段；
    - 遇到 None（条件不足）→ 不能断言不是该高优阶段，返回 unknown；
    - 全部 False → 也不默认 cooling，而是 unknown（cooling 须显式命中）。
    """
    raw = _checks(metrics)
    conditions = {
        k: ("matched" if v is True else "not_matched" if v is False else "unavailable")
        for k, v in raw.items()
    }
    phase = "unknown"
    for key in _PRIORITY:
        value = raw[key]
        if value is True:
            phase = key
            break
        if value is None:
            phase = "unknown"
            break
    return SentimentResult(
        phase=phase,
        stage_level=_STAGE_LEVEL[phase],
        description=_PHASE_DESC[phase],
        metrics=metrics,
        conditions=conditions,
        missing_conditions=[k for k, v in conditions.items() if v == "unavailable"],
    )
