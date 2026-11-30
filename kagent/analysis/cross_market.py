"""Area 10 §10.3.3：跨市场联动监控。

监控 A/H 溢价、期指基差、隔夜美股相关性。
仅做宏观背景参考，不触发交易信号。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class CrossMarketSignal(BaseModel):
    """跨市场联动信号。"""

    ah_premium: float = 0.0          # A/H 溢价指数(%)
    futures_basis: float = 0.0       # 期指基差(点)
    futures_basis_pct: float = 0.0   # 期指基差率(%)
    us_overnight_change: float = 0.0  # 隔夜美股涨跌(%)
    signal: str = ""                 # 自然语言信号描述
    risk_level: str = "normal"       # normal/caution/warning


def analyze_cross_market(
    ah_premium: float | None = None,
    futures_price: float | None = None,
    spot_price: float | None = None,
    us_index_change: float | None = None,
) -> CrossMarketSignal:
    """分析跨市场联动信号。

    逻辑：
    1. ah_premium: 直接使用输入值（由外部数据源提供）
    2. futures_basis = futures_price - spot_price（任一缺失则0）
    3. futures_basis_pct = basis / spot_price * 100
    4. signal 生成规则：
       - 基差率 < -2% → "期指深度贴水，市场悲观预期"
       - 基差率 > 2% → "期指升水，市场预期乐观"
       - AH溢价 > 40% → "A股相对H股显著高估"
       - 隔夜美股跌>2% → "外围利空，注意开盘冲击"
       - 多个信号叠加时拼接
    5. risk_level:
       - 有warning级信号 → "warning"
       - 有caution级信号 → "caution"
       - 否则 → "normal"
    6. 全部None输入返回零值+normal
    """
    result = CrossMarketSignal()

    # 1. AH 溢价
    if ah_premium is not None:
        result.ah_premium = ah_premium

    # 2. 期指基差
    if futures_price is not None and spot_price is not None:
        result.futures_basis = futures_price - spot_price
        if spot_price != 0:
            result.futures_basis_pct = (result.futures_basis / spot_price) * 100
        else:
            result.futures_basis_pct = 0.0

    # 3. 隔夜美股
    if us_index_change is not None:
        result.us_overnight_change = us_index_change

    # 4. 信号生成 & risk_level 判定
    signals: list[str] = []
    has_warning = False
    has_caution = False

    # 基差率 < -2% → warning
    if result.futures_basis_pct < -2.0:
        signals.append("期指深度贴水，市场悲观预期")
        has_warning = True

    # 基差率 > 2% → caution
    if result.futures_basis_pct > 2.0:
        signals.append("期指升水，市场预期乐观")
        has_caution = True

    # AH溢价 > 40% → caution
    if result.ah_premium > 40.0:
        signals.append("A股相对H股显著高估")
        has_caution = True

    # 隔夜美股跌 > 2% → warning
    if result.us_overnight_change < -2.0:
        signals.append("外围利空，注意开盘冲击")
        has_warning = True

    result.signal = "；".join(signals)

    # 5. risk_level
    if has_warning:
        result.risk_level = "warning"
    elif has_caution:
        result.risk_level = "caution"
    else:
        result.risk_level = "normal"

    return result
