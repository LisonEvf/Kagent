"""Area 8 §8.3.3：竞价趋势分析器。

分析 9:15-9:25 竞价阶段的价格走势和匹配量变化，
区分有效高开和虚假高开。纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class AuctionSnapshot(BaseModel):
    """单个时间点的竞价快照。"""

    time: str  # HH:MM:SS
    price: float  # 当前匹配价
    match_volume: int  # 匹配量（手）
    cancel_volume: int = 0  # 撤单量（手）


class AuctionTrend(BaseModel):
    """竞价趋势分析结果。"""

    code: str
    price_slope: float = Field(description="9:20→9:25 价格斜率（正=走高，负=走低）")
    volume_trend: float = Field(description="匹配量变化率（末/初 - 1）")
    cancel_ratio: float = Field(description="9:15-9:20 撤单比")
    effective_high_open: bool = Field(description="有效高开")
    summary: str = Field(description="自然语言摘要")


# ── 内部常量 ────────────────────────────────────────────────
_CANCEL_CUTOFF = "09:20:00"  # 可撤 / 不可撤分界点


def _parse_time(t: str) -> tuple[int, int, int]:
    """将 HH:MM:SS 解析为 (h, m, s) 元组以便比较。"""
    parts = t.split(":")
    return int(parts[0]), int(parts[1]), int(parts[2])


def analyze_auction_trend(code: str, snapshots: list[AuctionSnapshot]) -> AuctionTrend:
    """分析竞价趋势，区分有效高开与虚假高开。

    关键逻辑：
    - 将快照按时间排序
    - 分两阶段：可撤(9:15-9:20) 和 不可撤(9:20-9:25)
    - price_slope: 不可撤阶段的价格线性回归斜率（简化为 (last-first)/first）
    - volume_trend: 不可撤阶段匹配量变化率
    - cancel_ratio: 可撤阶段撤单量/(撤单量+匹配量)
    - effective_high_open: price_slope > 0 AND volume_trend > 0 AND cancel_ratio < 0.5
    - summary: 根据以上指标生成自然语言描述

    边界：快照不足时返回中性结果（slope=0, effective=False）。
    """
    # ── 排序 ────────────────────────────────────────────────
    sorted_snaps = sorted(snapshots, key=lambda s: _parse_time(s.time))

    # ── 分阶段 ──────────────────────────────────────────────
    cancellable: list[AuctionSnapshot] = []   # 9:15-9:20（不含 9:20）
    non_cancellable: list[AuctionSnapshot] = []  # 9:20-9:25

    for snap in sorted_snaps:
        if snap.time < _CANCEL_CUTOFF:
            cancellable.append(snap)
        else:
            non_cancellable.append(snap)

    # ── 默认中性结果 ────────────────────────────────────────
    if len(non_cancellable) < 2:
        # 不可撤阶段数据不足 → 无法判断趋势
        cancel_total_match = sum(s.match_volume for s in cancellable)
        cancel_total_cancel = sum(s.cancel_volume for s in cancellable)
        denom = cancel_total_match + cancel_total_cancel
        cr = cancel_total_cancel / denom if denom > 0 else 0.0
        return AuctionTrend(
            code=code,
            price_slope=0.0,
            volume_trend=0.0,
            cancel_ratio=round(cr, 4),
            effective_high_open=False,
            summary="竞价快照不足，无法判断趋势",
        )

    # ── price_slope（不可撤阶段）────────────────────────────
    first_price = non_cancellable[0].price
    last_price = non_cancellable[-1].price
    if first_price != 0:
        price_slope = (last_price - first_price) / first_price
    else:
        price_slope = 0.0

    # ── volume_trend（不可撤阶段）───────────────────────────
    first_vol = non_cancellable[0].match_volume
    last_vol = non_cancellable[-1].match_volume
    if first_vol > 0:
        volume_trend = last_vol / first_vol - 1.0
    else:
        volume_trend = 0.0

    # ── cancel_ratio（可撤阶段）─────────────────────────────
    total_match = sum(s.match_volume for s in cancellable)
    total_cancel = sum(s.cancel_volume for s in cancellable)
    denom = total_match + total_cancel
    cancel_ratio = total_cancel / denom if denom > 0 else 0.0

    # ── 有效高开判定 ────────────────────────────────────────
    effective = price_slope > 0 and volume_trend > 0 and cancel_ratio < 0.5

    # ── 自然语言摘要 ────────────────────────────────────────
    summary = _build_summary(price_slope, volume_trend, cancel_ratio, effective)

    return AuctionTrend(
        code=code,
        price_slope=round(price_slope, 6),
        volume_trend=round(volume_trend, 4),
        cancel_ratio=round(cancel_ratio, 4),
        effective_high_open=effective,
        summary=summary,
    )


def _build_summary(
    price_slope: float,
    volume_trend: float,
    cancel_ratio: float,
    effective: bool,
) -> str:
    """根据指标生成中文摘要。"""
    if effective:
        return (
            f"有效高开：不可撤阶段价格上行{slope_pct(price_slope)}，"
            f"匹配量增长{vol_pct(volume_trend)}，"
            f"可撤阶段撤单比{cancel_ratio:.1%}较低，资金真实进场"
        )

    parts: list[str] = []
    if price_slope <= 0:
        parts.append(f"不可撤阶段价格下行{slope_pct(price_slope)}")
    if volume_trend <= 0:
        parts.append(f"匹配量萎缩{vol_pct(volume_trend)}")
    if cancel_ratio >= 0.5:
        parts.append(f"可撤阶段撤单比高达{cancel_ratio:.1%}")

    if not parts:
        # price_slope > 0 & volume_trend > 0 but cancel_ratio >= 0.5
        parts.append(f"虽价格上行且放量，但撤单比{cancel_ratio:.1%}偏高")

    return "虚假高开：" + "；".join(parts)


def slope_pct(v: float) -> str:
    """格式化斜率为百分比字符串。"""
    return f"{v:+.2%}"


def vol_pct(v: float) -> str:
    """格式化量变化率为百分比字符串。"""
    return f"{v:+.1%}"
