"""Area 8 §8.3.2：动态移动止损 / 盈利保护。

浮盈达到阈值后激活跟踪止损，从最高价回撤触发告警。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class TrailingStopConfig(BaseModel):
    activate_pct: float = 0.05   # 浮盈≥5%激活
    trail_pct: float = 0.02      # 从最高价回撤2%触发
    min_profit_pct: float = 0.03  # 最低保利润3%


class TrailingStopAlert(BaseModel):
    code: str
    entry_price: float
    current_price: float
    high_since_entry: float
    trigger_reason: str          # 自然语言触发原因
    suggested_sell_price: float  # 建议卖出价（保证≥min_profit）


class TrailingStopMonitor:
    """动态移动止损监控器。

    Usage::

        monitor = TrailingStopMonitor()
        alert = monitor.check("SH600519", entry_price=1800.0,
                              current_price=1870.0, high_since_entry=1920.0)
        if alert:
            print(alert.trigger_reason)
    """

    def __init__(self, config: TrailingStopConfig | None = None) -> None:
        self.config = config or TrailingStopConfig()

    def check(
        self,
        code: str,
        entry_price: float,
        current_price: float,
        high_since_entry: float,
    ) -> TrailingStopAlert | None:
        """检查是否触发移动止损。

        逻辑：
        1. entry_price ≤ 0 → 防护，返回 None
        2. 计算当前浮盈 = (current - entry) / entry
        3. 浮盈 < activate_pct → 未激活，返回 None
        4. 计算从最高价回撤 = (high - current) / high
        5. 回撤 < trail_pct → 未触发，返回 None
        6. 触发：suggested_sell_price = max(current, entry * (1 + min_profit_pct))
        7. 返回 TrailingStopAlert

        Parameters
        ----------
        code : str
            股票代码。
        entry_price : float
            买入价。
        current_price : float
            当前价。
        high_since_entry : float
            买入以来最高价。

        Returns
        -------
        TrailingStopAlert | None
            触发时返回告警对象，否则 None。
        """
        cfg = self.config

        # ── 防护：entry_price 无效 ──────────────────────────
        if entry_price <= 0:
            return None

        # ── Step 1: 浮盈计算 ────────────────────────────────
        profit_pct = (current_price - entry_price) / entry_price

        # ── Step 2: 激活判定 ────────────────────────────────
        if profit_pct < cfg.activate_pct:
            return None

        # ── Step 3: 回撤计算 ────────────────────────────────
        # high_since_entry 应 ≥ current_price；若异常则视为无回撤
        if high_since_entry <= 0:
            return None

        drawdown = (high_since_entry - current_price) / high_since_entry

        # ── Step 4: 触发判定 ────────────────────────────────
        if drawdown < cfg.trail_pct:
            return None

        # ── Step 5: 计算建议卖出价 ──────────────────────────
        min_sell = entry_price * (1.0 + cfg.min_profit_pct)
        suggested_sell = max(current_price, min_sell)

        # ── Step 6: 构造告警 ────────────────────────────────
        reason = (
            f"浮盈{profit_pct:.1%}已激活跟踪止损(阈值{cfg.activate_pct:.1%})；"
            f"从最高价{high_since_entry:.2f}回撤{drawdown:.1%}"
            f"(阈值{cfg.trail_pct:.1%})，触发卖出信号"
        )

        return TrailingStopAlert(
            code=code,
            entry_price=entry_price,
            current_price=current_price,
            high_since_entry=high_since_entry,
            trigger_reason=reason,
            suggested_sell_price=suggested_sell,
        )
