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


@router.get("/outcome")
def outcome_metrics_view() -> dict:
    """系统自评：有效日终样本 / 结果 / 校准与调权闸门状态（只读）。

    与 ``/review`` 的页面统计不同，这里只认 **15:05 后的最终 eod** 并排除
    invalid；旧盘前/盘中 eod 仅在 ``diagnostics.legacy_preclose_eod`` 留档。
    不改权重、不改阈值、不给出买卖建议。
    """
    from kagent.live import outcome_metrics

    return outcome_metrics.build()
