"""Area 10 §10.3.3：跨市场联动监控测试（≥4项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.cross_market import CrossMarketSignal, analyze_cross_market


class TestAnalyzeCrossMarket:
    """跨市场联动监控测试套件。"""

    def test_all_none_returns_zero_normal(self) -> None:
        """全部 None 输入返回零值 + normal。"""
        result = analyze_cross_market()
        assert result.ah_premium == 0.0
        assert result.futures_basis == 0.0
        assert result.futures_basis_pct == 0.0
        assert result.us_overnight_change == 0.0
        assert result.signal == ""
        assert result.risk_level == "normal"

    def test_futures_deep_discount_warning(self) -> None:
        """期指深度贴水（基差率 < -2%）→ warning。"""
        # spot=4000, futures=3900 → basis=-100, pct=-2.5%
        result = analyze_cross_market(
            futures_price=3900.0,
            spot_price=4000.0,
        )
        assert result.futures_basis == pytest.approx(-100.0)
        assert result.futures_basis_pct == pytest.approx(-2.5)
        assert "期指深度贴水" in result.signal
        assert result.risk_level == "warning"

    def test_ah_high_premium_caution(self) -> None:
        """AH溢价 > 40% → caution。"""
        result = analyze_cross_market(ah_premium=50.0)
        assert result.ah_premium == 50.0
        assert "A股相对H股显著高估" in result.signal
        assert result.risk_level == "caution"

    def test_us_overnight_drop_warning(self) -> None:
        """隔夜美股跌 > 2% → warning。"""
        result = analyze_cross_market(us_index_change=-3.5)
        assert result.us_overnight_change == -3.5
        assert "外围利空" in result.signal
        assert result.risk_level == "warning"

    def test_multiple_signals_concatenated(self) -> None:
        """多信号叠加时拼接，risk_level 取最高级。"""
        # 同时触发：期指贴水(warning) + AH高估(caution) + 美股跌(warning)
        result = analyze_cross_market(
            ah_premium=45.0,
            futures_price=3800.0,
            spot_price=4000.0,
            us_index_change=-2.5,
        )
        assert "期指深度贴水" in result.signal
        assert "A股相对H股显著高估" in result.signal
        assert "外围利空" in result.signal
        # 分隔符为中文分号
        assert "；" in result.signal
        # warning 优先级最高
        assert result.risk_level == "warning"

    def test_futures_premium_caution(self) -> None:
        """期指升水（基差率 > 2%）→ caution。"""
        # spot=4000, futures=4100 → basis=100, pct=2.5%
        result = analyze_cross_market(
            futures_price=4100.0,
            spot_price=4000.0,
        )
        assert result.futures_basis == pytest.approx(100.0)
        assert result.futures_basis_pct == pytest.approx(2.5)
        assert "期指升水" in result.signal
        assert result.risk_level == "caution"

    def test_spot_price_zero_no_division_error(self) -> None:
        """spot_price=0 时不除零，基差率为0。"""
        result = analyze_cross_market(futures_price=4000.0, spot_price=0.0)
        assert result.futures_basis == 4000.0
        assert result.futures_basis_pct == 0.0
        assert result.risk_level == "normal"

    def test_partial_inputs_only_filled_fields(self) -> None:
        """部分输入仅填充对应字段，其余保持默认。"""
        result = analyze_cross_market(ah_premium=30.0)
        assert result.ah_premium == 30.0
        assert result.futures_basis == 0.0
        assert result.us_overnight_change == 0.0
        # 30% < 40%，无信号
        assert result.signal == ""
        assert result.risk_level == "normal"
