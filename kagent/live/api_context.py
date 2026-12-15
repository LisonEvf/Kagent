"""自持上下文接口（D15-20）。

只读：``GET /api/v2/context/brief`` → 市场级（情绪 + 经验）；
``GET /api/v2/context/brief?code=300666`` → 该票的情绪 / 规则概率 / 分时强弱 /
多日博弈 / 经验。**不预测、不给买卖**；`probability.p_bull` 未校准。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/v2/context", tags=["self-context"])


@router.get("/brief")
def context_brief(code: str = Query(default="", description="股票代码；空=市场级")) -> dict:
    from kagent.live import self_context

    if code:
        return self_context.build_stock_context(code)
    return self_context.build_market_context()
