"""格兰三位一体：55/233 均线 + ABCD 四种突破识别。

方法论来源：``.hermes/skills/finance/gelan-trinity-trading``。

## 关键论点（来自 skill 原文）

> 均线不是平均成本，**本质是概率线**——描述"趋势容易发生转折的高概率轨迹"。
> 55 和 233 用斐波那契数列：比常用的 60/250 略提前，更容易提前抓到拐点。

四种突破强度（**D 最强**）：

| 类型 | 特征 | 强度 |
|---|---|---|
| A 典型突破 | 放量阳线直接穿过均线 | ⭐⭐⭐ |
| B 慢速/盘整突破 | 均线上下盘整后突破 | ⭐⭐ |
| C 回踩突破 | 先破均线，回踩确认（破了又弹回），再上 | ⭐⭐⭐⭐ |
| D 反向突破 | **碰到均线立刻反弹，根本不破** | ⭐⭐⭐⭐⭐ |

> D 最强的内因：均线天然有压制（空头占有利地形），空头在有利地形下仍被多头打败。
> 口诀：碰到就反 = D，先破再回 = C。

## 数据要求

233 线需要 ≥233 根日 K，而 ``service.stock()`` 默认只返回 250 根——刚好够。
不足时明确标注"数据不足"，**不编一条均线出来**（这个原则在 v1 踩过坑）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return default if v is None else float(v)
    except (TypeError, ValueError):
        return default


FIB_MA = (55, 233)


@dataclass
class MaState:
    """一条均线的状态。"""

    period: int
    value: float
    dev_pct: float          # 现价偏离百分比
    side: str               # "above" | "below"

    def to_dict(self) -> dict[str, Any]:
        return {"period": self.period, "value": round(self.value, 2),
                "dev_pct": round(self.dev_pct, 2), "side": self.side}


@dataclass
class Breakout:
    """一次突破/跌破的识别结果。"""

    kind: str               # "A" | "B" | "C" | "D"
    direction: str          # "up" | "down"
    level: float            # 被突破的均线值
    period: int
    stars: int              # 强度星级
    note: str

    @property
    def label(self) -> str:
        names = {"A": "典型突破", "B": "盘整突破", "C": "回踩突破", "D": "反向突破"}
        d = "多头" if self.direction == "up" else "空头"
        return f"{self.kind}型{d}{names.get(self.kind, '')}"

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "direction": self.direction, "level": round(self.level, 2),
                "period": self.period, "stars": self.stars,
                "label": self.label, "note": self.note}


def moving_average(closes: list[float], n: int) -> float | None:
    """简单移动平均；数据不足返回 None（**绝不补零或缩短窗口**）。"""
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def ma_states(bars: list[dict[str, Any]]) -> tuple[list[MaState], dict[int, str]]:
    """计算 55/233 均线状态。返回 (状态列表, {周期: 不足原因})。"""
    closes = [_f(b.get("c")) for b in bars]
    if not closes:
        return [], {n: "无 K 线" for n in FIB_MA}
    close = closes[-1]
    states: list[MaState] = []
    missing: dict[int, str] = {}
    for n in FIB_MA:
        ma = moving_average(closes, n)
        if ma is None:
            missing[n] = f"仅有 {len(closes)} 根日 K，需 {n} 根"
            continue
        dev = (close / ma - 1) * 100 if ma else 0.0
        states.append(MaState(n, ma, dev, "above" if close >= ma else "below"))
    return states, missing


def _body_pct(bar: dict[str, Any]) -> float:
    """K 线实体占比（实体 / 全幅）。"""
    o, c = _f(bar.get("o")), _f(bar.get("c"))
    h, lo = _f(bar.get("h")), _f(bar.get("l"))
    rng = h - lo
    return abs(c - o) / rng if rng > 0 else 0.0


def _vol_ratio(bars: list[dict[str, Any]], i: int, window: int = 5) -> float:
    """第 i 根的量 / 前 window 根均量。"""
    if i <= 0 or i >= len(bars):
        return 0.0
    prev = [_f(b.get("v")) for b in bars[max(0, i - window):i]]
    avg = sum(prev) / len(prev) if prev else 0.0
    return (_f(bars[i].get("v")) / avg) if avg else 0.0


def detect_breakout(bars: list[dict[str, Any]], period: int = 55,
                    lookback: int = 60) -> Breakout | None:
    """识别最近是否发生对某条均线的突破，并判定 ABCD 类型。

    判定顺序（**先判 D，因为 D 最强且最容易误判成"没突破"**）：

    1. **D 反向突破**：价格靠近均线后**从未收盘跌破**，随即反弹拉开；
    2. **C 回踩突破**：先在均线上方 → 收盘跌破 → 又收回均线上方；
    3. **A 典型突破**：某根放量阳线**收盘**从均线下方穿到上方；
    4. **B 盘整突破**：多根 K 线在均线附近来回（穿越 ≥2 次），最后站上。

    ``lookback`` 必须足够长，能看到"跌破之前是否在均线上方"——
    C 型的判据依赖这一点。窗口太短会让 A 型被误判成 C 型（踩过）。
    """
    closes = [_f(b.get("c")) for b in bars]
    ma = moving_average(closes, period)
    if ma is None or len(bars) < lookback + 1:
        return None

    window = bars[-lookback:]
    off = len(bars) - len(window)
    above = [(_f(b.get("c")) >= ma) for b in window]
    crosses = sum(1 for a, b in zip(above, above[1:]) if a != b)

    close = closes[-1]
    vol = _vol_ratio(bars, len(bars) - 1)
    body = _body_pct(bars[-1])
    last = bars[-1]
    bullish = _f(last.get("c")) >= _f(last.get("o"))

    # ================= 判定模型（重写）=================
    # 缠论的"突破"首先要回答一个问题：**今天的这根 K，是"穿过"还是"守在"均线上方？**
    #
    #   - 穿过（prev.close < ma <= close）：今天才从下方收盘站上来；
    #   - 守在（最近若干根都在上方，且贴过均线）：早已在上方，回踩没破。
    #
    # 分类再由"穿过之前发生了什么"决定：
    #
    #   A 典型突破 = 穿过，且穿越前**长期**在均线下方      → 趋势启动
    #   C 回踩突破 = 穿过，但穿越前**短暂**跌破（回踩确认） → 洗盘后再起（更强）
    #   D 反向突破 = 没穿过（本来就守在均线上），贴近后反弹 → 最强
    #   B 盘整突破 = 窗口内反复穿越 ≥2 次并最终站上       → 确认充分但慢
    #
    # 之前的实现把"最近 6 根内穿越过"当作 A，导致 C/D 全被吞掉；
    # 又把"窗口内出现过上方→下方→上方"当作 C，导致长期在下方今天上穿也被误判。
    # 现在用「穿越动作是否发生在今天」+「下方连续段长短」两个维度正交判定。

    # ---- 先处理跌破方向（镜像，只认放量阴线）----
    if close < ma:
        if len(bars) >= 2:
            prev_c, cur_c = _f(bars[-2].get("c")), _f(bars[-1].get("c"))
            if prev_c >= ma > cur_c:
                vr = _vol_ratio(bars, len(bars) - 1)
                if vr >= 1.5:
                    return Breakout("A", "down", ma, period, 3,
                                    f"放量阴线收盘跌破 MA{period}（量比 {vr:.2f}）")
                return Breakout("A", "down", ma, period, 2,
                                f"今日收盘跌破 MA{period}（量比 {vr:.2f}，缩量跌破）")
        return None

    # ---- 统计"连续在均线下方"的区段（用于区分 A 与 C）----
    runs: list[int] = []
    cur = 0
    for a in above:
        if not a:
            cur += 1
        else:
            if cur:
                runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)

    crossed_today = len(bars) >= 2 and _f(bars[-2].get("c")) < ma <= close

    if crossed_today:
        vr = _vol_ratio(bars, len(bars) - 1)
        body = _body_pct(bars[-1])
        strong_vol = vr >= 1.5 and body >= 0.5
        # 穿越前的连续在下方段：短 = 回踩确认(C)，长或没有 = 典型突破(A)
        prior_below = runs[-1] if runs else 0
        if 0 < prior_below <= 10:
            return Breakout("C", "up", ma, period, 4 if strong_vol else 3,
                            f"短暂跌破 MA{period}（{prior_below} 根）后今日收回（先破再回，回踩确认）")
        return Breakout("A", "up", ma, period, 3 if strong_vol else 2,
                        f"放量阳线收盘上穿 MA{period}（量比 {vr:.2f}）" if strong_vol
                        else f"今日穿越 MA{period} 但量能或实体偏弱（量比 {vr:.2f}，实体 {body:.0%}）")

    # ---- D：本来就守在均线上方，贴近后反弹（没有穿越动作）----
    recent = bars[-(lookback // 2 or 6):-1]
    near = [b for b in recent if _f(b.get("l")) <= ma * 1.02]
    if near and bullish:
        held = all(_f(b.get("l")) >= ma * 0.99 for b in near)
        pulled_away = close >= ma * 1.01
        if held and pulled_away:
            return Breakout("D", "up", ma, period, 5,
                            f"回踩不破 MA{period}（空头占有利地形仍被打败，最强信号）")

    # ---- B：窗口内反复穿越后站上 ----
    if crosses >= 2:
        return Breakout("B", "up", ma, period, 2,
                        f"MA{period} 上下盘整 {crosses} 次后站上（耗时但确认充分）")

    return None


@dataclass
class GelanResult:
    """格兰三位一体的均线部分结果。"""

    ma: list[MaState] = field(default_factory=list)
    missing: dict[int, str] = field(default_factory=dict)
    breakout: Breakout | None = None
    breakout_233: Breakout | None = None
    arrangement: str = "未知"    # 多头排列 / 空头排列 / 交织
    close: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ma": [m.to_dict() for m in self.ma],
            "missing": {str(k): v for k, v in self.missing.items()},
            "breakout": self.breakout.to_dict() if self.breakout else None,
            "breakout_233": self.breakout_233.to_dict() if self.breakout_233 else None,
            "arrangement": self.arrangement,
        }


def analyze_ma(bars: list[dict[str, Any]]) -> GelanResult:
    """均线系统分析（55/233 + ABCD 突破 + 排列）。"""
    states, missing = ma_states(bars)
    closes = [_f(b.get("c")) for b in bars]
    close = closes[-1] if closes else 0.0

    b55 = detect_breakout(bars, 55)
    b233 = detect_breakout(bars, 233, lookback=30) if len(bars) >= 233 else None

    # 均线排列：现价 > MA55 > MA233 = 多头；反向 = 空头
    by_period = {m.period: m.value for m in states}
    arrangement = "数据不足"
    if len(states) == 2 and 55 in by_period and 233 in by_period:
        if close > by_period[55] > by_period[233]:
            arrangement = "多头排列（现价 > MA55 > MA233）"
        elif close < by_period[55] < by_period[233]:
            arrangement = "空头排列（现价 < MA55 < MA233）"
        else:
            arrangement = "交织（均线未形成同向排列）"

    return GelanResult(ma=states, missing=missing, breakout=b55, breakout_233=b233,
                       arrangement=arrangement, close=close)


__all__ = [
    "FIB_MA",
    "Breakout",
    "GelanResult",
    "MaState",
    "analyze_ma",
    "detect_breakout",
    "ma_states",
    "moving_average",
]