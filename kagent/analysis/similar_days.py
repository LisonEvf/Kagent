"""Area 10 §10.3.2：历史相似日回溯。

基于特征向量余弦相似度查找历史相似交易日。
仅供辅助参考，不构成建议。
纯规则，不调用 LLM。
"""
from __future__ import annotations

import math

from pydantic import BaseModel, Field


class DayFeatures(BaseModel):
    """单日特征向量。"""

    limit_up_count: int = 0             # 涨停数
    fail_rate: float = 0.0              # 炸板率
    advance_decline_ratio: float = 1.0  # 涨跌家数比
    sector_concentration: float = 0.0   # 板块集中度(0-1)
    volume_ratio: float = 1.0           # 量比(vs 5日均量)
    structure_type: str = ""            # 结构类型(编码为数字)


class SimilarDayResult(BaseModel):
    """单条相似日结果。"""

    date: str
    similarity: float                   # 相似度(0-1)
    structure_type: str
    next_day_return: float = 0.0        # 次日大盘涨跌(%)
    key_difference: str = ""            # 与查询日的关键差异


# ---------- 内部常量 / 辅助 ----------

_STRUCTURE_ENCODING: dict[str, float] = {
    "euphoria": 1.0,
    "trend_continuation": 0.8,
    "grouping": 0.6,
    "speculation": 0.5,
    "range_bound": 0.3,
    "reversal": 0.2,
    "chaos": 0.1,
}

# 各维度名称（与 DayFeatures 字段顺序一致），用于生成 key_difference
_DIM_NAMES: list[str] = [
    "limit_up_count",
    "fail_rate",
    "advance_decline_ratio",
    "sector_concentration",
    "volume_ratio",
    "structure_type",
]

# 归一化用的上限参考值（limit_up_count 取经验上限 200；其余已在 [0,1] 或合理范围）
_NORM_MAX: list[float] = [200.0, 100.0, 5.0, 1.0, 5.0, 1.0]


def _to_vector(feat: DayFeatures) -> list[float]:
    """将 DayFeatures 转为归一化数值向量（6维）。"""
    struct_val = _STRUCTURE_ENCODING.get(feat.structure_type, 0.0)
    raw = [
        float(feat.limit_up_count),
        feat.fail_rate,
        feat.advance_decline_ratio,
        feat.sector_concentration,
        feat.volume_ratio,
        struct_val,
    ]
    return [min(v / mx, 1.0) if mx > 0 else 0.0 for v, mx in zip(raw, _NORM_MAX)]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _max_diff_dim(q_vec: list[float], h_vec: list[float]) -> str:
    """返回绝对差异最大的维度名称。"""
    diffs = [abs(q - h) for q, h in zip(q_vec, h_vec)]
    idx = max(range(len(diffs)), key=lambda i: diffs[i])
    return _DIM_NAMES[idx]


def find_similar_days(
    query: DayFeatures,
    history: list[tuple[str, DayFeatures, float]],
    top_k: int = 5,
) -> list[SimilarDayResult]:
    """查找历史相似交易日。

    Parameters
    ----------
    query : DayFeatures
        当日特征。
    history : list[tuple[str, DayFeatures, float]]
        历史记录列表，每项为 (date, features, next_day_return)。
    top_k : int
        返回前 K 个最相似结果。

    Returns
    -------
    list[SimilarDayResult]
        按相似度降序排列的结果列表。
    """
    if not history:
        return []

    q_vec = _to_vector(query)

    scored: list[tuple[float, str, DayFeatures, float, list[float]]] = []
    for date, feat, ndr in history:
        h_vec = _to_vector(feat)
        sim = _cosine_similarity(q_vec, h_vec)
        scored.append((sim, date, feat, ndr, h_vec))

    scored.sort(key=lambda t: t[0], reverse=True)

    results: list[SimilarDayResult] = []
    for sim, date, feat, ndr, h_vec in scored[:top_k]:
        diff_dim = _max_diff_dim(q_vec, h_vec)
        results.append(
            SimilarDayResult(
                date=date,
                similarity=round(sim, 4),
                structure_type=feat.structure_type,
                next_day_return=ndr,
                key_difference=f"主要差异在 {diff_dim} 维度",
            )
        )
    return results
