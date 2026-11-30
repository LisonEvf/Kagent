"""Area 10 §10.3.4：盘口语言分析预留接口测试（≥3项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.order_book import (
    OrderBookAnalysis,
    analyze_order_book,
    is_level2_available,
)


class TestOrderBook:
    """盘口语言分析预留接口测试套件。"""

    def test_analyze_order_book_returns_none(self) -> None:
        """Level2 未接入时 analyze_order_book 返回 None。"""
        result = analyze_order_book("000001")
        assert result is None

    def test_is_level2_available_false(self) -> None:
        """Level2 数据源未接入，is_level2_available 返回 False。"""
        assert is_level2_available() is False

    def test_order_book_analysis_defaults(self) -> None:
        """OrderBookAnalysis 默认值：available=False，reason 说明未接入。"""
        obj = OrderBookAnalysis()
        assert obj.available is False
        assert obj.reason == "Level2 数据源未接入"
        assert obj.bid_depth == 0.0
        assert obj.ask_depth == 0.0
        assert obj.imbalance == 0.0
        assert obj.cancel_speed == 0.0
        assert obj.spoofing_detected is False

    def test_analyze_order_book_various_codes(self) -> None:
        """不同标的代码均返回 None（统一降级）。"""
        for code in ["600519", "300750", "888888"]:
            assert analyze_order_book(code) is None
