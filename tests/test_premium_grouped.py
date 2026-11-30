"""Area 9 §9.3.1：涨停溢价分组统计测试（≥5项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.premium_grouped import (
    PremiumGroup,
    PremiumGroupedResult,
    compute_premium_grouped,
)


# ── helpers ──────────────────────────────────────────────────────

def _stock(
    code: str,
    board_count: int,
    today_open_pct: float,
    today_close_pct: float = 0.0,
) -> dict:
    return {
        "code": code,
        "board_count": board_count,
        "today_open_pct": today_open_pct,
        "today_close_pct": today_close_pct,
    }


# ── tests ────────────────────────────────────────────────────────

class TestEmptyList:
    """T1: 空列表返回全零值。"""

    def test_empty_returns_all_zeros(self):
        result = compute_premium_grouped([])
        assert isinstance(result, PremiumGroupedResult)
        for group in (result.first_board, result.second_board,
                      result.high_board_3plus, result.overall):
            assert group.count == 0
            assert group.avg_premium == 0.0
            assert group.positive_rate == 0.0
            assert group.median_premium == 0.0


class TestFirstBoardOnly:
    """T2: 只有首板股票时，二板和高位板组为零。"""

    def test_only_first_board(self):
        stocks = [
            _stock("000001", 1, 3.0),
            _stock("000002", 1, -1.5),
            _stock("000003", 1, 5.0),
        ]
        result = compute_premium_grouped(stocks)

        # first_board 应有3只
        fb = result.first_board
        assert fb.count == 3
        assert abs(fb.avg_premium - ((3.0 + (-1.5) + 5.0) / 3)) < 1e-4
        # 正溢价：3.0 > 0, 5.0 > 0 → 2/3 ≈ 66.67%
        assert abs(fb.positive_rate - (2 / 3 * 100)) < 1e-2
        # 中位数：排序 [-1.5, 3.0, 5.0] → 3.0
        assert abs(fb.median_premium - 3.0) < 1e-4

        # 其余组为空
        assert result.second_board.count == 0
        assert result.high_board_3plus.count == 0

        # overall 与 first_board 一致
        assert result.overall.count == 3


class TestAllThreeGroups:
    """T3: 三组都有数据时各自正确统计。"""

    def test_three_groups(self):
        stocks = [
            # 首板
            _stock("A1", 1, 2.0),
            _stock("A2", 1, 4.0),
            # 二板
            _stock("B1", 2, 1.0),
            _stock("B2", 2, -2.0),
            _stock("B3", 2, 3.0),
            # 高位板
            _stock("C1", 3, 5.0),
            _stock("C2", 5, -1.0),
        ]
        result = compute_premium_grouped(stocks)

        # 首板
        assert result.first_board.count == 2
        assert abs(result.first_board.avg_premium - 3.0) < 1e-4
        assert result.first_board.positive_rate == 100.0  # 2/2
        # 中位数: [2.0, 4.0] → (2+4)/2 = 3.0
        assert abs(result.first_board.median_premium - 3.0) < 1e-4

        # 二板
        assert result.second_board.count == 3
        expected_avg = (1.0 + (-2.0) + 3.0) / 3
        assert abs(result.second_board.avg_premium - expected_avg) < 1e-4
        # 正溢价: 1.0>0, 3.0>0 → 2/3
        assert abs(result.second_board.positive_rate - (2 / 3 * 100)) < 1e-2
        # 中位数: [-2.0, 1.0, 3.0] → 1.0
        assert abs(result.second_board.median_premium - 1.0) < 1e-4

        # 高位板
        assert result.high_board_3plus.count == 2
        assert abs(result.high_board_3plus.avg_premium - 2.0) < 1e-4
        # 正溢价: 5.0>0 → 1/2 = 50%
        assert result.high_board_3plus.positive_rate == 50.0
        # 中位数: [-1.0, 5.0] → 2.0
        assert abs(result.high_board_3plus.median_premium - 2.0) < 1e-4

        # overall
        assert result.overall.count == 7


class TestSingleStock:
    """T4: 单只股票正常计算。"""

    def test_single_stock(self):
        stocks = [_stock("X1", 1, 7.5)]
        result = compute_premium_grouped(stocks)

        fb = result.first_board
        assert fb.count == 1
        assert fb.avg_premium == 7.5
        assert fb.positive_rate == 100.0
        assert fb.median_premium == 7.5

        assert result.second_board.count == 0
        assert result.high_board_3plus.count == 0
        assert result.overall.count == 1


class TestPositiveRateCalculation:
    """T5: 正溢价率精确计算（含零值和负值边界）。"""

    def test_positive_rate_with_zero_and_negative(self):
        # 0.0 不算正溢价（要求 > 0）
        stocks = [
            _stock("P1", 1, 0.0),   # 不算正
            _stock("P2", 1, -3.0),  # 不算正
            _stock("P3", 1, 0.01),  # 算正
            _stock("P4", 1, 2.0),   # 算正
        ]
        result = compute_premium_grouped(stocks)
        fb = result.first_board
        assert fb.count == 4
        # 正溢价: 0.01, 2.0 → 2/4 = 50%
        assert fb.positive_rate == 50.0


class TestMedianEvenCount:
    """T6: 偶数个元素的中位数取中间两数均值。"""

    def test_even_median(self):
        stocks = [
            _stock("M1", 2, 1.0),
            _stock("M2", 2, 3.0),
            _stock("M3", 2, 5.0),
            _stock("M4", 2, 7.0),
        ]
        result = compute_premium_grouped(stocks)
        sb = result.second_board
        # 排序 [1,3,5,7] → (3+5)/2 = 4.0
        assert abs(sb.median_premium - 4.0) < 1e-4


class TestBoardCountZeroGoesToFirstBoard:
    """T7: board_count=0 归入首板组。"""

    def test_board_count_zero(self):
        stocks = [_stock("Z1", 0, 2.5)]
        result = compute_premium_grouped(stocks)
        assert result.first_board.count == 1
        assert result.first_board.avg_premium == 2.5
