"""持仓上下文（P_STOCK_04）：把"这只票我有没有、什么成本、能不能卖"算成事实。

## 为什么单独一个模块

同一个盘面，**持仓与不持仓的结论完全不同**：

| 场景 | 未持仓 | 已持仓 |
|---|---|---|
| 走势转弱 | "回避，不要买" | **"减仓/离场"**（已经拿着了，不能只是回避） |
| 走势转强 | "可考虑，按凯利开仓" | "**加还是不加**"——已有浮盈/浮亏、仓位占比、加仓门槛都要算 |
| 当天破止损 | "停止建仓" | "**T+1 锁定今日卖不掉**"（方案 B 只能次日走） |

旧实现只在事实表末段给了一行"持有 N 股，成本 X，浮盈 Y%"，
提示词里也**完全没有**"你是持仓还是观察"的角色说明，于是模型对持仓票
输出 "avoid（回避）"——用户不知道该干什么。本模块填补这个缺口。

## 三个边界（与全系统口径一致）

1. **止损位是规则给的，不是模型给的**：``stop`` 复刻 ``monitor.evaluate`` 的
   ``max(成本 × (1−分板止损地板), 前5日低点 × 0.995)``，保证「分析里说的止损」
   与「盘中告警响的止损」是同一个数——否则用户会被两套止损价搞乱。
2. **能不能卖由 T+1 决定**：复用 :func:`kagent.live.t1.position_state`，
   不做第二套 T+1 判断（当日建仓无论盈亏都不可能当日卖出）。
3. **本模块只算事实与"建议档"，不下单、不产生买卖指令**：输出的 ``stance``
   是给模型/UI 的**结构提示**，最终动作仍由模型在提示词约束下给出、经校验层把关。

纯函数、无 I/O，可单测。
"""

from __future__ import annotations

from typing import Any

from kagent.data.limit_rules import board_label, cost_stop_pct, trail_profit_pct
from kagent.live.t1 import NONE, TODAY, position_state

# 建议档（stance）——描述「这笔仓位现在该怎么处理」，不是买卖指令
STANCE_NONE = "none"          # 未持仓：观察/开仓视角
STANCE_HOLD = "hold"          # 持有：未触任何减仓条件
STANCE_TIGHTEN = "tighten"    # 收紧：跌破 MA20 或浮盈回撤，减仓观察
STANCE_EXIT = "exit"          # 离场：跌破止损
STANCE_LOCKED = "locked"      # 锁定：当日建仓 T+1 锁住，今日只能规划次日

STANCE_LABEL: dict[str, str] = {
    STANCE_NONE: "未持仓",
    STANCE_HOLD: "持有",
    STANCE_TIGHTEN: "收紧",
    STANCE_EXIT: "离场",
    STANCE_LOCKED: "T+1 锁定",
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def holding_stop(code: str, name: str, cost: float, close: float,
                 lows: list[float]) -> float:
    """持仓止损位（与 ``monitor.evaluate`` 完全同口径）。

    ``max(成本 × (1 − 分板止损地板), 前 5 日低点 × 0.995)``。
    没有 K 线时退化为纯成本止损，保证永远有数。
    """
    c_stop = cost_stop_pct(code, name)
    cost_stop = cost * (1 - c_stop / 100) if cost > 0 else 0.0
    tail = [x for x in (lows or [])[-6:-1] if x and x > 0]
    low_stop = min(tail) * 0.995 if tail else 0.0
    if cost_stop > 0 and low_stop > 0:
        return round(max(cost_stop, low_stop), 2)
    return round(cost_stop or low_stop or (close * 0.9), 2)


def _ma(closes: list[float], n: int) -> float:
    tail = closes[-n:]
    return sum(tail) / len(tail) if len(tail) >= n else 0.0


def build_holding_context(
    code: str,
    name: str,
    quote: dict,
    kline: list[dict] | None,
    holding: dict | None,
    *,
    as_of: str = "",
    holdings: list[dict] | None = None,
    fills: list[dict] | None = None,
    account_value: float = 0.0,
) -> dict:
    """算出某只票的持仓上下文。

    :param holding: 该票的持仓记录（``None`` = 未持仓）。
    :param holdings: 全部持仓（用于 ``position_state`` 的 T+1 判定）。
    :param fills: 成交回单（``bought_at`` 缺失时的兜底依据）。
    :param account_value: 账户总资产（>0 时给出「占账户比例」）。
    :returns: 见 ``to_lines`` / ``to_fact``；键值稳定，UI 与提示词共用。
    """
    code = str(code or "").strip()
    name = str(name or "").strip()
    quote = quote or {}
    kline = kline or []
    close = _f(quote.get("close"))
    chg = _f(quote.get("chg"))
    closes = [_f(b.get("c")) for b in kline]
    lows = [_f(b.get("l")) for b in kline]
    ma20 = _ma(closes, 20)
    prev_low5 = min(lows[-6:-1]) if len(lows) >= 6 else 0.0

    if not holding:
        pos = position_state(code, as_of, holdings, fills)
        return {
            "held": False,
            "code": code, "name": name,
            "stance": STANCE_NONE, "stance_label": STANCE_LABEL[STANCE_NONE],
            "position": pos,
            "close": round(close, 2), "chg": round(chg, 2),
            "ma20": round(ma20, 2),
            "above_ma20": bool(ma20 and close >= ma20),
            "note": "非持仓标的：结论按「买不买 / 等不等」给，不涉及减仓。",
        }

    cost = _f(holding.get("cost"))
    shares = int(_f(holding.get("shares")))
    pnl_pct = (close / cost - 1) * 100 if cost > 0 and close > 0 else 0.0
    stop = holding_stop(code, name, cost, close, lows)
    dist_stop_pct = (close / stop - 1) * 100 if stop > 0 and close > 0 else 0.0
    pnl_amt = (close - cost) * shares if cost > 0 and close > 0 else 0.0
    pos = position_state(code, as_of, holdings or ([holding] if holding else []), fills)
    c_stop = cost_stop_pct(code, name)
    trail_th = trail_profit_pct(code, name)
    board = board_label(code, name)

    # ---- 建议档：只看事实，不做预测 ----
    if pos.get("state") == TODAY:
        stance = STANCE_LOCKED
    elif close > 0 and close <= stop:
        stance = STANCE_EXIT
    elif (ma20 and close < ma20) or (prev_low5 > 0 and close < prev_low5):
        stance = STANCE_TIGHTEN
    elif pnl_pct >= trail_th:
        # 浮盈已达分板「止损上移」线：止损应上移到成本，属收紧而非离场
        stance = STANCE_TIGHTEN
    else:
        stance = STANCE_HOLD

    pct_of_account = (shares * close / account_value * 100) if account_value > 0 else 0.0
    return {
        "held": True,
        "code": code, "name": name,
        "cost": round(cost, 3), "shares": shares,
        "close": round(close, 2), "chg": round(chg, 2),
        "pnl_pct": round(pnl_pct, 2), "pnl_amt": round(pnl_amt, 2),
        "stop": stop, "stop_floor_pct": c_stop,
        "dist_stop_pct": round(dist_stop_pct, 2),
        "ma20": round(ma20, 2),
        "above_ma20": bool(ma20 and close >= ma20),
        "prev_low5": round(prev_low5, 2) if prev_low5 else 0.0,
        "trail_threshold": trail_th,
        "trail_armed": bool(pnl_pct >= trail_th),
        "board": board,
        "pct_of_account": round(pct_of_account, 2),
        "position": pos,
        "sellable": pos.get("sellable"),
        "stance": stance, "stance_label": STANCE_LABEL[stance],
        "bought_at": str(holding.get("bought_at") or ""),
    }


def to_lines(ctx: dict) -> list[str]:
    """人话行——喂给模型的【持仓】段（每行都可被数字白名单扫描）。"""
    if not ctx.get("held"):
        return []
    pos = ctx.get("position") or {}
    lines = [
        f"持有 {ctx['shares']} 股，成本 {ctx['cost']:.3f}，现价 {ctx['close']:.2f}，"
        f"浮盈 {ctx['pnl_pct']:+.2f}%（约 {ctx['pnl_amt']:+.0f} 元）",
        f"建仓日 {ctx.get('bought_at') or '未记录'}，交易状态：{pos.get('label', '')}"
        + (f"（{pos['note']}）" if pos.get("note") else ""),
        f"规则止损位 {ctx['stop']:.2f}（{ctx['board']}·成本 −{ctx['stop_floor_pct']:g}% "
        f"与前 5 日低点取高者），现价距止损 {ctx['dist_stop_pct']:+.2f}%",
    ]
    if ctx.get("ma20"):
        lines.append(f"MA20 = {ctx['ma20']:.2f}，现价"
                     f"{'在 MA20 上方' if ctx['above_ma20'] else '在 MA20 下方'}")
    if ctx.get("trail_armed"):
        lines.append(f"浮盈已超 {ctx['trail_threshold']:g}%：按纪律止损应上移到成本价附近")
    if ctx.get("pct_of_account"):
        lines.append(f"该仓位占账户约 {ctx['pct_of_account']:.1f}%")
    if ctx.get("sellable") is False:
        lines.append("⚠ 当日建仓：T+1 今日不可卖——今日任何「卖出/止损/减仓」都无法执行，"
                     "只能规划次日出场")
    return lines


def to_facts(ctx: dict) -> list[dict]:
    """结构化引用（UI 展示用）：``{field, value, kind}``，不参与白名单已够用的场景。"""
    if not ctx.get("held"):
        return [{"field": "holding", "value": "非持仓", "kind": "fact"}]
    facts = [
        {"field": "cost", "value": f"{ctx['cost']:.3f}", "kind": "fact"},
        {"field": "shares", "value": str(ctx["shares"]), "kind": "fact"},
        {"field": "pnl_pct", "value": f"{ctx['pnl_pct']:+.2f}%", "kind": "derived"},
        {"field": "stop", "value": f"{ctx['stop']:.2f}", "kind": "derived"},
        {"field": "dist_stop_pct", "value": f"{ctx['dist_stop_pct']:+.2f}%", "kind": "derived"},
    ]
    if ctx.get("pct_of_account"):
        facts.append({"field": "pct_of_account", "value": f"{ctx['pct_of_account']:.1f}%",
                      "kind": "derived"})
    return facts


def adjust_view(ctx: dict, action: str) -> list[str]:
    """把模型动作与持仓事实对照，给出**调仓**角度的落地说明（不改 action）。

    模型说 "watch" 但持有→「按止损位持有」；说 "buy" 但未持有→「按入场条件等」。
    这是把结论翻译成「对你这个仓位意味着什么」，不是新的交易指令。
    """
    if not ctx:
        return []
    held = bool(ctx.get("held"))
    stance = ctx.get("stance")
    if not held:
        return {
            "buy": [f"未持仓：按入场条件执行，单票仓位不超 {ctx.get('kelly_cap', '凯利上限')}"],
            "watch": ["未持仓：等入场条件触发再动手，现在不做"],
            "avoid": ["未持仓：回避，不进观察池的买入位"],
            "sell": [],  # 校验层会拦掉「未持仓却 sell」，走到这里说明被校正过
        }.get(action, [])

    if stance == STANCE_LOCKED:
        base = ["T+1 锁定：今日只能等——不补仓、不做 T、止损也无法执行",
                "写下次日预案：低开直接走；高开冲不回成本也走"]
        return base
    if stance == STANCE_EXIT:
        return ["已破规则止损位：按纪律离场，不找理由"] if action == "sell" else [
            "已破规则止损但模型仍不看空：核对止损口径，跌破即减，不宜硬扛"]
    if action == "sell":
        return ["减仓/离场：已有持仓可卖 → 卖出侧可直接执行，离场后不接回"]
    if action == "buy":
        return ["已在持仓中：这里说的是**加仓**，须满足加仓门槛（右侧确认 + 仓位余量）"
                "；不满足则维持原仓不动"]
    if action == "avoid":
        return ["已持仓但模型转回避：不加仓，按止损位管理既有仓位"]
    return [f"{ctx.get('stance_label', '持有')}：维持现有仓位，按止损 {ctx.get('stop')} 管理"]


# ---------------------------------------------------------------- 提示词角色段


def role_block(ctx: dict) -> str:
    """提示词里的【持仓角色】段——明确告诉模型"你是持仓还是观察"。

    这是修"持仓票却被判定为 avoid（回避）"的关键：旧提示词完全没有持仓视角，
    模型自然按"要不要买"来回答，而用户实际需要的是"手里这笔怎么办"。
    """
    if not ctx:
        return ""
    held = bool(ctx.get("held"))
    if not held:
        return (
            "【持仓角色】未持仓标的。请按「要不要买 / 等到什么信号再买」给结论；"
            "**不要**给卖出/减仓建议（你手里没有）。若结论是不做，说清等什么。"
        )
    lines = [
        "【持仓角色】**已持仓**。这份报告是给「手里已经有这笔仓位」的人看的，"
        "不要用回避/观望敷衍——必须回答：持有 / 减仓 / 离场 / 加仓，四选一。",
        f"- 成本 {ctx['cost']:.3f}，浮盈 {ctx['pnl_pct']:+.2f}%，规则止损 {ctx['stop']:.2f}"
        f"（距止损 {ctx['dist_stop_pct']:+.2f}%），仓位约 {ctx.get('pct_of_account') or 0:.1f}%"
        if ctx.get("pct_of_account") else
        f"- 成本 {ctx['cost']:.3f}，浮盈 {ctx['pnl_pct']:+.2f}%，规则止损 {ctx['stop']:.2f}"
        f"（距止损 {ctx['dist_stop_pct']:+.2f}%）",
        "- action 口径：继续持有→watch；减仓或离场→sell；**不建议再加**→avoid（不加仓）；"
        "右侧确认充分、值得加仓→buy（需给出加仓价位与理由）",
        "- 持仓票**不要**因为「不在观察池 / 不追高」就给 avoid 表示回避——"
        "avoid 对持仓的含义是「不加仓」，不是「卖掉」。要卖请用 sell。",
    ]
    if ctx.get("sellable") is False:
        lines.append("- ⚠ 当日建仓 T+1 锁定：今日**卖不掉**。不要给今日止损/减仓的即时指令，"
                     "请写成「次日开盘…」的处置前提，并说明今日做什么（只监控、不补仓、不做 T）。")
    if ctx.get("trail_armed"):
        lines.append(f"- 浮盈已超 {ctx['trail_threshold']:g}%：按纪律止损应上移到成本附近，"
                     "请在 plan.stop_loss 给出上移后的位置并说明理由。")
    if ctx.get("stance") == STANCE_EXIT:
        lines.append("- ⚠ 现价已在规则止损位之下：默认处置是离场，除非你能给出**具体的、可证伪的**"
                     "结构理由说明为什么这次止损应当放宽。")
    return "\n".join(lines)


__all__ = [
    "STANCE_EXIT",
    "STANCE_HOLD",
    "STANCE_LABEL",
    "STANCE_LOCKED",
    "STANCE_NONE",
    "STANCE_TIGHTEN",
    "adjust_view",
    "build_holding_context",
    "holding_stop",
    "role_block",
    "to_facts",
    "to_lines",
]