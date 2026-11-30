"""Area 8 §8.3.2：动态移动止损测试（≥6项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.trailing_stop import (
    TrailingStopAlert,
    TrailingStopConfig,
    TrailingStopMonitor,
)


# ── helpers ──────────────────────────────────────────────────────

def _default_monitor() -> TrailingStopMonitor:
    return TrailingStopMonitor(TrailingStopConfig(
        activate_pct=0.05,
        trail_pct=0.02,
        min_profit_pct=0.03,
    ))


# ── tests ────────────────────────────────────────────────────────

class TestTrailingStopNotActivated:
    """T1: 浮盈 < activate_pct → 未激活，返回 None。"""

    def test_below_activate_threshold(self):
        m = _default_monitor()
        # 浮盈 = (104 - 100) / 100 = 4% < 5%
        alert = m.check("SH600519", entry_price=100.0,
                        current_price=104.0, high_since_entry=104.0)
        assert alert is None


class TestTrailingStopActivatedButNoTrigger:
    """T2: 已激活但回撤 < trail_pct → 未触发，返回 None。"""

    def test_activated_no_drawdown_trigger(self):
        m = _default_monitor()
        # 浮盈 = (106 - 100) / 100 = 6% ≥ 5% ✓ 激活
        # 回撤 = (107 - 106) / 107 ≈ 0.93% < 2% ✗ 未触发
        alert = m.check("SH600519", entry_price=100.0,
                        current_price=106.0, high_since_entry=107.0)
        assert alert is None


class TestTrailingStopTriggered:
    """T3: 正常触发告警。"""

    def test_normal_trigger(self):
        m = _default_monitor()
        # 浮盈 = (110 - 100) / 100 = 10% ≥ 5% ✓
        # 回撤 = (115 - 110) / 115 ≈ 4.35% ≥ 2% ✓
        alert = m.check("SH600519", entry_price=100.0,
                        current_price=110.0, high_since_entry=115.0)
        assert alert is not None
        assert isinstance(alert, TrailingStopAlert)
        assert alert.code == "SH600519"
        assert alert.entry_price == 100.0
        assert alert.current_price == 110.0
        assert alert.high_since_entry == 115.0
        assert "触发卖出信号" in alert.trigger_reason
        # suggested_sell = max(110, 100*1.03) = max(110, 103) = 110
        assert alert.suggested_sell_price == 110.0


class TestTrailingStopMinProfitProtection:
    """T4: 最低保利润 — current 跌破 min_profit 时拉回。"""

    def test_min_profit_floor(self):
        m = _default_monitor()
        # entry=100, current=102, high=110
        # 浮盈 = 2% ... 等等，2% < 5%，不会激活
        # 需要让浮盈 ≥ 5% 但 current 接近 entry
        # 用更极端的配置
        cfg = TrailingStopConfig(
            activate_pct=0.05,
            trail_pct=0.02,
            min_profit_pct=0.04,  # 保底4%
        )
        monitor = TrailingStopMonitor(cfg)
        # entry=100, current=103 (浮盈3%), high=110
        # 浮盈3% < 5% → 不激活...
        # 需要重新设计：浮盈要≥activate，但current低于min_profit线
        # 这不可能同时满足：如果浮盈≥5%，current≥105，而min_profit=4%→104
        # 所以 current 一定 > min_profit 线。
        # 真正场景是：high很高触发了trail，但current回落到接近entry
        # 例如 entry=100, high=200, current=104
        # 浮盈 = 4% < 5% → 还是不激活
        # 
        # 实际上当浮盈≥activate时，current必然≥entry*(1+activate)
        # 而 min_profit_pct < activate_pct 是常见设置
        # 所以 min_profit 主要在 min_profit_pct > activate_pct 时有意义
        # 或者在 activate 之后价格继续下跌的场景（但check是单次快照）
        #
        # 合理场景：config中 min_profit_pct > activate_pct
        cfg2 = TrailingStopConfig(
            activate_pct=0.03,   # 3%就激活
            trail_pct=0.02,
            min_profit_pct=0.05, # 但要保5%利润
        )
        monitor2 = TrailingStopMonitor(cfg2)
        # entry=100, current=104 (浮盈4%≥3%✓), high=110
        # 回撤 = (110-104)/110 ≈ 5.45% ≥ 2% ✓ → 触发
        # suggested_sell = max(104, 100*1.05) = max(104, 105) = 105
        alert = monitor2.check("SZ000001", entry_price=100.0,
                               current_price=104.0, high_since_entry=110.0)
        assert alert is not None
        assert alert.suggested_sell_price == 105.0


class TestTrailingStopExactActivateBoundary:
    """T5: 恰好等于 activate_pct → 应激活。"""

    def test_exact_activate_pct(self):
        m = _default_monitor()
        # 浮盈 = (105 - 100) / 100 = 5.0% == activate_pct
        # 回撤 = (110 - 105) / 110 ≈ 4.55% ≥ 2% ✓
        alert = m.check("SH600001", entry_price=100.0,
                        current_price=105.0, high_since_entry=110.0)
        assert alert is not None
        assert alert.code == "SH600001"


class TestTrailingStopEntryZeroProtection:
    """T6: entry_price ≤ 0 → 防护返回 None。"""

    def test_entry_zero(self):
        m = _default_monitor()
        alert = m.check("SH600519", entry_price=0.0,
                        current_price=100.0, high_since_entry=100.0)
        assert alert is None

    def test_entry_negative(self):
        m = _default_monitor()
        alert = m.check("SH600519", entry_price=-10.0,
                        current_price=100.0, high_since_entry=100.0)
        assert alert is None


class TestTrailingStopDefaultConfig:
    """T7: 默认配置构造正确。"""

    def test_default_config_values(self):
        m = TrailingStopMonitor()
        assert m.config.activate_pct == 0.05
        assert m.config.trail_pct == 0.02
        assert m.config.min_profit_pct == 0.03


class TestTrailingStopExactTrailBoundary:
    """T8: 回撤恰好等于 trail_pct → 应触发。"""

    def test_exact_trail_pct(self):
        m = _default_monitor()
        # entry=100, current=106 (浮盈6%≥5%✓)
        # 需要回撤恰好=2%: (high-current)/high = 0.02
        # high - current = 0.02 * high → current = 0.98 * high
        # high = current / 0.98 = 106 / 0.98 ≈ 108.1632...
        high = 106.0 / 0.98
        alert = m.check("SH600519", entry_price=100.0,
                        current_price=106.0, high_since_entry=high)
        assert alert is not None
