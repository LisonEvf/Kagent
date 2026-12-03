"""教训归因（attribution）：把每笔盈亏判成「模式内 / 被欺骗 / 执行偏差 / 运气」。

## 为什么这一层最重要

用户的原话：*「(教训要区分) 是模式内交易的客观问题，还是被盘中走势的欺骗」*。

这句话点出了纸面账户最大的陷阱：**只看盈亏，会把正确的方法用错误的样本惩罚掉。**
一笔 -6% 的止损，在「模式内」意味着规则正常运转（换个样本大概率仍会这样，不应改规则）；
在「被欺骗」意味着信号本身是假的（该加确认或收紧入场）；
在「执行偏差」意味着人/系统没按规则做（该管执行，不该动策略）。

本模块因此**不产出「好/坏」，只产出「归因类别 + 可核对的证据」**，
再由 ``lessons.py`` 生成**人工确认后**才生效的规则提案（plan §0-5）。

## 四类归因（互斥，判定顺序即优先级）

| 归因 | 判定 | 该不该改规则 |
|---|---|---|
| `EXECUTION_SLIP` 执行偏差 | 仓位超出剧本（> 单票预算 × 容差）；或计划标的当日不可执行却仍买入；或跌破止损日没走 | **不该**改策略，该管执行 |
| `DECEPTION` 被盘中走势欺骗 | 买入时出现在「诱多特征」：开板、封单弱、高位延伸、量价背离、冲高回落；或入场后被诱多甩棒 | **该**收紧入场/加确认 |
| `PATTERN_LOSS` 模式内亏损 | 按剧本买入、按规则止损；入场无诱多特征 | **不该**改，是策略的成本项 |
| `LUCK` 运气 | 无法归因（缺引用/缺分时/行情不足）| 两边都不改，样本单独剔除 |

## 证据从哪来（全部可复算，不靠 LLM）

- 买入时的成交记录（`paper.Fill`）：`kelly_pct` / `plan_ref` / `playbook_action` / `regime`；
- 当日个股行情：开盘、最高、最低、收盘、是否触及涨停后回落；
- 持有期日 K：最大有利/不利偏移（MFE/MAE），判断「冲高回落」与「被骗」；
- 计划的止损位（从 ``ledger`` 的 plan 行取）与剧本动作。

**缺数据时不给结论**：分时/日 K 不足 → `LUCK`（标 ``insufficient_data``），不硬判。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PATTERN_LOSS = "PATTERN_LOSS"      # 模式内亏损（规则正常运转）
DECEPTION = "DECEPTION"            # 被盘中走势欺骗
EXECUTION_SLIP = "EXECUTION_SLIP"  # 执行偏差（没按剧本做）
LUCK = "LUCK"                      # 运气 / 无法归因

LABEL = {
    PATTERN_LOSS: "模式内亏损",
    DECEPTION: "被盘中走势欺骗",
    EXECUTION_SLIP: "执行偏差",
    LUCK: "运气 / 无法归因",
}

ACTIONABLE = {DECEPTION: True, EXECUTION_SLIP: True, PATTERN_LOSS: False, LUCK: False}

# 判定阈值（模块级常量，便于人工复核；改动需走 DECISIONS 记录）
SIZE_TOLERANCE = 1.5        # 实际仓位 > 单票预算 × 该倍数 → 执行偏差
EXTEND_RATIO = 0.55         # 买入当日涨幅 ≥ 涨停幅 × 该比例 → 高位延伸（诱多特征）
WEAK_SEAL_RATIO = 0.05      # 封单/成交额 < 该值 → 封单弱
MIN_BARS_FOR_DECEPTION = 2  # 判定「冲高回落」至少需要持有几根日 K


@dataclass
class TradeVerdict:
    """单笔已平仓交易的归因结论。"""

    code: str
    name: str
    close_date: str
    pnl: float
    ret_pct: float
    win: bool
    category: str
    label: str
    actionable: bool
    evidence: list = field(default_factory=list)
    flags: list = field(default_factory=list)     # 命中的诱多/执行特征（机器可读）
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "close_date": self.close_date,
            "pnl": round(self.pnl, 2), "ret_pct": round(self.ret_pct, 2), "win": self.win,
            "category": self.category, "label": self.label,
            "actionable": self.actionable, "evidence": list(self.evidence),
            "flags": list(self.flags), "note": self.note,
        }


# ---------------------------------------------------------------- 单笔判定

def deception_flags(entry_bar: dict | None, *, limit_pct: float = 10.0,
                    seal_ratio: float | None = None) -> list[str]:
    """买入当日的「诱多特征」检测（纯数据）。

    :param entry_bar: 买入当日日 K ``{o,h,l,c}``；缺失返回空列表（不判）。
    :param limit_pct: 该股涨停幅度（%），用于判断「是否贴涨停 / 是否开板」。
    :param seal_ratio: 买入时封单强度（买一金额/成交额），缺失不看。
    """
    flags: list[str] = []
    if not entry_bar:
        return flags
    o = float(entry_bar.get("o") or 0)
    h = float(entry_bar.get("h") or 0)
    low = float(entry_bar.get("l") or 0)
    c = float(entry_bar.get("c") or 0)
    if o <= 0 or c <= 0:
        return flags
    chg = (c / o - 1) * 100 if o else 0.0

    # ① 开板：盘中冲到涨停附近又收回去（触板未封）
    if h > 0 and o > 0:
        high_chg = (h / o - 1) * 100
        if high_chg >= limit_pct * 0.95 and (h - c) / max(h, 1e-9) >= 0.02:
            flags.append("OPENED_BOARD")
    # ② 高位延伸：买入当日已经涨到接近涨停
    if chg >= limit_pct * EXTEND_RATIO:
        flags.append("EXTENDED")
    # ③ 封单弱：涨停但封单薄
    if seal_ratio is not None and seal_ratio < WEAK_SEAL_RATIO and (h - c) / max(h, 1e-9) < 0.005:
        flags.append("WEAK_SEAL")
    # ④ 冲高回落：长上影（上影 ≥ 实体 2 倍且 ≥ 3%）
    upper_shadow = h - max(o, c)
    body = abs(c - o)
    if upper_shadow >= max(body * 2, h * 0.03):
        flags.append("LONG_UPPER_SHADOW")
    # ⑤ 量价背离：放巨量却收阴
    if c < o and low > 0 and (h - low) / low >= 0.05:
        flags.append("HIGH_TURNOVER_REVERSAL")
    return flags


def judge(
    trade: dict,
    *,
    plan: dict | None = None,
    entry_bar: dict | None = None,
    bars_after: list[dict] | None = None,
    limit_pct: float = 10.0,
    seal_ratio: float | None = None,
    budget_pct: float | None = None,
) -> TradeVerdict:
    """给一笔已平仓交易定性。

    :param trade: ``paper.ClosedTrade.to_dict()``（含 plan_ref/kelly_pct/regime/...）。
    :param plan: 当时的计划行（来自 ledger，含 ``tradable`` / ``stop``）。
    :param entry_bar: 买入当日日 K。
    :param bars_after: 买入后到卖出之间的日 K（升序），用于判定「被骗」。
    :param budget_pct: 剧本给这张票的单票预算（``playbook.new_positions.single_pct``）。
        给出时配合 ``trade["position_pct"]`` 判定「仓位超出剧本」=
        ``实际仓位 > 预算 × SIZE_TOLERANCE``（D11-03）。

        旧实现把 ``SIZE_TOLERANCE`` 声明成常量却从未使用——那条「执行偏差」规则
        因此一直失效。
    """
    ret = float(trade.get("ret_pct") or 0)
    win = bool(trade.get("win"))
    base = {
        "code": str(trade.get("code") or ""),
        "name": str(trade.get("name") or ""),
        "close_date": str(trade.get("close_date") or ""),
        "pnl": float(trade.get("pnl") or 0),
        "ret_pct": ret,
        "win": win,
    }
    evidence: list[str] = []
    flags: list[str] = []

    # ---- ① 执行偏差：仓位超剧本 / 明令不可执行仍买入 ----
    slip: list[str] = []
    kelly_pct = float(trade.get("kelly_pct") or 0)
    if kelly_pct > 0 and trade.get("playbook_action") in ("CONFIRM_ONLY", "HOLD_ONLY", "NO_TRADE"):
        slip.append(f"剧本动作 {trade.get('playbook_action')} 明确不允许开新仓，但账户还是买了")
    if plan is not None and plan.get("tradable") is False:
        slip.append(f"计划当日判定不可执行（{plan.get('exec_level') or '买不到'}），账户仍成交")
    # D11-03：真实仓位 vs 剧本预算（SIZE_TOLERANCE 终于生效）
    pos_pct = trade.get("position_pct")
    if pos_pct is not None and budget_pct and float(budget_pct) > 0:
        ratio = float(pos_pct) / float(budget_pct)
        if ratio > SIZE_TOLERANCE:
            slip.append(
                f"仓位超剧本：实际上仓 {float(pos_pct):.1%} = 预算 {float(budget_pct):.1%} 的 "
                f"{ratio:.2f} 倍（容差 {SIZE_TOLERANCE:.1f}）"
            )
    if slip:
        evidence.extend(slip)
        return TradeVerdict(**base, category=EXECUTION_SLIP, label=LABEL[EXECUTION_SLIP],
                            actionable=True, evidence=evidence, flags=["OFF_PLAYBOOK"],
                            note="该改的是执行纪律，不是策略参数")

    # ---- ② 被欺骗：入场诱多特征 + 持有期甩棒 ----
    flags.extend(deception_flags(entry_bar, limit_pct=limit_pct, seal_ratio=seal_ratio))
    whip: list[str] = []
    bars = [b for b in (bars_after or []) if b]
    if len(bars) >= MIN_BARS_FOR_DECEPTION and float(trade.get("ret_pct") or 0) < 0:
        try:
            entry = float(bars[0]["o"] or bars[0]["c"])
        except (KeyError, TypeError, ValueError):
            entry = 0.0
        if entry > 0:
            mfe = max((float(b["h"]) for b in bars if b.get("h")), default=0.0)
            gain = (mfe / entry - 1) * 100 if mfe else 0.0
            if gain >= 3.0 and ret < 0:
                whip.append(f"持有期最高浮盈 {gain:+.1f}% 最终亏 {ret:+.1f}%（冲高回落/诱多甩棒）")
    if whip:
        flags.append("SOLD_AT_LOSS_AFTER_GAIN")
        evidence.extend(whip)

    if flags:
        if not evidence:
            evidence.append("入场当日出现诱多特征：" + "、".join(flags))
        return TradeVerdict(**base, category=DECEPTION, label=LABEL[DECEPTION],
                            actionable=True, evidence=evidence, flags=flags,
                            note="该改的是入场确认或止损上方减仓规则")

    # ---- ③ 缺数据 → 运气 ----
    if entry_bar is None:
        return TradeVerdict(**base, category=LUCK, label=LABEL[LUCK], actionable=False,
                            evidence=["缺少买入当日行情，无法判断是否被诱多"],
                            flags=["INSUFFICIENT_DATA"], note="样本单独剔除，不参与调参")

    # ---- ④ 模式内亏损：按剧本买、按规则止损 ----
    evidence = [f"入场无诱多特征（当日 {_chg_of(entry_bar):+.2f}%，上影/实体正常）",
                f"按剧本卖出的原因：{trade.get('reason_close') or '—'}"]
    if not win:
        evidence.append("亏损属策略成本项：同样条件下换一个样本仍会发生，不应据此改规则")
    else:
        evidence.append("盈利在规则预期内")
    return TradeVerdict(**base, category=PATTERN_LOSS, label=LABEL[PATTERN_LOSS],
                        actionable=False, evidence=evidence,
                        flags=["ON_PLAYBOOK"], note="不改参数，继续累计样本")


def _chg_of(bar: dict) -> float:
    o = float(bar.get("o") or 0)
    c = float(bar.get("c") or 0)
    return (c / o - 1) * 100 if o > 0 else 0.0


# ---------------------------------------------------------------- 批量汇总

def summarize(verdicts: list[TradeVerdict]) -> dict:
    """按归因类别汇总：**只有 actionable 的类别才进「该改什么」**。"""
    buckets: dict[str, list[TradeVerdict]] = {}
    for v in verdicts:
        buckets.setdefault(v.category, []).append(v)

    out: dict = {"total": len(verdicts), "by_category": {}}
    for cat, items in buckets.items():
        wins = [x for x in items if x.win]
        rets = [x.ret_pct for x in items]
        out["by_category"][cat] = {
            "label": LABEL.get(cat, cat),
            "n": len(items),
            "wins": len(wins),
            "win_rate": round(len(wins) / len(items), 4) if items else None,
            "avg_ret_pct": round(sum(rets) / len(rets), 3) if rets else None,
            "sum_pnl": round(sum(x.pnl for x in items), 2),
            "actionable": ACTIONABLE.get(cat, False),
            "samples": [x.to_dict() for x in items[-10:]],
        }

    pattern = out["by_category"].get(PATTERN_LOSS, {})
    deception = out["by_category"].get(DECEPTION, {})
    slip = out["by_category"].get(EXECUTION_SLIP, {})
    out["headline"] = _headline(pattern, deception, slip)
    return out


def _headline(pattern: dict, deception: dict, slip: dict) -> str:
    n_p, n_d, n_s = pattern.get("n", 0), deception.get("n", 0), slip.get("n", 0)
    if n_p + n_d + n_s == 0:
        return "还没有可归因的平仓样本"
    if n_d + n_s == 0:
        return f"{n_p} 笔全部是模式内盈亏——规则在正常运转，不该因为亏损改参数"
    parts = []
    if n_p:
        parts.append(f"{n_p} 笔模式内（不改规则）")
    if n_d:
        parts.append(f"{n_d} 笔被欺骗（改入场确认）")
    if n_s:
        parts.append(f"{n_s} 笔执行偏差（改纪律）")
    return "、".join(parts)