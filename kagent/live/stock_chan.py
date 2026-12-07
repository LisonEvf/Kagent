"""缠论要素派生（分型 / 笔 / 中枢 / 背驰 / 买卖点）。

方法论来源：``.hermes/skills/finance/chan-theory-analysis``。

## 为什么自己算而这些不给 LLM

缠论的分型/中枢是**几何定义**（3 根 K 线的包含处理、3 段重叠），可以精确计算；
但"这个中枢是几级别的""当前笔是否结束"含主观成分。
所以这里只算**能算的部分**，并在事实表里标明 ``derived=True``，
prompt 里明确允许模型推翻派生结论（"以你的结构判断为准"）。

## 实现的简化（必须诚实标注）

完整缠论需要包含处理 → 分型 → 笔 → 线段 → 中枢 → 趋势，且级别递归。
本实现到**笔 + 中枢**为止，不做线段和级别递归——因为：

1. 日线 120 根做级别递归没有足够数据；
2. 线段划分在多义性上争议最大，交给 LLM 主观判断更合适。

所以输出里会给 ``chan_level`` 标注为 ``"daily_simplified"``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return default if v is None else float(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- 包含处理


@dataclass
class MergedBar:
    """合并后的 K 线（包含关系已处理，方向由前一根决定）。"""

    high: float
    low: float
    date: str = ""
    idx: int = 0           # 合并前最后一根的索引


def merge_bars(bars: list[dict[str, Any]]) -> list[MergedBar]:
    """K 线包含处理（缠论基础步骤）。

    规则：若当前 K 与前一根存在包含关系，按**前一根的趋势方向**取高/低：
    - 向上趋势：高取 max，低取 max（取高的那根）
    - 向下趋势：高取 min，低取 min（取低的那根）
    """
    if not bars:
        return []
    out: list[MergedBar] = []
    direction = 1  # 1=向上, -1=向下；初始假设向上
    for i, b in enumerate(bars):
        h, lo = _f(b.get("h")), _f(b.get("l"))
        d = str(b.get("d") or "")
        if h <= 0 or lo <= 0:
            continue
        if not out:
            out.append(MergedBar(h, lo, d, i))
            continue
        prev = out[-1]
        # 更新方向：新高→向上，新低→向下
        if h > prev.high and lo > prev.low:
            direction = 1
        elif h < prev.high and lo < prev.low:
            direction = -1
        # 包含关系
        contained = (h <= prev.high and lo >= prev.low) or (h >= prev.high and lo <= prev.low)
        if contained:
            if direction == 1:
                prev.high = max(prev.high, h)
                prev.low = max(prev.low, lo)
            else:
                prev.high = min(prev.high, h)
                prev.low = min(prev.low, lo)
            prev.date = d
            prev.idx = i
        else:
            out.append(MergedBar(h, lo, d, i))
    return out


# ---------------------------------------------------------------- 分型


@dataclass
class Fractal:
    """分型：顶分型或底分型。"""

    kind: str          # "top" | "bottom"
    price: float
    date: str
    idx: int           # 在 merged bars 里的索引


def find_fractals(merged: list[MergedBar]) -> list[Fractal]:
    """在合并后的 K 线上找顶/底分型（标准三根 K 线定义）。

    - 顶分型：中间 K 的最高价最高，且最低价也最高
    - 底分型：中间 K 的最低价最低，且最高价也最低
    """
    out: list[Fractal] = []
    for i in range(1, len(merged) - 1):
        a, b, c = merged[i - 1], merged[i], merged[i + 1]
        if b.high > a.high and b.high > c.high and b.low > a.low and b.low > c.low:
            out.append(Fractal("top", b.high, b.date, i))
        elif b.low < a.low and b.low < c.low and b.high < a.high and b.high < c.high:
            out.append(Fractal("bottom", b.low, b.date, i))
    return out


# ---------------------------------------------------------------- 笔


@dataclass
class Stroke:
    """一笔：相邻且类型相反的顶/底分型之间。"""

    start_kind: str
    start_price: float
    start_date: str
    end_kind: str
    end_price: float
    end_date: str

    @property
    def direction(self) -> str:
        return "up" if self.end_kind == "top" else "down"

    @property
    def amplitude_pct(self) -> float:
        if self.start_price <= 0:
            return 0.0
        return round((self.end_price - self.start_price) / self.start_price * 100, 2)

    def to_dict(self) -> dict[str, Any]:
        return {"direction": self.direction, "start": self.start_price,
                "end": self.end_price, "start_date": self.start_date,
                "end_date": self.end_date, "amp_pct": self.amplitude_pct}


def find_strokes(fractals: list[Fractal], min_gap: int = 4) -> list[Stroke]:
    """组装笔：相邻分型类型相反，且间隔满足最小 K 线数。

    ``min_gap`` 用合并后 K 线根数近似"至少 5 根 K 线"（合并后通常变少，故取 4）。
    """
    if len(fractals) < 2:
        return []
    picked: list[Fractal] = [fractals[0]]
    for f in fractals[1:]:
        last = picked[-1]
        if f.kind == last.kind:
            # 同类型：保留更极端的那个
            if (f.kind == "top" and f.price > last.price) or \
               (f.kind == "bottom" and f.price < last.price):
                picked[-1] = f
            continue
        if f.idx - last.idx < min_gap:
            continue
        picked.append(f)

    strokes = []
    for a, b in zip(picked, picked[1:]):
        strokes.append(Stroke(a.kind, a.price, a.date, b.kind, b.price, b.date))
    return strokes


# ---------------------------------------------------------------- 中枢


@dataclass
class Pivot:
    """中枢：至少 3 笔重叠的价格区间。"""

    high: float          # ZG = min(各笔高点)
    low: float           # ZD = max(各笔低点)
    start_date: str
    end_date: str
    strokes: int

    @property
    def width_pct(self) -> float:
        mid = (self.high + self.low) / 2
        return round((self.high - self.low) / mid * 100, 2) if mid else 0.0

    def position(self, price: float) -> str:
        """现价相对中枢的位置。"""
        if price > self.high:
            return "above"       # 中枢上方（买点/卖点区域）
        if price < self.low:
            return "below"
        return "inside"

    def to_dict(self) -> dict[str, Any]:
        return {"high": self.high, "low": self.low, "width_pct": self.width_pct,
                "start": self.start_date, "end": self.end_date, "strokes": self.strokes}


def find_pivots(strokes: list[Stroke]) -> list[Pivot]:
    """识别中枢：连续 3 笔的重叠区间。

    ZG = min(三段的高点)，ZD = max(三段的低点)；ZG > ZD 才算成立。
    """
    pivots: list[Pivot] = []
    i = 0
    while i + 2 < len(strokes):
        seg = strokes[i:i + 3]
        highs = [max(s.start_price, s.end_price) for s in seg]
        lows = [min(s.start_price, s.end_price) for s in seg]
        zg, zd = min(highs), max(lows)
        if zg > zd:
            pivots.append(Pivot(zg, zd, seg[0].start_date, seg[-1].end_date, 3))
            i += 3          # 简单推进；真实缠论需处理中枢延伸，这里不展开
        else:
            i += 1
    return pivots


# ---------------------------------------------------------------- MACD 与背驰


def _ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd(closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9
         ) -> tuple[list[float], list[float], list[float]]:
    """MACD(12,26,9) → (DIF, DEA, 柱)。无第三方依赖。"""
    if len(closes) < slow:
        return [], [], []
    ef, es = _ema(closes, fast), _ema(closes, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = _ema(dif, signal)
    hist = [(d - e) * 2 for d, e in zip(dif, dea)]
    return dif, dea, hist


def macd_area(hist: list[float], start: int, end: int, positive: bool) -> float:
    """区间内 MACD 柱的绝对面积（背驰判断用）。"""
    seg = hist[max(0, start):max(0, end)]
    pick = [abs(x) for x in seg if (x > 0) == positive]
    return round(sum(pick), 4)


@dataclass
class Divergence:
    """背驰判断结果。"""

    kind: str            # "top" | "bottom" | "none"
    prev_area: float
    cur_area: float
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "prev_area": self.prev_area,
                "cur_area": self.cur_area, "note": self.note}


def detect_divergence(strokes: list[Stroke], hist: list[float],
                      closes: list[float]) -> Divergence:
    """用 MACD 面积比较判断末段是否背驰。

    缠论定义：背驰 = 本段力度小于前一段同向力度。
    这里用"相邻同向笔的 MACD 面积"近似——**这是简化口径**，
    真实背驰还需要级别确认，所以在 note 里写明。
    """
    ups = [(i, s) for i, s in enumerate(strokes) if s.direction == "up"]
    downs = [(i, s) for i, s in enumerate(strokes) if s.direction == "down"]

    def area_of(idx: int, up: bool) -> float:
        start, end = idx, min(len(hist), idx + 20)
        return macd_area(hist, start, end, positive=up)

    if len(ups) >= 2 and ups[-1][0] == len(strokes) - 1:
        prev_a, cur_a = area_of(ups[-2][0], True), area_of(ups[-1][0], True)
        if prev_a > 0 and cur_a < prev_a * 0.8:
            return Divergence("top", prev_a, cur_a,
                              "上涨段 MACD 面积萎缩（简化口径，未做级别确认）")
    if len(downs) >= 2 and downs[-1][0] == len(strokes) - 1:
        prev_a, cur_a = area_of(downs[-2][0], False), area_of(downs[-1][0], False)
        if prev_a > 0 and cur_a < prev_a * 0.8:
            return Divergence("bottom", prev_a, cur_a,
                              "下跌段 MACD 面积萎缩（简化口径，未做级别确认）")
    return Divergence("none", 0.0, 0.0, "相邻同向笔力度未见明显萎缩")


# ---------------------------------------------------------------- 买卖点


def locate_buy_sell_point(strokes: list[Stroke], pivots: list[Pivot],
                          close: float, div: Divergence) -> str:
    """给出当前买卖点的**简化**定位（三类买卖点）。

    返回 ``"B1"/"B2"/"B3"/"S1"/"S2"/"S3"/"none"``。
    这只是几何近似，**最终判断交给 LLM**（prompt 明确说明）。
    """
    if not strokes:
        return "none"
    last = strokes[-1]
    pivot = pivots[-1] if pivots else None

    # 一类：趋势末段背驰
    if div.kind == "bottom" and last.direction == "down":
        return "B1"
    if div.kind == "top" and last.direction == "up":
        return "S1"

    if pivot is None:
        return "none"
    pos = pivot.position(close)
    # 三类：回调不进中枢（趋势延续）
    if pos == "above" and last.direction == "up":
        return "B3"
    if pos == "below" and last.direction == "down":
        return "S3"
    # 二类：回调不破前低
    downs = [s for s in strokes if s.direction == "down"]
    if len(downs) >= 2 and close > downs[-1].end_price >= downs[-2].end_price:
        return "B2"
    return "none"


# ---------------------------------------------------------------- 汇总


@dataclass
class ChanResult:
    """一次缠论要素提取的全部结果。"""

    merged_bars: int = 0
    fractals: int = 0
    last_fractal: str = ""
    strokes: list[Stroke] = field(default_factory=list)
    pivots: list[Pivot] = field(default_factory=list)
    divergence: Divergence = field(default_factory=lambda: Divergence("none", 0, 0))
    point: str = "none"
    trend: str = "盘整"
    level: str = "daily_simplified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "merged_bars": self.merged_bars,
            "fractals": self.fractals,
            "last_fractal": self.last_fractal,
            "strokes": [s.to_dict() for s in self.strokes[-6:]],
            "pivots": [p.to_dict() for p in self.pivots[-3:]],
            "divergence": self.divergence.to_dict(),
            "point": self.point,
            "trend": self.trend,
            "level": self.level,
        }


def analyze_chan(bars: list[dict[str, Any]]) -> ChanResult:
    """对日 K 做缠论要素提取。``bars`` 为 ``[{d,o,h,l,c,v}, ...]`` 升序。"""
    if not bars:
        return ChanResult()
    merged = merge_bars(bars)
    fractals = find_fractals(merged)
    strokes = find_strokes(fractals)
    pivots = find_pivots(strokes)
    closes = [_f(b.get("c")) for b in bars]
    _, _, hist = macd(closes)
    div = detect_divergence(strokes, hist, closes)
    close = closes[-1] if closes else 0.0
    point = locate_buy_sell_point(strokes, pivots, close, div)

    # 趋势：连续 2 个中枢同向排列 = 趋势，否则盘整
    trend = "盘整"
    if len(pivots) >= 2:
        if pivots[-1].low > pivots[-2].high:
            trend = "上涨趋势"
        elif pivots[-1].high < pivots[-2].low:
            trend = "下跌趋势"
    elif strokes:
        ups = sum(1 for s in strokes[-3:] if s.direction == "up")
        if ups >= 2:
            trend = "上涨（未成中枢）"
        elif ups == 0:
            trend = "下跌（未成中枢）"

    return ChanResult(
        merged_bars=len(merged),
        fractals=len(fractals),
        last_fractal=(fractals[-1].kind if fractals else ""),
        strokes=strokes,
        pivots=pivots,
        divergence=div,
        point=point,
        trend=trend,
    )


# 买卖点的中文说明（供事实表使用）
POINT_LABEL = {
    "B1": "一类买点（下跌段背驰）",
    "B2": "二类买点（回调不破前低）",
    "B3": "三类买点（回调不进中枢）",
    "S1": "一类卖点（上涨段背驰）",
    "S2": "二类卖点（反弹不破前高）",
    "S3": "三类卖点（反弹不回中枢）",
    "none": "无明确买卖点（盘整/看不出来）",
}

__all__ = [
    "POINT_LABEL",
    "ChanResult",
    "Divergence",
    "Fractal",
    "MergedBar",
    "Pivot",
    "Stroke",
    "analyze_chan",
    "detect_divergence",
    "find_fractals",
    "find_pivots",
    "find_strokes",
    "locate_buy_sell_point",
    "macd",
    "merge_bars",
]