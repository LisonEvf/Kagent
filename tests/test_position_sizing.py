"""Area 8 §8.3.4 量化仓位计算器测试。

覆盖：正常计算、负凯利、below情景上限、已满载、volatility=0防护、高波动率降仓。
"""
from __future__ import annotations

import pytest

from kagent.analysis.position_sizing import (
    PositionSizingInput,
    PositionSizingResult,
    calculate_position_size,
)


# ────────────────────────────────────────────────────────────
# 1. 正常计算
# ────────────────────────────────────────────────────────────
class TestNormalCalculation:
    def test_basic_kelly(self):
        """标准参数下凯利分数正确。"""
        inp = PositionSizingInput(
            win_rate=0.6,
            avg_win_loss_ratio=2.0,
            volatility=0.02,
            scenario="above",
        )
        result = calculate_position_size(inp)

        # kelly = 0.6 - 0.4/2.0 = 0.4
        assert abs(result.kelly_fraction - 0.4) < 1e-6
        # vol_adjust = min(0.02/0.02, 2.0) = 1.0
        assert abs(result.vol_adjust - 1.0) < 1e-4
        # raw = 0.4 * 1.0 = 0.4; above cap = max_position=0.8; remaining=0.8
        assert abs(result.size_ratio - 0.4) < 1e-6
        assert isinstance(result.reason, str)
        assert len(result.reason) > 0

    def test_inline_scenario(self):
        """inline 情景上限 0.6。"""
        inp = PositionSizingInput(
            win_rate=0.7,
            avg_win_loss_ratio=3.0,
            volatility=0.02,
            scenario="inline",
        )
        result = calculate_position_size(inp)

        # kelly = 0.7 - 0.3/3.0 = 0.6
        # raw = 0.6 * 1.0 = 0.6 → 刚好等于 inline cap
        assert result.size_ratio <= 0.6 + 1e-9


# ────────────────────────────────────────────────────────────
# 2. 负凯利（低胜率，盈亏比不够）
# ────────────────────────────────────────────────────────────
class TestNegativeKelly:
    def test_negative_kelly_clamped_to_zero(self):
        """胜率极低且盈亏比不足 → 凯利为负 → 截断到0。"""
        inp = PositionSizingInput(
            win_rate=0.2,
            avg_win_loss_ratio=1.0,  # kelly = 0.2 - 0.8/1.0 = -0.6
        )
        result = calculate_position_size(inp)

        assert result.kelly_fraction == 0.0
        assert result.size_ratio == 0.0
        assert "期望为负" in result.reason or "凯利" in result.reason

    def test_zero_win_rate(self):
        """胜率为0 → 凯利必为0。"""
        inp = PositionSizingInput(win_rate=0.0, avg_win_loss_ratio=5.0)
        result = calculate_position_size(inp)
        assert result.kelly_fraction == 0.0
        assert result.size_ratio == 0.0


# ────────────────────────────────────────────────────────────
# 3. below 情景上限
# ────────────────────────────────────────────────────────────
class TestBelowScenarioCap:
    def test_below_caps_at_03(self):
        """below 情景最大仓位 0.3。"""
        inp = PositionSizingInput(
            win_rate=0.8,
            avg_win_loss_ratio=3.0,
            volatility=0.01,
            scenario="below",
        )
        result = calculate_position_size(inp)

        # kelly = 0.8 - 0.2/3 ≈ 0.733
        # vol_adjust = min(0.02/0.01, 2.0) = 2.0
        # raw ≈ 1.467 → 被 below cap 0.3 限制
        assert result.size_ratio <= 0.3 + 1e-9
        assert result.size_ratio >= 0.0

    def test_below_with_low_raw(self):
        """below 情景但 raw < 0.3 → 取 raw。"""
        inp = PositionSizingInput(
            win_rate=0.5,
            avg_win_loss_ratio=1.5,
            volatility=0.02,
            scenario="below",
        )
        result = calculate_position_size(inp)
        # kelly = 0.5 - 0.5/1.5 ≈ 0.1667; vol_adj=1.0; raw≈0.1667 < 0.3
        assert abs(result.size_ratio - result.kelly_fraction * result.vol_adjust) < 1e-6


# ────────────────────────────────────────────────────────────
# 4. 已满载 (current_position >= max_position)
# ────────────────────────────────────────────────────────────
class TestFullyLoaded:
    def test_current_equals_max(self):
        """当前仓位已满 → size=0。"""
        inp = PositionSizingInput(
            win_rate=0.7,
            avg_win_loss_ratio=2.0,
            current_position=0.8,
            max_position=0.8,
        )
        result = calculate_position_size(inp)
        assert result.size_ratio == 0.0
        assert "满载" in result.reason

    def test_current_exceeds_max(self):
        """当前仓位超过上限（异常状态）→ size=0。"""
        inp = PositionSizingInput(
            win_rate=0.7,
            avg_win_loss_ratio=2.0,
            current_position=0.9,
            max_position=0.8,
        )
        result = calculate_position_size(inp)
        assert result.size_ratio == 0.0


# ────────────────────────────────────────────────────────────
# 5. volatility=0 防护
# ────────────────────────────────────────────────────────────
class TestZeroVolatility:
    def test_volatility_zero_no_div_error(self):
        """波动率为0不应触发除零错误，vol_adjust=1.0。"""
        inp = PositionSizingInput(
            win_rate=0.6,
            avg_win_loss_ratio=2.0,
            volatility=0.0,
            scenario="above",
        )
        result = calculate_position_size(inp)

        assert result.vol_adjust == 1.0
        # kelly = 0.4; raw = 0.4 * 1.0 = 0.4
        assert abs(result.size_ratio - 0.4) < 1e-6


# ────────────────────────────────────────────────────────────
# 6. 高波动率降仓
# ────────────────────────────────────────────────────────────
class TestHighVolatilityReduction:
    def test_high_vol_reduces_position(self):
        """高波动率 → vol_adjust < 1 → 仓位降低。"""
        inp_low = PositionSizingInput(
            win_rate=0.6, avg_win_loss_ratio=2.0, volatility=0.02, scenario="above"
        )
        inp_high = PositionSizingInput(
            win_rate=0.6, avg_win_loss_ratio=2.0, volatility=0.06, scenario="above"
        )
        r_low = calculate_position_size(inp_low)
        r_high = calculate_position_size(inp_high)

        # 高波动的 vol_adjust 应更小
        assert r_high.vol_adjust < r_low.vol_adjust
        # 高波动的仓位应更低
        assert r_high.size_ratio < r_low.size_ratio

    def test_vol_adjust_capped_at_2(self):
        """极低波动率时 vol_adjust 不超过 2.0。"""
        inp = PositionSizingInput(
            win_rate=0.6, avg_win_loss_ratio=2.0, volatility=0.001, scenario="above"
        )
        result = calculate_position_size(inp)
        assert result.vol_adjust == 2.0


# ────────────────────────────────────────────────────────────
# 7. 边界 / 综合
# ────────────────────────────────────────────────────────────
class TestEdgeCases:
    def test_zero_avg_win_loss_ratio(self):
        """盈亏比为0 → 避免除零，kelly=0。"""
        inp = PositionSizingInput(win_rate=0.5, avg_win_loss_ratio=0.0)
        result = calculate_position_size(inp)
        assert result.kelly_fraction == 0.0
        assert result.size_ratio == 0.0

    def test_result_is_pydantic_model(self):
        """返回值是 Pydantic 模型。"""
        inp = PositionSizingInput()
        result = calculate_position_size(inp)
        assert isinstance(result, PositionSizingResult)
