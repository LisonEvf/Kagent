"""Area 9 §9.3.4：个股-板块联动强度。

计算个股与所属板块的收益相关性，判断真跟涨还是假跟涨。
纯规则，不调用 LLM。
"""
from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field


class CouplingScore(BaseModel):
    code: str = ""
    sector: str = ""
    correlation_5d: float = 0.0     # 5日收益相关系数(-1~1)
    lead_lag: int = 0               # 领先/滞后天数（正=领先板块）
    strength: Literal["strong", "moderate", "weak", "decoupled"] = "decoupled"


def _pearson_corr(x: list[float], y: list[float]) -> float:
    """手动实现 Pearson 相关系数，不依赖 numpy/scipy。

    corr = Σ((xi-x̄)(yi-ȳ)) / sqrt(Σ(xi-x̄)² × Σ(yi-ȳ)²)
    分母为0时返回0。
    """
    n = len(x)
    if n < 2:
        return 0.0

    mean_x = sum(x) / n
    mean_y = sum(y) / n

    cov_xy = 0.0
    var_x = 0.0
    var_y = 0.0

    for i in range(n):
        dx = x[i] - mean_x
        dy = y[i] - mean_y
        cov_xy += dx * dy
        var_x += dx * dx
        var_y += dy * dy

    denominator = math.sqrt(var_x * var_y)
    if denominator == 0.0:
        return 0.0

    return cov_xy / denominator


def _classify_strength(corr: float) -> Literal["strong", "moderate", "weak", "decoupled"]:
    """根据 |corr| 分类联动强度。"""
    abs_corr = abs(corr)
    if abs_corr >= 0.7:
        return "strong"
    elif abs_corr >= 0.4:
        return "moderate"
    elif abs_corr >= 0.2:
        return "weak"
    else:
        return "decoupled"


def compute_coupling(
    code_returns: list[float],
    sector_returns: list[float],
    code: str = "",
    sector: str = "",
    window: int = 5,
) -> CouplingScore:
    """计算个股与板块的联动强度。

    输入：个股和板块的日收益率序列（最近N日，升序旧→新）。

    逻辑：
    1. 取最近 window 日数据
    2. 计算 Pearson 相关系数（手动实现，不依赖 numpy/scipy）
    3. lead_lag: 简单互相关，找最大相关的偏移量（-2到+2天）
    4. strength 根据 |corr| 分级
    5. 数据不足(<window)时用可用数据计算，不足2日返回decoupled+corr=0
    """
    # 空序列防护
    if not code_returns or not sector_returns:
        return CouplingScore(code=code, sector=sector)

    # 取最近 window 日数据
    code_slice = code_returns[-window:]
    sector_slice = sector_returns[-window:]

    # 对齐长度（取两者较短的）
    min_len = min(len(code_slice), len(sector_slice))

    # 不足2日无法计算相关性
    if min_len < 2:
        return CouplingScore(code=code, sector=sector)

    code_aligned = code_slice[-min_len:]
    sector_aligned = sector_slice[-min_len:]

    # 计算基准相关系数（无偏移）
    base_corr = _pearson_corr(code_aligned, sector_aligned)

    # lead_lag: 在 -2 到 +2 范围内搜索最大相关性的偏移量
    # 正偏移表示个股领先板块（个股在前，板块在后）
    best_corr = base_corr
    best_lag = 0
    max_lag = min(2, min_len - 2)  # 确保偏移后仍有至少2个数据点

    for lag in range(-max_lag, max_lag + 1):
        if lag == 0:
            continue

        if lag > 0:
            # 个股领先：个股取前面的数据，板块取后面的数据
            c = code_aligned[:min_len - lag]
            s = sector_aligned[lag:]
        else:
            # 板块领先：板块取前面的数据，个股取后面的数据
            c = code_aligned[-lag:]
            s = sector_aligned[:min_len + lag]

        if len(c) < 2:
            continue

        corr = _pearson_corr(c, s)
        if abs(corr) > abs(best_corr):
            best_corr = corr
            best_lag = lag

    strength = _classify_strength(base_corr)

    return CouplingScore(
        code=code,
        sector=sector,
        correlation_5d=round(base_corr, 6),
        lead_lag=best_lag,
        strength=strength,
    )
