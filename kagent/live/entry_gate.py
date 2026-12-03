"""建仓确认闸门（D11-29）：把「价格碰了一下买点区间」升级为「值得动手」。

## 问题（用户直述）

> 盘中会草率给出建仓建议，不多久后又撤销，或者到涨停才证实已经失去了意义。

三个症状各自对应一个设计缺陷：

| 症状 | 旧实现 | 根因 |
|---|---|---|
| 草率给出 | `close ∈ [lo, hi]` 一条就发 `PLAN_ENTRY` | **单点判定**：一次脉冲的瞬时价格，无确认 |
| 不久又撤销 | 信号 10 分钟去重，但状态一变立刻反向 | **无冷却**：撤销比建议更廉价，来回刷屏 |
| 涨停才证实 | 只在价格**已到**区间才提醒 | **无前瞻**：不判断「还剩多少空间」，等追不上才说 |

## 本模块的设计

把「能不能建仓」拆成 **7 道独立的闸门**，全部通过才发信号；任一不过，
**给出明确的不通过原因**（而不是沉默）。每道闸门都可以单独关掉（`enabled=False`），
便于排查"到底卡在哪一条"。

    ① 位置：价格在买点区间内，且不高于区间上沿过多（防追高）
    ② 空间：距涨停价还有足够空间（防「买进去就封死 = 失去意义」）
    ③ 盘口：买一不空、卖盘不压死、封单不异常
    ④ 分时：价格站在分时均价之上，且回落幅度有限（防接飞刀）
    ⑤ 量能：量比在合理区间（放量不爆、缩量不呆）
    ⑥ 持续性：连续 `confirm_ticks` 次脉冲都在区间内（核心：**防单点误触**）
    ⑦ 结构：剧本动作允许开仓（`action` 不再是 HOLD_ONLY / NO_TRADE）

## 与「撤销」的关系

判定结果分四档，而不是简单的「发/不发」：

- ``READY``：**全部通过**且持续确认 → 发 `PLAN_ENTRY`
- ``ARMED``：多数通过、只差持续性 → 发 `PLAN_ARMING`（进观察状态，**不是买入建议**）
- ``WAIT``：结构性不满足（位置/空间） → 不发，或发一次 `PLAN_WAIT_PULLBACK`
- ``BLOCKED``：有硬伤（盘口/剧本） → 发 `PLAN_BLOCKED` 并给原因

**关键变化**：`ARMED` ≠ `READY`。旧实现里「进入区间」=「可建仓」；
现在进入区间只是**上膛**，必须持续确认才**击发**——这正是用户要的「更严格谨慎」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 四档结论
READY = "READY"        # 可建仓（全部通过 + 持续确认）
ARMED = "ARMED"        # 上膛：差持续性确认
WAIT = "WAIT"          # 等回踩/等空间
BLOCKED = "BLOCKED"    # 有硬伤，今天不动

VERDICT_LABEL = {
    READY: "可建仓（已确认）",
    ARMED: "上膛中（未确认）",
    WAIT: "等待条件",
    BLOCKED: "不满足条件",
}

# ---- 默认阈值（全部是"更保守"的方向；改动需人工确认，plan §0-5）----
DEFAULTS = {
    # ⑥ 持续性：连续几个脉冲都在区间内才认「站稳」
    "confirm_ticks": 3,
    # ② 空间：距涨停价至少还有这么多（%），否则买进去就是封死
    "min_room_to_limit_pct": 2.5,
    # ① 位置：允许超出上沿的最大幅度（%），超过算追高
    "max_above_zone_pct": 0.5,
    # ④ 分时：价格必须不低于分时均价的比例（1.0 = 必须站在均价之上）
    "min_vs_avg": 0.998,
    # ④ 分时：从盘中高点回落的容忍度（%）
    "max_drawdown_from_high_pct": 3.0,
    # ⑤ 量能区间（量比）
    "vol_ratio_min": 0.6,
    "vol_ratio_max": 4.0,
    # ③ 盘口：买一量占成交额的比值下限（太低说明没人接）
    "min_bid_amount_yi": 3e-4,
}


@dataclass
class GateResult:
    """一次建仓判定的完整结果（**每一步都可解释**）。"""

    code: str
    verdict: str
    label: str
    passed: list = field(default_factory=list)     # 通过的条件说明
    failed: list = field(default_factory=list)     # 不通过的条件说明
    streak: int = 0                                # 连续在区间内的次数
    needed: int = 0                                # 需要的次数
    headline: str = ""
    advice: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def is_ready(self) -> bool:
        return self.verdict == READY

    def to_dict(self) -> dict:
        return {
            "code": self.code, "verdict": self.verdict, "label": self.label,
            "passed": list(self.passed), "failed": list(self.failed),
            "streak": self.streak, "needed": self.needed,
            "headline": self.headline, "advice": list(self.advice),
            "metrics": dict(self.metrics),
        }


def _num(v, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if f == f else default     # NaN → default
    except (TypeError, ValueError):
        return default


def evaluate_entry(
    *,
    code: str,
    name: str = "",
    quote: dict | None = None,
    entry_zone: tuple[float, float] | list | None = None,
    limit_price: float | None = None,
    playbook_action: str | None = None,
    streak: int = 0,
    intraday: list[dict] | None = None,
    cfg: dict | None = None,
    enabled: dict | None = None,
) -> GateResult:
    """执行 7 道闸门，返回四档结论。

    :param quote: 个股行情：``close/pre_close/open/high/low/vol_ratio/
        bid_volume/bid_price/ask_volume/ask_price/amount``
    :param entry_zone: 计划买点区间 ``(下沿, 上沿)``。
    :param limit_price: 该股涨停价（分板计算）；缺省按 ``pre_close`` 与板块推。
    :param playbook_action: 剧本动作；``HOLD_ONLY`` / ``NO_TRADE`` → 直接 BLOCKED。
    :param streak: 该股已连续在区间内的脉冲次数（由调用方累计）。
    :param intraday: 分时序列 ``[{"time","price","avg","vol"}]``（升序）。
    :param cfg: 覆盖默认阈值。
    :param enabled: 逐条开关 ``{"persistence": False}`` —— 用于排查与降级。
    """
    t = {**DEFAULTS, **(cfg or {})}
    on = {**{k: True for k in (
        "position", "room", "book", "intraday", "volume", "persistence", "playbook")},
          **(enabled or {})}
    q = quote or {}
    passed: list[str] = []
    failed: list[str] = []
    metrics: dict = {}

    close = _num(q.get("close"))
    pre = _num(q.get("pre_close"))
    high = _num(q.get("high")) or close
    low = _num(q.get("low")) or close

    # ---- ⑦ 剧本动作（硬拦） ----
    if on["playbook"] and playbook_action in ("HOLD_ONLY", "NO_TRADE"):
        failed.append(f"剧本动作 {playbook_action}：今天不开新仓")
    else:
        passed.append("剧本允许开仓")

    # ---- ① 位置 ----
    zone = list(entry_zone or [])
    has_zone = len(zone) == 2 and zone[0] > 0 and zone[1] >= zone[0]
    in_zone = False
    if on["position"]:
        if not has_zone:
            failed.append("计划缺买点区间，无法判定位置")
        elif close <= 0:
            failed.append("缺少现价")
        else:
            lo, hi = zone
            above_pct = (close / hi - 1) * 100 if hi > 0 else 0.0
            metrics.update({"zone_lo": lo, "zone_hi": hi, "close": close,
                            "above_zone_pct": round(above_pct, 3)})
            if close < lo:
                failed.append(f"现价 {close:.2f} 低于区间下沿 {lo:.2f}（已破位，不接飞刀）")
            elif above_pct > t["max_above_zone_pct"]:
                failed.append(f"现价 {close:.2f} 高出区间上沿 {above_pct:.2f}%"
                              f"（>{t['max_above_zone_pct']:g}% = 追高）")
            else:
                in_zone = True
                pos_ratio = (close - lo) / max(hi - lo, 1e-9)
                passed.append(f"价格在买点区间 {lo:.2f}–{hi:.2f}（位置 {pos_ratio:.0%}）")
                metrics["pos_in_zone"] = round(pos_ratio, 3)
    else:
        in_zone = has_zone and close > 0

    # ---- ② 空间：距涨停还有多少（防「买进去就封死」） ----
    if on["room"]:
        lp = limit_price
        if lp is None and pre > 0:
            try:
                from kagent.strategy.actionability import limit_up_price

                lp = limit_up_price(code, name, pre)
            except Exception:  # noqa: BLE001
                lp = None
        if lp and close > 0:
            room = (lp / close - 1) * 100
            metrics["room_to_limit_pct"] = round(room, 3)
            metrics["limit_price"] = lp
            if room < t["min_room_to_limit_pct"]:
                failed.append(
                    f"距涨停价 {lp:.2f} 仅剩 {room:.2f}%"
                    f"（<{t['min_room_to_limit_pct']:g}%）：此时买入大概率封死，失去意义")
            else:
                passed.append(f"距涨停还有 {room:.2f}%，有可操作空间")

    # ---- ③ 盘口 ----
    if on["book"]:
        has_bid_field = ("bid_volume" in q) or ("bid_price" in q)
        bid_v = _num(q.get("bid_volume"))
        ask_v = _num(q.get("ask_volume"))
        amount = _num(q.get("amount"))
        if not has_bid_field:
            # D11-29：**缺数据 ≠ 无人接**。盘口字段根本不存在时不能判硬伤，
            # 否则任何"只给 K 线不给盘口"的数据源都会被误判成 BLOCKED
            # （旧的单点判定没有这个问题，因为它压根不看盘口）。
            passed.append("盘口数据不可得：本项跳过")
        elif bid_v <= 0:
            failed.append("买一量为空：无人接盘")
        else:
            ratio = (bid_v * close / amount) if amount > 0 else None
            metrics["bid_to_amount"] = round(ratio, 6) if ratio is not None else None
            # D11-29：两项**独立判断**。旧写法把它们塞进 if/elif，
            # 一旦「承接薄」命中就再也不检查「卖压」——两个诊断信息丢一个。
            thin = ratio is not None and ratio < t["min_bid_amount_yi"]
            heavy_ask = ask_v > 0 and ask_v > bid_v * 2.5
            if thin:
                failed.append(f"买一承接偏薄（买一额/成交额 {ratio:.5f}）")
            if heavy_ask:
                failed.append(f"卖压明显大于买盘（卖一/买一 = {ask_v / bid_v:.1f}x）")
            if not thin and not heavy_ask:
                passed.append("盘口有承接，卖压不异常")

    # ---- ④ 分时：站稳均价 + 回落有限 ----
    if on["intraday"]:
        series = [p for p in (intraday or []) if _num(p.get("price")) > 0]
        if not series:
            # 分时不可得时不阻塞（靠其他闸门兜底），但明确标注
            passed.append("分时数据不可得：本项跳过")
        else:
            last = series[-1]
            avg = _num(last.get("avg")) or close
            if avg > 0 and close > 0:
                vs = close / avg
                metrics["vs_avg"] = round(vs, 4)
                if vs < t["min_vs_avg"]:
                    failed.append(f"现价 {close:.2f} 低于分时均价 {avg:.2f}"
                                  f"（{(vs - 1) * 100:+.2f}%）：盘中走弱，不追")
            if high > 0:
                dd = (high - close) / high * 100
                metrics["drawdown_from_high_pct"] = round(dd, 3)
                if dd > t["max_drawdown_from_high_pct"]:
                    failed.append(f"自盘中高点 {high:.2f} 回落 {dd:.2f}%"
                                  f"（>{t['max_drawdown_from_high_pct']:g}%）：冲高回落")
                elif not any("分时均价" in f for f in failed):
                    passed.append(f"分时未走弱（距高点回落 {dd:.2f}%）")

    # ---- ⑤ 量能 ----
    if on["volume"]:
        vr = _num(q.get("vol_ratio"))
        if vr > 0:
            metrics["vol_ratio"] = round(vr, 2)
            if vr < t["vol_ratio_min"]:
                failed.append(f"量比 {vr:.2f} 过低（<{t['vol_ratio_min']:g}）：无人关注")
            elif vr > t["vol_ratio_max"]:
                failed.append(f"量比 {vr:.2f} 过高（>{t['vol_ratio_max']:g}）：可能已透支")
            else:
                passed.append(f"量比 {vr:.2f}，量能合理")

    # ---- ⑥ 持续性（核心：防单点误触） ----
    need = int(t["confirm_ticks"])
    confirmed = streak >= need
    if on["persistence"]:
        metrics["streak"] = streak
        metrics["confirm_ticks"] = need
        if in_zone and confirmed:
            passed.append(f"已连续 {streak} 次脉冲站稳区间（需 {need} 次）")
        elif in_zone:
            failed.append(f"刚进入区间（{streak}/{need} 次）：需持续站稳才确认")

    # ---- 汇总成四档 ----
    hard_block = any(("剧本动作" in f) or ("买一量为空" in f) or ("破位" in f) for f in failed)
    if hard_block:
        verdict, headline, advice = BLOCKED, "不满足条件：有硬伤", [
            "硬伤未解除前今天不动：剧本禁止 / 盘口无人接 / 已破区间下沿",
            "不要因为「已经在区间里」就下单——这正是旧实现草率建仓的来源",
        ]
    elif not failed:
        verdict, headline, advice = READY, "可建仓（全部条件已确认）", [
            "只做首笔（≤单票上限一半），不一次打满",
            "止损位按计划执行，跌破不再补仓",
        ]
    elif in_zone and not confirmed and not any(
            k in " ".join(failed) for k in ("低于区间下沿", "高出区间上沿", "距涨停价")):
        verdict, headline, advice = ARMED, f"上膛中：需再站稳 {need - streak} 次", [
            "这是「观察」不是「买入」：等确认信号",
            "若期间回落破下沿或冲高贴涨停，本次上膛作废",
        ]
    elif in_zone:
        # D11-29：价格已经在区间内、却因为「空间/盘口/分时/量能」不过而不建仓 ——
        # 这种情况**必须显式说出来**，否则用户只会看到"区间到了却没信号"，
        # 误以为是系统漏了；而「到涨停才证实」正是它的极端形态。
        verdict, headline, advice = BLOCKED, "在区间内但不满足建仓条件", [
            "以上任一条不满足都不建仓：宁可错过，不做隔夜被套的那一笔",
            "等条件回归再评估；本次不追、不降级买入",
        ]
    else:
        verdict, headline, advice = WAIT, "等待条件", [
            "等价格回到区间内且满足确认条件",
            "不要在冲高时追、不要在破位时接",
        ]

    return GateResult(
        code=code, verdict=verdict, label=VERDICT_LABEL[verdict],
        passed=passed, failed=failed, streak=streak, needed=need,
        headline=headline, advice=advice, metrics=metrics,
    )


# ---------------------------------------------------------------- 状态机


class EntryTracker:
    """逐股维护「连续站稳」计数与「当日作废」标记（D11-29）。

    为什么要它：**撤销比建议更廉价，所以必须让撤销也有代价。**

    - ``tick(code, in_zone)``：每个脉冲调一次，返回累计的连续次数；
    - ``invalidated(code)``：当日是否已作废（触发过 PLAN_STOP / 破位 / 追高拦截）；
    - ``invalidate(code, reason)``：标记作废，之后当天不再给建仓建议；
    - ``reset()``：跨交易日重置。
    """

    def __init__(self) -> None:
        self._streak: dict[str, int] = {}
        self._invalid: dict[str, str] = {}
        self._as_of: str = ""

    def roll(self, as_of: str) -> None:
        """换交易日 → 全部清零（跨日重置是 T+1 语义的一部分）。"""
        if as_of != self._as_of:
            self._as_of = as_of
            self._streak.clear()
            self._invalid.clear()

    def tick(self, code: str, in_zone: bool) -> int:
        """记录一次脉冲；返回**连续**在区间内的次数（离开区间即归零）。"""
        code = str(code)
        if in_zone:
            self._streak[code] = self._streak.get(code, 0) + 1
        else:
            self._streak[code] = 0
        return self._streak[code]

    def streak(self, code: str) -> int:
        return self._streak.get(str(code), 0)

    def bump(self, snapshot: dict) -> None:
        """把一次「脉冲结束后的新快照」整体写回（供 ``_run_monitor`` 使用）。"""
        self._as_of = snapshot.get("as_of", self._as_of)
        self._streak = dict(snapshot.get("streak") or {})
        self._invalid = dict(snapshot.get("invalid") or {})

    def invalidate(self, code: str, reason: str) -> None:
        self._invalid[str(code)] = reason
        self._streak[str(code)] = 0

    def invalidated(self, code: str) -> str | None:
        """当日作废原因；未作废返回 None。"""
        return self._invalid.get(str(code))

    def clear_invalid(self, code: str) -> None:
        self._invalid.pop(str(code), None)

    def snapshot(self) -> dict:
        return {"as_of": self._as_of, "streak": dict(self._streak),
                "invalid": dict(self._invalid)}