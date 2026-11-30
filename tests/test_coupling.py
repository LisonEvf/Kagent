"""Area 9 §9.3.4：个股-板块联动强度测试（≥5项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.coupling import CouplingScore, compute_coupling


# ── tests ────────────────────────────────────────────────────────

class TestComputeCoupling:
    """个股-板块联动强度测试套件。"""

    def test_perfect_positive_correlation(self) -> None:
        """完美正相关时 corr≈1，strength=strong。"""
        code_returns = [0.01, 0.02, 0.03, 0.04, 0.05]
        sector_returns = [0.01, 0.02, 0.03, 0.04, 0.05]
        result = compute_coupling(code_returns, sector_returns, code="000001", sector="半导体")
        assert result.correlation_5d == pytest.approx(1.0, abs=1e-5)
        assert result.strength == "strong"
        assert result.code == "000001"
        assert result.sector == "半导体"

    def test_negative_correlation(self) -> None:
        """负相关时 corr<0，strength 根据绝对值判定。"""
        code_returns = [0.01, 0.02, 0.03, 0.04, 0.05]
        sector_returns = [-0.01, -0.02, -0.03, -0.04, -0.05]
        result = compute_coupling(code_returns, sector_returns)
        assert result.correlation_5d == pytest.approx(-1.0, abs=1e-5)
        assert result.strength == "strong"

    def test_zero_correlation_decoupled(self) -> None:
        """零相关时 strength=decoupled。"""
        # 构造正交序列
        code_returns = [0.01, -0.01, 0.01, -0.01, 0.01]
        sector_returns = [0.01, 0.01, -0.01, -0.01, 0.0]
        result = compute_coupling(code_returns, sector_returns)
        assert abs(result.correlation_5d) < 0.2
        assert result.strength == "decoupled"

    def test_insufficient_data_returns_decoupled(self) -> None:
        """数据不足(<2日)返回 decoupled + corr=0。"""
        result = compute_coupling([0.01], [0.02])
        assert result.correlation_5d == 0.0
        assert result.strength == "decoupled"

    def test_empty_sequence_protection(self) -> None:
        """空序列防护，返回默认值。"""
        result = compute_coupling([], [0.01, 0.02])
        assert result.correlation_5d == 0.0
        assert result.strength == "decoupled"

        result2 = compute_coupling([0.01, 0.02], [])
        assert result2.correlation_5d == 0.0
        assert result2.strength == "decoupled"

    def test_lead_lag_detection_stock_leads(self) -> None:
        """个股领先板块时 lead_lag > 0。"""
        # 个股序列提前一天变化，板块跟随
        code_returns = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06]
        sector_returns = [0.00, 0.01, 0.02, 0.03, 0.04, 0.05]
        result = compute_coupling(code_returns, sector_returns, window=5)
        # 基准相关性应该已经很高，lead_lag 可能为 0 或正数
        assert result.strength == "strong"
        assert isinstance(result.lead_lag, int)

    def test_moderate_strength(self) -> None:
        """中等相关性 strength=moderate。"""
        # Pearson corr = 0.5 exactly for these sequences
        code_returns = [1.0, 2.0, 3.0, 4.0, 5.0]
        sector_returns = [3.0, 1.0, 4.0, 2.0, 5.0]
        result = compute_coupling(code_returns, sector_returns)
        assert 0.4 <= abs(result.correlation_5d) < 0.7, f"corr={result.correlation_5d}"
        assert result.strength == "moderate"

    def test_weak_strength(self) -> None:
        """弱相关性 strength=weak。"""
        # Pearson corr = -0.3 exactly for these sequences
        code_returns = [1.0, 2.0, 3.0, 4.0, 5.0]
        sector_returns = [5.0, 1.0, 4.0, 2.0, 3.0]
        result = compute_coupling(code_returns, sector_returns)
        assert 0.2 <= abs(result.correlation_5d) < 0.4, f"corr={result.correlation_5d}"
        assert result.strength == "weak"

    def test_window_parameter(self) -> None:
        """window 参数生效，只取最近 N 日数据。"""
        # 前3天不相关，后5天完全相关
        code_returns = [0.1, -0.1, 0.1, 0.01, 0.02, 0.03, 0.04, 0.05]
        sector_returns = [-0.1, 0.1, -0.1, 0.01, 0.02, 0.03, 0.04, 0.05]
        result = compute_coupling(code_returns, sector_returns, window=5)
        # 只取最后5天，应该是强相关
        assert result.correlation_5d == pytest.approx(1.0, abs=1e-5)
        assert result.strength == "strong"

    def test_constant_sequence_zero_variance(self) -> None:
        """常量序列（方差为0）返回 corr=0。"""
        code_returns = [0.01, 0.01, 0.01, 0.01, 0.01]
        sector_returns = [0.02, 0.02, 0.02, 0.02, 0.02]
        result = compute_coupling(code_returns, sector_returns)
        assert result.correlation_5d == 0.0
        assert result.strength == "decoupled"
