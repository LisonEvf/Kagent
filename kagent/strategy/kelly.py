"""仓位（Kelly）：把「信号质量」翻译成「下多少仓」。

## 为什么不用固定风险

旧实现：``仓位 = min(单票上限 20%, 单笔风险 1% ÷ 止损幅度)``。
它只和**止损距离**有关，和**信号有多可靠**完全无关——一个高确定性、盈亏比 3:1
的机会，和一个拍脑袋、盈亏比 1:1 的机会，拿到同一个仓位。

## 公式（带赔率的一般形式，Kelly 1956）

    单笔最大亏损占账户比例 f 与仓位的关系：f = RR × 仓位
    （RR 取分板止损封顶：主板 8% / 创业·科创 12% / 北交 15%，即这笔亏光只亏这么多）

    f* = (b·p − q) / (b · RR)          ← 建议仓位
    E  = p·b − q                       ← 单笔期望（以 R 计）

其中 ``p`` 胜率、``q = 1 − p``、``b`` 盈亏比（目标几倍 R）。

- ``p`` **优先用你自己的历史胜率**（成交回单统计），样本不足才回到保守先验；
- ``b`` 取计划目标倍数（默认 2R）。

## 三条硬约束（比公式本身更重要）

1. **分数凯利**：参数有估计误差时，全凯利会过冲。默认 ``fraction=0.5``（半凯利），
   证据不足（置信度 <1）时按置信度再打折，且不低于 1/4；
2. **f* ≤ 0 就不做**：负期望不下注——这是凯利最重要的输出；
3. **上限不可被凯利突破**：``cap``（单票上限）与市场状态预算永远优先，
   凯利只能在它们**之下**分配。

## 缺数据时

样本 < ``MIN_SAMPLES``（20 笔）→ 用先验收缩并标注 ``sample``；
止损幅度、盈亏比任一不合法 → 仓位 0（不给假精确）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PRIOR_WIN_RATE = 0.35           # 保守先验：低于任何正经策略的盈亏平衡点
MIN_SAMPLES = 20
DEFAULT_FRACTION = 0.5          # 半凯利
MIN_FRACTION = 0.25             # 证据不足时的折扣下限
MAX_SINGLE_ABS = 0.20           # 凯利仓位硬顶（与计划层单票上限一致，防极端 RR 放大）


@dataclass
class KellyResult:
    """一个标的的凯利仓位建议（纯数据）。"""

    pct: float                     # 建议仓位（账户净值比例）
    kelly_raw: float               # 未经折扣与截断的全凯利仓位
    edge: float                    # 单笔期望（以 R 计）
    p_win: float
    b: float
    rr: float                      # 这笔亏光占账户的比例（= 止损幅度）
    fraction: float                # 实际使用的凯利折扣
    sample: str                    # history | insufficient | prior
    cap: float
    binding: str                   # kelly | cap | none
    reasons: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "pct": self.pct,
            "kelly_raw": self.kelly_raw,
            "edge": self.edge,
            "p_win": self.p_win,
            "b": self.b,
            "rr": self.rr,
            "fraction": self.fraction,
            "sample": self.sample,
            "cap": self.cap,
            "binding": self.binding,
            "reasons": list(self.reasons),
        }


def edge_in_r(p_win: float, b: float) -> float:
    """单笔期望收益（以风险 R 计）：``p·b − (1−p)``。"""
    return p_win * b - (1.0 - p_win)


def kelly_fraction(p_win: float, b: float) -> float:
    """全凯利风险预算 ``f* = (b·p − q) / b``（还要除以 RR 才是仓位）。"""
    if b <= 0:
        return 0.0
    return (b * p_win - (1.0 - p_win)) / b


def min_win_rate(b: float) -> float:
    """盈亏平衡胜率 ``p* = 1/(1+b)``；低于它做多少都是亏。"""
    if b <= 0:
        return 1.0
    return 1.0 / (1.0 + b)


def compute(
    *,
    stop_pct: float,
    b: float = 2.0,
    p_win: float | None = None,
    samples: int = 0,
    cap: float = 0.20,
    regime_budget: float | None = None,
    confidence: float = 1.0,
    fraction: float = DEFAULT_FRACTION,
    prior: float = PRIOR_WIN_RATE,
) -> KellyResult:
    """按凯利公式给仓位。

    :param stop_pct: 止损幅度（正数，0.067 = −6.7%）。
    :param b: 盈亏比（目标 T1 相对止损的倍数）。
    :param p_win: 历史胜率（0~1）；``None`` 或样本不足时向 ``prior`` 收缩。
    :param samples: 该胜率的样本笔数。
    :param cap: 单票仓位上限。
    :param regime_budget: 市场状态给的可用仓位预算（可选，只做截断提示）。
    :param confidence: 信号置信度（0~1），越低折扣越大。
    :param fraction: 凯利折扣（0.5 = 半凯利）。
    :param prior: 先验胜率。
    """
    reasons: list[str] = []
    rr = float(stop_pct)
    b = float(b)

    if rr <= 0 or b <= 0:
        return KellyResult(
            pct=0.0, kelly_raw=0.0, edge=0.0, p_win=0.0, b=b, rr=rr,
            fraction=fraction, sample="invalid", cap=cap, binding="none",
            reasons=["止损幅度或盈亏比不合法（≤0），不给仓位"],
        )

    # ---- 胜率：历史优先，样本不足时向先验收缩 ----
    if p_win is not None and samples >= MIN_SAMPLES:
        p = float(p_win)
        sample = "history"
        reasons.append(f"历史胜率 {p:.0%}（{samples} 笔成交回单）")
    elif p_win is not None and samples > 0:
        # 向先验收缩：样本越少，越靠近先验
        shrink = (samples / MIN_SAMPLES) ** 0.5
        p = prior + (float(p_win) - prior) * shrink
        sample = "insufficient"
        reasons.append(
            f"历史样本仅 {samples} 笔（<{MIN_SAMPLES}），胜率向先验收缩为 {p:.0%}"
        )
    else:
        p = prior
        sample = "prior"
        reasons.append(f"没有可用的历史成交样本，按保守先验胜率 {p:.0%}")
    p = max(0.01, min(0.99, p))

    e = edge_in_r(p, b)
    kf = kelly_fraction(p, b)
    reasons.append(
        f"b={b:.2f}R、p={p:.0%} → 单笔期望 {e:+.3f}R"
        + ("（正期望）" if e > 0 else "（≤0，负期望）")
    )

    # ---- 负期望：不开仓 ----
    if kf <= 1e-9:
        reasons.append(
            f"凯利 f*={kf:.3f} ≤ 0 → 不开仓（盈亏平衡胜率需 {min_win_rate(b):.0%}）"
        )
        return KellyResult(
            pct=0.0, kelly_raw=0.0, edge=round(e, 4), p_win=round(p, 4), b=b, rr=rr,
            fraction=fraction, sample=sample, cap=cap, binding="none", reasons=reasons,
        )

    # ---- 分数凯利 × 置信度折扣；下限保护：任何正期望机会不被置信度归零 ----
    eff_fraction = max(MIN_FRACTION, fraction * max(0.0, min(1.0, confidence)))
    pct = kf / rr * eff_fraction
    reasons.append(
        f"全凯利仓位 {kf / rr:.1%}（f*={kf:.3f} ÷ 止损 {rr:.1%}）× 折扣 {eff_fraction:.2f} "
        f"= {pct:.1%}"
    )
    if eff_fraction < fraction:
        reasons.append(f"信号置信度 {confidence:.2f} → 折扣从 {fraction:.2f} 降到 {eff_fraction:.2f}")

    binding = "kelly"
    # 硬顶：凯利在 RR 很小时会被放大成天文数字（实测 RR=2.5% + 止损 0.5% → 300%），
    # 先用绝对上限截断，再交给单票上限与状态预算。
    if pct > MAX_SINGLE_ABS:
        pct = MAX_SINGLE_ABS
        binding = "cap"
        reasons.append(f"凯利仓位超过单票硬顶 {MAX_SINGLE_ABS:.0%} → 截断（止损过窄会放大凯利）")
    if pct > cap:
        pct = cap
        binding = "cap"
        reasons.append(f"超过单票上限 {cap:.0%} → 截断到上限")
    if regime_budget is not None and pct > regime_budget:
        pct = max(0.0, regime_budget)
        binding = "cap"
        reasons.append(f"超过市场状态预算 {regime_budget:.0%} → 截断")

    return KellyResult(
        pct=round(pct, 3), kelly_raw=round(kf / rr, 3), edge=round(e, 4),
        p_win=round(p, 4), b=b, rr=rr, fraction=round(eff_fraction, 3),
        sample=sample, cap=cap, binding=binding, reasons=reasons,
    )


def estimate_win_rate(fills: list[dict], plans_by_day: dict | None = None) -> tuple[float | None, int]:
    """从成交回单粗估胜率：按「买入笔数」分母，「卖出且卖出价 > 对应买入均价」为赢。

    这是**保守代理口径**（缺少完整交割与持仓期），只用于给凯利一个先验修正，
    不用于绩效评估。样本不足时由 ``compute`` 向先验收缩。

    :return: ``(胜率, 样本数)``；无可用样本时 ``(None, 0)``。
    """
    if not fills:
        return None, 0
    buys: dict[str, list[float]] = {}
    wins = 0
    losses = 0
    n = 0
    for f in fills:
        code = str(f.get("code") or "")
        side = f.get("side")
        try:
            price = float(f.get("price") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        if side == "buy":
            buys.setdefault(code, []).append(price)
            n += 1
        elif side == "sell" and buys.get(code):
            avg = sum(buys[code]) / len(buys[code])
            if price > avg:
                wins += 1
            else:
                losses += 1
    closed = wins + losses
    if closed == 0:
        return None, 0
    return round(wins / closed, 4), closed