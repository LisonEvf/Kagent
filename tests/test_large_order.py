"""Area 9 §9.3.2：逐笔大单检测测试（≥5项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.large_order import LargeOrderSignal, detect_large_orders


# ── helpers ──────────────────────────────────────────────────────

def _tx(price: float, volume: int, direction: str, amount: float | None = None) -> dict:
    """构造一笔成交记录。amount 缺省时自动计算 price * volume * 100。"""
    if amount is None:
        amount = price * volume * 100
    return {
        "price": price,
        "volume": volume,
        "amount": amount,
        "direction": direction,
    }


# ── tests ────────────────────────────────────────────────────────

class TestEmptyTransactions:
    """T1: 空 transactions 返回零值信号。"""

    def test_empty_returns_zero_signal(self):
        sig = detect_large_orders("600519", [])
        assert isinstance(sig, LargeOrderSignal)
        assert sig.code == "600519"
        assert sig.net_large_buy == 0.0
        assert sig.large_buy_ratio == 0.0
        assert sig.retail_sell_ratio == 0.0
        assert sig.divergence is False
        assert sig.total_volume == 0.0
        assert sig.sample_count == 0


class TestAllLargeOrders:
    """T2: 全大单场景，散户比为0。"""

    def test_all_large(self):
        txs = [
            _tx(10.0, 100, "buy", 600_000),   # 大单买
            _tx(10.0, 80, "sell", 800_000),    # 大单卖
        ]
        sig = detect_large_orders("000001", txs, threshold=500_000)

        assert sig.sample_count == 2
        assert sig.net_large_buy == 600_000 - 800_000  # -200000
        # 大单买入占总买入 = 600000 / (600000 + 0) = 1.0
        assert sig.large_buy_ratio == 1.0
        # 散户卖出占总卖出 = 0 / (800000 + 0) = 0.0
        assert sig.retail_sell_ratio == 0.0
        assert sig.divergence is False  # net_large_buy < 0
        assert sig.total_volume == 1_400_000


class TestAllRetailOrders:
    """T3: 全小单（散户）场景，大单比为0。"""

    def test_all_retail(self):
        txs = [
            _tx(10.0, 10, "buy", 10_000),
            _tx(10.0, 20, "sell", 20_000),
        ]
        sig = detect_large_orders("000002", txs, threshold=500_000)

        assert sig.sample_count == 2
        assert sig.net_large_buy == 0.0  # 无大单
        # 大单买入比 = 0 / (0 + 10000) = 0
        assert sig.large_buy_ratio == 0.0
        # 散户卖出比 = 20000 / (0 + 20000) = 1.0
        assert sig.retail_sell_ratio == 1.0
        assert sig.divergence is False


class TestDivergenceTrue:
    """T4: 大单净买入 > 0 且散户净卖出 > 0 → divergence=True。"""

    def test_divergence_detected(self):
        txs = [
            # 大单买入 80万
            _tx(20.0, 200, "buy", 800_000),
            # 大单卖出 60万
            _tx(20.0, 150, "sell", 600_000),
            # 散户买入 5万
            _tx(20.0, 12, "buy", 50_000),
            # 散户卖出 20万
            _tx(20.0, 50, "sell", 200_000),
        ]
        sig = detect_large_orders("000003", txs, threshold=500_000)

        # 大单净买入 = 800000 - 600000 = 200000 > 0 ✓
        assert sig.net_large_buy == 200_000
        # 散户净卖出 = 200000 - 50000 = 150000 > 0 ✓
        assert sig.divergence is True

        # large_buy_ratio = 800000 / (800000 + 50000) ≈ 0.9412
        assert abs(sig.large_buy_ratio - (800_000 / 850_000)) < 1e-4
        # retail_sell_ratio = 200000 / (600000 + 200000) = 0.25
        assert abs(sig.retail_sell_ratio - 0.25) < 1e-4


class TestThresholdBoundary:
    """T5: threshold 边界——恰好等于阈值算大单。"""

    def test_exact_threshold_is_large(self):
        txs = [
            _tx(10.0, 100, "buy", 500_000),   # 恰好 = threshold
            _tx(10.0, 100, "sell", 499_999),   # 差1 → 散户
        ]
        sig = detect_large_orders("000004", txs, threshold=500_000)

        # 500000 >= 500000 → 大单买
        assert sig.net_large_buy == 500_000  # 大单买500k - 大单卖0
        # large_buy_ratio = 500000 / (500000 + 0) = 1.0
        assert sig.large_buy_ratio == 1.0
        # retail_sell_ratio = 499999 / (0 + 499999) = 1.0
        assert sig.retail_sell_ratio == 1.0


class TestDenominatorZeroProtection:
    """T6: 分母为零防护——只有卖出没有买入时 large_buy_ratio=0。"""

    def test_no_buys(self):
        txs = [
            _tx(10.0, 100, "sell", 600_000),  # 大单卖
            _tx(10.0, 10, "sell", 10_000),     # 散户卖
        ]
        sig = detect_large_orders("000005", txs, threshold=500_000)

        # 总买入 = 0 → large_buy_ratio = 0
        assert sig.large_buy_ratio == 0.0
        # 总卖出 = 610000 → retail_sell_ratio = 10000/610000
        assert abs(sig.retail_sell_ratio - (10_000 / 610_000)) < 1e-4
        assert sig.net_large_buy == -600_000

    def test_no_sells(self):
        """只有买入没有卖出时 retail_sell_ratio=0。"""
        txs = [
            _tx(10.0, 100, "buy", 600_000),
            _tx(10.0, 10, "buy", 10_000),
        ]
        sig = detect_large_orders("000006", txs, threshold=500_000)

        assert sig.retail_sell_ratio == 0.0
        assert abs(sig.large_buy_ratio - (600_000 / 610_000)) < 1e-3


class TestDivergenceFalseWhenNetLargeBuyNegative:
    """T7: 大单净买入为负时 divergence=False，即使散户净卖出为正。"""

    def test_no_divergence_when_large_net_negative(self):
        txs = [
            _tx(10.0, 10, "buy", 100_000),     # 大单买
            _tx(10.0, 100, "sell", 800_000),   # 大单卖
            _tx(10.0, 5, "buy", 20_000),       # 散户买
            _tx(10.0, 50, "sell", 300_000),    # 散户卖
        ]
        sig = detect_large_orders("000007", txs, threshold=500_000)

        # net_large_buy = 100000 - 800000 = -700000 < 0
        assert sig.net_large_buy < 0
        assert sig.divergence is False
