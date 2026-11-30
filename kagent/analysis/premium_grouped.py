"""Area 9 §9.3.1：涨停溢价分组统计。

将昨日涨停股按连板高度分组，统计今日溢价表现。
纯规则，不调用 LLM。
"""
from __future__ import annotations

import statistics
from pydantic import BaseModel, Field


class PremiumGroup(BaseModel):
    count: int = 0
    avg_premium: float = 0.0       # 平均溢价率(%)
    positive_rate: float = 0.0     # 正溢价占比(%)
    median_premium: float = 0.0    # 中位数溢价率(%)


class PremiumGroupedResult(BaseModel):
    first_board: PremiumGroup       # 首板（昨日1板）
    second_board: PremiumGroup      # 二板（昨日2板）
    high_board_3plus: PremiumGroup  # 高位板（昨日≥3板）
    overall: PremiumGroup           # 全部汇总


def _compute_group(premiums: list[float]) -> PremiumGroup:
    """根据溢价率列表计算单个分组的统计指标。

    Args:
        premiums: 溢价率列表（%），通常取 today_open_pct。

    Returns:
        PremiumGroup 统计结果；空列表返回全零值。
    """
    if not premiums:
        return PremiumGroup()

    count = len(premiums)
    avg_premium = sum(premiums) / count
    positive_count = sum(1 for p in premiums if p > 0)
    positive_rate = (positive_count / count) * 100.0

    # 中位数：偶数个时取中间两数均值
    sorted_p = sorted(premiums)
    n = len(sorted_p)
    if n % 2 == 1:
        median_premium = sorted_p[n // 2]
    else:
        median_premium = (sorted_p[n // 2 - 1] + sorted_p[n // 2]) / 2.0

    return PremiumGroup(
        count=count,
        avg_premium=round(avg_premium, 4),
        positive_rate=round(positive_rate, 4),
        median_premium=round(median_premium, 4),
    )


def compute_premium_grouped(yesterday_limit_ups: list[dict]) -> PremiumGroupedResult:
    """将昨日涨停股按连板高度分组，统计今日溢价表现。

    输入：昨日涨停股列表，每项含：
      - code: str
      - board_count: int (昨日连板高度)
      - today_open_pct: float (今日开盘涨幅%)
      - today_close_pct: float (今日收盘涨幅%)

    逻辑：
    1. 按 board_count 分组：1→first_board, 2→second_board, ≥3→high_board_3plus
    2. 每组计算：count, avg_premium(today_open_pct), positive_rate(today_open_pct>0占比), median
    3. overall = 全部汇总
    4. 空组返回 count=0 的零值

    边界：空列表返回全零；单只股票正常计算。
    """
    first_premiums: list[float] = []
    second_premiums: list[float] = []
    high_premiums: list[float] = []

    for item in yesterday_limit_ups:
        board_count = item.get("board_count", 0)
        open_pct = item.get("today_open_pct", 0.0)

        if board_count <= 1:
            first_premiums.append(open_pct)
        elif board_count == 2:
            second_premiums.append(open_pct)
        else:  # >= 3
            high_premiums.append(open_pct)

    all_premiums = first_premiums + second_premiums + high_premiums

    return PremiumGroupedResult(
        first_board=_compute_group(first_premiums),
        second_board=_compute_group(second_premiums),
        high_board_3plus=_compute_group(high_premiums),
        overall=_compute_group(all_premiums),
    )
