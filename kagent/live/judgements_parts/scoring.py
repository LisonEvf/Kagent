"""自动生成的分段（D11-08）：见 kagent/live/judgements.py 的模块文档。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable

from kagent.live.service import next_trading_day


SUSPENDED = "SUSPENDED"
STATUS_LABEL = {
    SUSPENDED: "挂起 · 待验证",
    "CONFIRMED": "已采信",
    "FALSIFIED": "已证伪",
    "REVISED": "已修正",
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _n(x: float, lo: float, hi: float) -> float:
    """线性归一到 0~1（超出边界截断）。

    ⚠️ 单向口径：**分不清「不动」和「暴跌」**（两者都截断到 0）。
    仅保留给「越大越好」的量（如涨停家数）；方向性指标请用 ``_signed``。
    """
    if hi <= lo:
        return 0.0
    return _clamp((x - lo) / (hi - lo))


def _signed(x: float, zero_at: float, span: float) -> float:
    """**有符号**归一：``zero_at`` 是中性点，``span`` 是满幅距离，输出 −1~+1。

    与 ``_n`` 的区别是保留了方向：x 低于中性点时返回负值，于是
    「科技 −3.8%」与「科技 0%」不再得到同一个分数（A1，D7-23）。

    :param zero_at: 中性点（如 0 涨跌幅、1.0x 量能倍数）
    :param span: 距中性点多远算满幅（如 12 个百分点、0.7x）
    """
    if span <= 0:
        return 0.0
    return max(-1.0, min(1.0, (x - zero_at) / span))


def _blend(pairs: list[tuple[float, float]]) -> float:
    """加权合成有符号打分 → −1~+1（用于「方向一致性」而非置信度）。"""
    return max(-1.0, min(1.0, sum(w * s for w, s in pairs)))


def _stance_of(direction: float, conf: float | None = None,
               weak_at: float = 0.42, strong_at: float = 0.62) -> str:
    """由**方向分**推导立场，不再写死（A1，D7-23）。

    旧实现把 ``stance="ATTACK"`` 钉在 J1 上，哪怕科技暴跌、置信度塌到下限，
    卡片仍高喊「主线上涨」。现在立场只跟方向分走：
    显著为负 → DEFEND；显著为正且置信度够 → ATTACK；其余 OBSERVE。

    :param direction: −1~+1 的有符号方向分（``_blend`` 的输出）
    :param conf: 置信度（可选）；给出时，正向也要够确定才给 ATTACK
    """
    if direction <= -0.15:
        return "DEFEND"
    if direction >= 0.15:
        if conf is not None and conf < strong_at:
            return "OBSERVE"
        return "ATTACK"
    return "OBSERVE"


def _pct(x: float | None, sign: bool = True) -> str:
    """百分比格式化：``None`` 表示"此刻没有行情"（盘前指数/个股无成交），
    显示「待开盘」而不是崩掉或显示 -100%。"""
    if x is None:
        return "待开盘"
    return f"{x:+.2f}%" if sign else f"{x:.2f}%"


def _yi(x: float) -> str:
    return f"{x:,.0f} 亿"


def _card_confidence(scores: list[tuple[float, float]]) -> float:
    """加权打分 → 置信度（A1，D7-23）。

    **置信度衡量「这条判断有多确定」，不是「有多看多」。**
    传入的分值可以是 −1~+1 的有符号值：取绝对值合成为「证据强度」，
    因此科技 −4%、量能 0.59x 同样能推出高置信度——只是结论方向相反
    （``_stance_of`` 负责给方向）。

    旧实现把「幅度」直接当置信度，暴跌日因为截断到 0 而恒得 0.30，
    与「不温不火日」无法区分；现在改为 ``|加权分|`` 映射到 [0.30, 0.90]，
    既保留高确定性，又让「没方向」的日子自然落到 0.30 附近。
    """
    raw = sum(w * s for w, s in scores)
    strength = min(1.0, abs(max(-1.0, min(1.0, raw))))
    return round(0.30 + 0.60 * strength, 3)


def _history(daily: list[dict], fn: Callable[[dict], float], why: Callable[[dict], str],
             label: str) -> list[dict]:
    """按日重算置信度（同一公式，历史日真实数据）。"""
    out = []
    for row in daily[-6:]:
        v = round(fn(row), 3)
        out.append({"t": row["d"][5:], "v": v, "why": why(row), "label": label})
    return out
