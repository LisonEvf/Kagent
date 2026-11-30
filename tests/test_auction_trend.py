"""Area 8 §8.3.3 竞价趋势分析器测试。

覆盖：有效高开、虚假高开、快照不足、价格下跌、全部在可撤阶段、边界值。
"""
from __future__ import annotations

import pytest

from kagent.analysis.auction_trend import (
    AuctionSnapshot,
    AuctionTrend,
    analyze_auction_trend,
)


def _snap(time: str, price: float, match: int, cancel: int = 0) -> AuctionSnapshot:
    return AuctionSnapshot(
        time=time, price=price, match_volume=match, cancel_volume=cancel
    )


# ────────────────────────────────────────────────────────────
# 1. 有效高开：不可撤阶段价升量增，撤单比低
# ────────────────────────────────────────────────────────────
class TestEffectiveHighOpen:
    def test_valid_high_open(self):
        snaps = [
            _snap("09:15:00", 10.0, 100, 10),   # 可撤
            _snap("09:17:00", 10.1, 200, 20),   # 可撤
            _snap("09:20:00", 10.2, 500),       # 不可撤起点
            _snap("09:22:00", 10.4, 800),       # 不可撤
            _snap("09:25:00", 10.5, 1200),      # 不可撤终点
        ]
        result = analyze_auction_trend("SH600001", snaps)

        assert isinstance(result, AuctionTrend)
        assert result.code == "SH600001"
        assert result.price_slope > 0
        assert result.volume_trend > 0
        assert result.cancel_ratio < 0.5
        assert result.effective_high_open is True
        assert "有效高开" in result.summary

    def test_price_slope_value(self):
        """验证 price_slope = (last-first)/first 计算正确。"""
        snaps = [
            _snap("09:20:00", 100.0, 500),
            _snap("09:25:00", 105.0, 1000),
        ]
        result = analyze_auction_trend("SZ000001", snaps)
        # (105-100)/100 = 0.05
        assert abs(result.price_slope - 0.05) < 1e-6


# ────────────────────────────────────────────────────────────
# 2. 虚假高开：价升但量缩 + 高撤单
# ────────────────────────────────────────────────────────────
class TestFakeHighOpen:
    def test_fake_high_open_high_cancel(self):
        """价格上行但撤单比过高 → 虚假高开。"""
        snaps = [
            _snap("09:15:00", 10.0, 100, 400),  # 大量撤单
            _snap("09:18:00", 10.1, 50, 300),   # 继续撤
            _snap("09:20:00", 10.2, 500),
            _snap("09:25:00", 10.5, 800),
        ]
        result = analyze_auction_trend("SH600002", snaps)

        assert result.effective_high_open is False
        assert result.cancel_ratio >= 0.5
        assert "虚假高开" in result.summary

    def test_fake_high_open_volume_shrink(self):
        """价格上行但匹配量萎缩 → 虚假高开。"""
        snaps = [
            _snap("09:15:00", 10.0, 100, 10),
            _snap("09:20:00", 10.2, 1000),
            _snap("09:25:00", 10.5, 500),  # 量缩
        ]
        result = analyze_auction_trend("SH600003", snaps)

        assert result.effective_high_open is False
        assert result.volume_trend < 0
        assert "虚假高开" in result.summary


# ────────────────────────────────────────────────────────────
# 3. 快照不足
# ────────────────────────────────────────────────────────────
class TestInsufficientSnapshots:
    def test_empty_snapshots(self):
        result = analyze_auction_trend("SH600004", [])
        assert result.price_slope == 0.0
        assert result.volume_trend == 0.0
        assert result.effective_high_open is False
        assert "不足" in result.summary

    def test_only_one_non_cancellable(self):
        """不可撤阶段只有1个快照 → 不足。"""
        snaps = [
            _snap("09:15:00", 10.0, 100, 10),
            _snap("09:22:00", 10.3, 500),  # 仅1个不可撤
        ]
        result = analyze_auction_trend("SH600005", snaps)
        assert result.price_slope == 0.0
        assert result.effective_high_open is False


# ────────────────────────────────────────────────────────────
# 4. 价格下跌
# ────────────────────────────────────────────────────────────
class TestPriceDecline:
    def test_price_decline_in_non_cancellable(self):
        snaps = [
            _snap("09:15:00", 10.0, 100, 10),
            _snap("09:20:00", 10.2, 500),
            _snap("09:22:00", 10.0, 600),
            _snap("09:25:00", 9.8, 700),
        ]
        result = analyze_auction_trend("SH600006", snaps)

        assert result.price_slope < 0
        assert result.effective_high_open is False
        assert "下行" in result.summary


# ────────────────────────────────────────────────────────────
# 5. 全部在可撤阶段（无不可撤数据）
# ────────────────────────────────────────────────────────────
class TestAllCancellable:
    def test_all_before_cutoff(self):
        snaps = [
            _snap("09:15:00", 10.0, 100, 50),
            _snap("09:17:00", 10.1, 200, 80),
            _snap("09:19:00", 10.2, 300, 100),
        ]
        result = analyze_auction_trend("SH600007", snaps)

        assert result.price_slope == 0.0
        assert result.effective_high_open is False
        # cancel_ratio 应有值
        total_match = 100 + 200 + 300
        total_cancel = 50 + 80 + 100
        expected_cr = total_cancel / (total_match + total_cancel)
        assert abs(result.cancel_ratio - round(expected_cr, 4)) < 1e-4


# ────────────────────────────────────────────────────────────
# 6. 乱序输入仍能正确处理
# ────────────────────────────────────────────────────────────
class TestUnsortedInput:
    def test_unsorted_snapshots(self):
        snaps = [
            _snap("09:25:00", 10.5, 1200),
            _snap("09:15:00", 10.0, 100, 10),
            _snap("09:20:00", 10.2, 500),
            _snap("09:22:00", 10.4, 800),
            _snap("09:17:00", 10.1, 200, 20),
        ]
        result = analyze_auction_trend("SH600008", snaps)

        assert result.effective_high_open is True
        assert result.price_slope > 0
        assert result.volume_trend > 0


# ────────────────────────────────────────────────────────────
# 7. 零值边界
# ────────────────────────────────────────────────────────────
class TestEdgeCases:
    def test_zero_first_price(self):
        """首价为0时 slope 应为0而非除零错误。"""
        snaps = [
            _snap("09:20:00", 0.0, 500),
            _snap("09:25:00", 10.0, 1000),
        ]
        result = analyze_auction_trend("SH600009", snaps)
        assert result.price_slope == 0.0

    def test_zero_first_volume(self):
        """首量为0时 volume_trend 应为0。"""
        snaps = [
            _snap("09:20:00", 10.0, 0),
            _snap("09:25:00", 10.5, 1000),
        ]
        result = analyze_auction_trend("SH600010", snaps)
        assert result.volume_trend == 0.0

    def test_no_cancellable_phase(self):
        """没有可撤阶段快照时 cancel_ratio=0。"""
        snaps = [
            _snap("09:20:00", 10.0, 500),
            _snap("09:25:00", 10.5, 1000),
        ]
        result = analyze_auction_trend("SH600011", snaps)
        assert result.cancel_ratio == 0.0
