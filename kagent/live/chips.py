"""筹码分布（成本分布）派生计算。

输入：日线序列（含高/低/收/成交额/成交量/换手率）。
方法：换手衰减 + 三角核分布（业界通用的「筹码峰」近似）——
- 每个交易日新增筹码 = 当日换手率（占流通盘比例，clamp 到 0.5%~60%）；
- 新增筹码在 [low, high] 区间内按以均价为峰的三角核分配；
- 历史筹码按 (1 - 换手率) 衰减，模拟旧筹码被换手替换；
- 输出价格分箱权重、平均成本、获利盘比例、90% 成本区间。

全部为**派生数据**（derived=True），不得标为原始行情。方法在 method 字段白盒披露。
"""

from __future__ import annotations

from typing import Any, Iterable


def _avg_price(bar: dict) -> float:
    """当日均价：优先成交额/成交量，退化到 (h+l+c)/3。

    注意 opentdx 不同接口的 ``vol`` 单位不一致（board_members 为「手」，
    kline 为「股」），因此同时按两种口径试算，取更接近 K 线中值的那个。
    """
    amount = float(bar.get("amt") or bar.get("amount") or 0.0)
    vol = float(bar.get("v") or bar.get("vol") or 0.0)
    high = float(bar.get("h") or bar.get("high") or 0.0)
    low = float(bar.get("l") or bar.get("low") or 0.0)
    close = float(bar.get("c") or bar.get("close") or 0.0)
    mid = (high + low + close) / 3.0 if (high or low or close) else 0.0
    if amount > 0 and vol > 0:
        for denom in (vol, vol * 100.0):
            p = amount / denom
            if mid <= 0:
                return p
            if mid * 0.4 <= p <= mid * 2.5:
                return p
    return mid


def _turnover_rate(bar: dict) -> float:
    """换手率（0~1）。缺失时用 2% 兜底并在调用方标记 quality。"""
    raw = bar.get("turnover")
    if raw is None:
        return 0.02
    try:
        rate = float(raw) / 100.0  # opentdx turnover 为百分数
    except (TypeError, ValueError):
        return 0.02
    if rate <= 0:
        return 0.0
    return max(0.005, min(0.60, rate))


def chip_distribution(
    bars: Iterable[dict],
    bins: int = 56,
    window: int = 120,
) -> dict[str, Any]:
    """计算筹码分布。

    ``bars`` 为升序日线（旧→新），字段兼容 ``h/l/c/v/amt/turnover`` 与
    ``high/low/close/vol/amount/turnover`` 两套命名。
    """
    rows = list(bars)[-window:]
    rows = [
        r for r in rows
        if float(r.get("h") or r.get("high") or 0) > 0
        and float(r.get("l") or r.get("low") or 0) > 0
    ]
    if not rows:
        return {
            "bins": [], "avg_cost": 0.0, "profit_ratio": 0.0,
            "range90": [0.0, 0.0], "peak": 0.0, "method": "no-data", "derived": True,
        }

    lo = min(float(r.get("l") or r.get("low")) for r in rows)
    hi = max(float(r.get("h") or r.get("high")) for r in rows)
    if hi <= lo:
        hi = lo * 1.001 + 0.01

    # 价格分箱中心
    step = (hi - lo) / bins
    centers = [lo + step * (i + 0.5) for i in range(bins)]
    weights = [0.0] * bins

    for bar in rows:
        h = float(bar.get("h") or bar.get("high"))
        l = float(bar.get("l") or bar.get("low"))
        if h <= l:
            h = l * 1.001 + 0.001
        avg = _avg_price(bar)
        rate = _turnover_rate(bar)
        if rate <= 0:
            continue
        # 旧筹码按换手衰减（新筹码按比例注入，总权重恒为 1）
        decay = 1.0 - rate
        for i in range(bins):
            weights[i] *= decay

        # 三角核：峰值在均价，两端在 l/h
        span = h - l
        total = 0.0
        add = [0.0] * bins
        for i, c in enumerate(centers):
            if c < l or c > h:
                continue
            d = abs(c - avg) / (span / 2.0) if span > 0 else 0.0
            w = max(0.0, 1.0 - d)
            if w > 0:
                add[i] = w
                total += w
        if total <= 0:
            # 均价不在箱内（极端行情）：整段均匀落盘
            for i, c in enumerate(centers):
                if l <= c <= h:
                    add[i] = 1.0
                    total += 1.0
        if total <= 0:
            continue
        for i in range(bins):
            if add[i]:
                weights[i] += rate * add[i] / total

    s = sum(weights)
    if s <= 0:
        return {
            "bins": [], "avg_cost": 0.0, "profit_ratio": 0.0,
            "range90": [0.0, 0.0], "peak": 0.0, "method": "degenerate", "derived": True,
        }
    weights = [w / s for w in weights]

    last_close = float(rows[-1].get("c") or rows[-1].get("close") or 0.0)
    avg_cost = sum(c * w for c, w in zip(centers, weights))
    profit = sum(w for c, w in zip(centers, weights) if c <= last_close)

    # 90% 成本区间（按价格从低到高累积）
    acc = 0.0
    p05 = centers[0]
    p95 = centers[-1]
    got05 = False
    for c, w in zip(centers, weights):
        acc += w
        if not got05 and acc >= 0.05:
            p05 = c
            got05 = True
        if acc >= 0.95:
            p95 = c
            break

    peak = centers[max(range(bins), key=lambda i: weights[i])]
    out_bins = [
        {
            "price": round(c, 2),
            "weight": round(w, 5),
            "profit": c <= last_close,
        }
        for c, w in zip(centers, weights)
    ]
    return {
        "bins": out_bins,
        "avg_cost": round(avg_cost, 2),
        "profit_ratio": round(profit, 4),
        "range90": [round(p05, 2), round(p95, 2)],
        "peak": round(peak, 2),
        "last_close": round(last_close, 2),
        "bars_used": len(rows),
        "method": "换手衰减 + 三角核（120 日窗口，56 价格箱）",
        "derived": True,
    }
