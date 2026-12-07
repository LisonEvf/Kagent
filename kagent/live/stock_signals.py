"""强势信号识别（十全十美 10 信号、五种不能碰的手板、形态定性）。

方法论来源：
- ``.hermes/skills/finance/ten-perfect-signals-screener``：10 个信号的量化定义
- ``.hermes/skills/finance/yanchixia-short-term``：五种不能碰的手板、弱转强五形态

## 为什么这些要算而不让 LLM 自己数

信号的触发条件都是**可判定的数值关系**（连阳数、量比、缺口幅度）。
让模型自己数 7 连阳既不可靠也无法复核；算出来再交给它**解释与权衡**
（"7 连阳出现在底部是强，出现在高位可能见顶"——这句判断留给模型）。

## 输出约定

每个信号带 ``name`` / ``detail`` / ``bullish``（是否偏多），
外加一句 ``caveat`` 提示**同一信号在不同位置含义相反**——
这正是需要主观判断的地方。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return default if v is None else float(v)
    except (TypeError, ValueError):
        return default


@dataclass
class SignalHit:
    """一个被触发的信号。"""

    key: str
    name: str
    detail: str
    bullish: bool = True
    caveat: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "detail": self.detail,
                "bullish": self.bullish, "caveat": self.caveat}


def _ma(closes: list[float], n: int, i: int = -1) -> float | None:
    """第 i 根处的 n 日均线（i 为负索引）。"""
    end = len(closes) + i + 1
    if end < n:
        return None
    seg = closes[end - n:end]
    return sum(seg) / n


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = sum(values) / len(values)
    return (sum((v - m) ** 2 for v in values) / len(values)) ** 0.5


def detect_signals(bars: list[dict[str, Any]]) -> list[SignalHit]:
    """检测十全十美信号（只返回命中的）。"""
    if len(bars) < 21:
        return []
    closes = [_f(b.get("c")) for b in bars]
    opens = [_f(b.get("o")) for b in bars]
    highs = [_f(b.get("h")) for b in bars]
    lows = [_f(b.get("l")) for b in bars]
    vols = [_f(b.get("v")) for b in bars]
    hits: list[SignalHit] = []

    last_c, last_o = closes[-1], opens[-1]

    # 1. 底部放量突破：近20日低位区 + 量比>1.8 + 收阳 + 站上 MA5
    lo20 = min(lows[-20:])
    avg5v = sum(vols[-6:-1]) / 5 if len(vols) >= 6 else 0
    vr = vols[-1] / avg5v if avg5v else 0.0
    ma5 = _ma(closes, 5)
    if lo20 and last_c < lo20 * 1.12 and vr > 1.8 and last_c > last_o and ma5 and last_c > ma5:
        hits.append(SignalHit("bottom_breakout", "底部放量突破",
                              f"处于近20日低位区，量比 {vr:.2f}，收阳站上 MA5",
                              caveat="低位放量才是真启动；若已在相对高位则可能是放量出货"))

    # 2. 布林破底：最低触及下轨但收盘回到下轨之上
    ma20 = _ma(closes, 20)
    if ma20:
        std20 = _std(closes[-20:])
        lower = ma20 - 2 * std20
        if lows[-1] < lower and last_c > lower:
            hits.append(SignalHit("boll_reclaim", "布林破底回收",
                                  "当日最低跌破布林下轨但收盘收回", caveat="超跌反弹信号，需确认不是下跌加速"))

    # 3. 低量运行趋势不停：5日均量 < 10日均量*0.7 但价格高于 5 日前
    if len(vols) >= 10 and sum(vols[-5:]) / 5 < (sum(vols[-10:]) / 10) * 0.7 and last_c > closes[-6]:
        hits.append(SignalHit("quiet_uptrend", "低量运行趋势不停",
                              "缩量但价格仍高于 5 日前（抛压枯竭）", caveat="缩量上行也可能只是无人接盘"))

    # 4. 缺口不补：近5日跳空高开>1% 且缺口未回补
    for i in range(len(bars) - 5, len(bars)):
        if i <= 0:
            continue
        gap = (opens[i] - closes[i - 1]) / closes[i - 1] * 100 if closes[i - 1] else 0
        if gap > 1.0 and min(lows[i:]) > closes[i - 1]:
            hits.append(SignalHit("gap_hold", "缺口不补",
                                  f"{bars[i].get('d')} 跳空 {gap:.1f}% 且未回补", caveat="覆盖面广，需与位置结合"))
            break

    # 5. 连阴梯量反包：3连阴以上 + 量阶梯递减，今日放量阳线
    if len(bars) >= 5:
        downs = [i for i in range(-4, -1) if closes[i] < opens[i]]
        if len(downs) == 3:
            decreasing = vols[-4] > vols[-3] > vols[-2]
            if decreasing and last_c > last_o and vols[-1] > vols[-2] * 1.2:
                hits.append(SignalHit("yin_reversal", "连阴梯量反包",
                                      "三连阴逐日缩量后今日放量反包", caveat="需站稳次日才算确认"))

    # 6. 青龙戏水：DIF 近15日内从水下上穿 0 轴后回调仍在 0 轴附近，MACD 柱翻红
    from kagent.live.stock_chan import macd as _macd

    dif, dea, hist = _macd(closes)
    if dif and len(dif) >= 15:
        crossed = any(dif[i - 1] < 0 <= dif[i] for i in range(len(dif) - 15, len(dif)))
        if crossed and abs(dif[-1]) <= 2 and hist[-1] > 0 and hist[-2] <= 0:
            hits.append(SignalHit("green_dragon", "青龙戏水",
                                  "DIF 上穿 0 轴后回调至 0 轴附近，MACD 柱翻红"))

    # 7. 七阳上阵：至少 7 连阳
    streak = 0
    for i in range(len(bars) - 1, -1, -1):
        if closes[i] > opens[i]:
            streak += 1
        else:
            break
    if streak >= 7:
        hits.append(SignalHit("seven_up", f"{streak} 连阳",
                              f"连续 {streak} 根阳线", caveat="底部连阳=强；高位连阳可能见顶"))

    # 8. 重锤落地：连跌后跳空低开>1%，随后回补缺口
    if len(bars) >= 6:
        gap_down = (opens[-2] - closes[-3]) / closes[-3] * 100 if closes[-3] else 0
        if gap_down < -1.0 and last_c > closes[-3]:
            hits.append(SignalHit("hammer_land", "重锤落地",
                                  "跳空低开后回补缺口（抛压出清）"))

    # 9. 阳穿多线：前一日收盘在 MA5/10/20 下方，今日阳线穿透至少 2 条
    if len(closes) >= 21:
        m5, m10, m20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
        prev5, prev10, prev20 = _ma(closes, 5, -2), _ma(closes, 10, -2), _ma(closes, 20, -2)
        if all(v is not None for v in (m5, m10, m20, prev5, prev10, prev20)):
            below_before = sum(1 for p in (prev5, prev10, prev20) if closes[-2] < p)
            above_now = sum(1 for p in (m5, m10, m20) if last_c > p)
            if below_before >= 2 and above_now >= 2 and last_c > last_o:
                hits.append(SignalHit("cross_ma", "阳穿多线",
                                      f"前日收盘低于 {below_before} 条均线，今日阳线穿透 {above_now} 条"))

    # 10. 巨阳入海：连跌后大幅低开，收实体占比>60% 的大阳线
    if len(bars) >= 5 and all(closes[i] < closes[i - 1] for i in range(-4, -1)):
        rng = highs[-1] - lows[-1]
        body = abs(last_c - last_o) / rng if rng > 0 else 0
        if opens[-1] < closes[-2] * 0.99 and last_c > last_o and body > 0.6:
            hits.append(SignalHit("big_yang", "巨阳入海",
                                  f"低开后收实体占比 {body:.0%} 的大阳线（主力自救）"))

    return hits


@dataclass
class BoardWarning:
    """五种不能碰的手板（yanchixia）。"""

    key: str
    name: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "reason": self.reason}


def detect_bad_boards(stock: dict[str, Any]) -> list[BoardWarning]:
    """识别"五种不能碰的手板"中当前可判定的几种。

    原文五种：午后急拉板 / 尾盘偷袭板 / 小微盘反复烂板 / 高位巨量板 / V字涨停。
    受数据限制（没有分钟级封板时间），这里能判的是：
    - 高位巨量板：当日涨停 + 量能翻数倍
    - V 字涨停：当日涨停 + 前期接近前高
    """
    out: list[BoardWarning] = []
    quote = stock.get("quote") or {}
    bars = stock.get("kline") or []
    chg = _f(quote.get("chg"))
    name = str(stock.get("name") or "")

    # 判断是否涨停（按板块涨跌幅上限）
    from kagent.live.service import limit_pct

    lp = limit_pct(str(stock.get("code") or ""), name)
    if chg < lp * 0.98:
        return out

    if len(bars) >= 6:
        vols = [_f(b.get("v")) for b in bars]
        avg5 = sum(vols[-6:-1]) / 5
        ratio = vols[-1] / avg5 if avg5 else 0.0
        closes = [_f(b.get("c")) for b in bars]
        hi20 = max(_f(b.get("h")) for b in bars[-21:]) if len(bars) >= 21 else max(closes)
        near_high = closes[-1] >= hi20 * 0.97

        if ratio >= 3.0 and near_high:
            out.append(BoardWarning("high_volume_board", "高位巨量板",
                                    f"涨停且量能 {ratio:.1f}x 五日均量、股价接近前高："
                                    "获利盘+量化出逃，板上主力可能减仓"))
        elif near_high:
            out.append(BoardWarning("v_board", "V字涨停",
                                    "在接近前高位置拉板：前高套牢盘与获利盘双抛压"))
    return out


@dataclass
class SignalResult:
    """信号与形态的汇总。"""

    signals: list[SignalHit] = field(default_factory=list)
    bad_boards: list[BoardWarning] = field(default_factory=list)

    @property
    def bull_count(self) -> int:
        return sum(1 for s in self.signals if s.bullish)

    def to_dict(self) -> dict[str, Any]:
        return {
            "signals": [s.to_dict() for s in self.signals],
            "bull_count": self.bull_count,
            "bad_boards": [b.to_dict() for b in self.bad_boards],
        }


def analyze_signals(stock: dict[str, Any]) -> SignalResult:
    bars = stock.get("kline") or []
    return SignalResult(signals=detect_signals(bars), bad_boards=detect_bad_boards(stock))


__all__ = [
    "BoardWarning",
    "SignalHit",
    "SignalResult",
    "analyze_signals",
    "detect_bad_boards",
    "detect_signals",
]