"""Area 9 §9.3.2：逐笔大单检测。

从逐笔成交中拆分大单/小单，识别主力行为。
注意：只做交叉验证，不作为触发条件（铁律）。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class LargeOrderSignal(BaseModel):
    code: str
    net_large_buy: float = 0.0       # 大单净买入额（元）
    large_buy_ratio: float = 0.0     # 大单买入占总买入比
    retail_sell_ratio: float = 0.0   # 散户卖出占总卖出比
    divergence: bool = False         # 大单买+散户卖 → 主力吸筹信号
    total_volume: float = 0.0        # 总成交额
    sample_count: int = 0            # 样本笔数


def detect_large_orders(
    code: str,
    transactions: list[dict],
    threshold: float = 500_000.0,
) -> LargeOrderSignal:
    """逐笔成交按金额阈值拆分大单/小单。

    transactions 每项含：
      - price: float
      - volume: int (手)
      - amount: float (元) = price * volume * 100
      - direction: str ("buy" / "sell")

    逻辑：
    1. 按 threshold 拆分：amount >= threshold → 大单，否则 → 小单(散户)
    2. 分别统计大单买入/卖出总额、散户买入/卖出总额
    3. net_large_buy = 大单买入 - 大单卖出
    4. large_buy_ratio = 大单买入 / (大单买入 + 散户买入)，分母为0时=0
    5. retail_sell_ratio = 散户卖出 / (大单卖出 + 散户卖出)，分母为0时=0
    6. divergence = net_large_buy > 0 AND 散户净卖出 > 0
    7. 空transactions返回零值信号

    铁律：本函数只做数据描述，不做任何交易决策建议。
    """
    if not transactions:
        return LargeOrderSignal(code=code)

    large_buy = 0.0
    large_sell = 0.0
    retail_buy = 0.0
    retail_sell = 0.0
    total_amount = 0.0

    for tx in transactions:
        amount = tx.get("amount", 0.0)
        direction = tx.get("direction", "")
        total_amount += amount

        if amount >= threshold:
            # 大单
            if direction == "buy":
                large_buy += amount
            elif direction == "sell":
                large_sell += amount
        else:
            # 散户/小单
            if direction == "buy":
                retail_buy += amount
            elif direction == "sell":
                retail_sell += amount

    net_large_buy = large_buy - large_sell

    # 大单买入占总买入比
    total_buy = large_buy + retail_buy
    large_buy_ratio = (large_buy / total_buy) if total_buy > 0 else 0.0

    # 散户卖出占总卖出比
    total_sell = large_sell + retail_sell
    retail_sell_ratio = (retail_sell / total_sell) if total_sell > 0 else 0.0

    # 散户净卖出 = 散户卖出 - 散户买入
    net_retail_sell = retail_sell - retail_buy

    # divergence: 大单净买入 > 0 且 散户净卖出 > 0
    divergence = (net_large_buy > 0) and (net_retail_sell > 0)

    return LargeOrderSignal(
        code=code,
        net_large_buy=round(net_large_buy, 2),
        large_buy_ratio=round(large_buy_ratio, 4),
        retail_sell_ratio=round(retail_sell_ratio, 4),
        divergence=divergence,
        total_volume=round(total_amount, 2),
        sample_count=len(transactions),
    )
