"""交易计划层（action）：把「看什么」变成「买什么 / 什么价 / 买多少 / 什么时候卖」。

输入：真实快照 + 挂起判断卡 + 个股详情（K 线/筹码）+ 用户持仓。
输出（全部可追溯到字段或公式）：

- ``windows``：**下一交易日**五个时段的「看什么 / 做什么 / 不做什么」
  （竞价 9:15–9:25 / 开盘 9:30–10:00 / 盘中 10:00–14:00 / 尾盘 14:00–14:57 / 收盘）；
- ``plans``：标的级计划（触发条件、买点区间、止损、目标、盈亏比、仓位、证伪条件）；
- ``holdings``：持仓的卖出侧（浮盈、止损距离、动作建议）；
- ``gaps``：这张计划**还缺什么数据**（竞价量、炸板率实时值、账户资金等），不藏着。

硬边界：只做多、只输出建议；仓位按「单笔风险 1%」估算，不接账户、不下单。
"""

from __future__ import annotations

import statistics
from datetime import datetime

from kagent.data.limit_rules import (
    CHASE_OPEN_MAX_PCT,
    board_label,
    chase_open_max,
    cost_stop_pct,
    is_limit_up,
    max_stop_pct,
    trail_profit_pct,
)
from kagent.live.service import next_trading_day, session_phase
from kagent.live.t1 import position_state

# 仓位与风险预算（可调；与 plan §6.2 / R3 一致）
TOTAL_CAP = 0.60        # 情绪高潮态总仓位上限
SINGLE_CAP = 0.20       # 单票上限
RISK_PER_TRADE = 0.01   # 单笔风险（账户净值 %）
STOP_ATR = 1.5          # 止损 = 1.5 ATR


def _ma(vals: list[float], n: int) -> float:
    if not vals:
        return 0.0
    seg = vals[-n:]
    return sum(seg) / len(seg)


def _atr(bars: list[dict], n: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return statistics.mean(trs[-n:]) if trs else 0.0


def _limits() -> dict:
    return {
        "total_cap": TOTAL_CAP,
        "single_cap": SINGLE_CAP,
        "risk_per_trade": RISK_PER_TRADE,
        "stop_atr": STOP_ATR,
        "note": "仓位 = min(单票上限, 单笔风险 / 止损幅度)；不含杠杆、不做空",
    }


# ------------------------------------------------------------------ 时段

def _window_states(phase: str) -> list[str]:
    """五个时段相对「现在」的状态：done / now / next / later。"""
    order = ["AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW", "CLOSE_JOURNAL"]
    if phase in order:
        i = order.index(phase)
        return ["done" if k < i else "now" if k == i else "next" if k == i + 1 else "later"
                for k in range(5)]
    # 收盘后/周末：全部算「下一交易日待执行」，第一个是 next
    return ["next"] + ["later"] * 4


def build_windows(snap: dict, cards: list[dict]) -> list[dict]:
    b = snap["breadth"]
    liq = snap["liquidity"]
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    kc = idx.get("000688", {})
    cyb = idx.get("399006", {})
    spread = snap["size_bias"]["spread"]
    hot = snap.get("hot_concepts") or [{"name": "主线", "limit_ups": 0}]
    from kagent.live import roles as role_rules

    _ml = role_rules.resolve_market_leaders(snap)
    lead = _ml[0] if _ml else {"name": "情绪龙头（未确认）", "chg": 0.0}
    main = hot[0]
    main_limit_ups = int(main.get("limit_ups") or 0)
    verify_lu = max(6, int(main_limit_ups * 0.4))
    limit_floor = int(b["limit_up"] * 0.6)
    fail_rate = b.get("fail_rate")
    fail_txt = (f"{float(fail_rate):.0%}" if isinstance(fail_rate, (int, float))
                else "待采集（盘中）")
    same_time_ratio = liq.get("ratio_same_time", liq.get("same_time_ratio"))
    try:
        same_time_ratio = float(same_time_ratio)
    except (TypeError, ValueError):
        same_time_ratio = None
    phase, _ = session_phase()
    states = _window_states(phase)

    return [
        {
            "id": "auction", "label": "竞价", "time": "09:15–09:25", "state": states[0],
            "goal": "决定今天开不开仓、开多大",
            "look": [
                {"k": f"{main['name']}高开家数", "v": "待采集", "target": "≥50%", "state": "pending"},
                {"k": f"{lead['name']} 高开", "v": "待采集", "target": "0%~3%，量比≥1.2", "state": "pending"},
                {"k": "昨日涨停溢价", "v": "待采集", "target": ">0 才有接力", "state": "pending"},
            ],
            "do": [
                f"高开家数 ≥50% 且 {lead['name']} 高开 0~3% 有量 → 按计划开首笔（≤单票上限的一半）",
                f"高开 40%~50% → 只做观察池核心，不加新标的",
                f"高开 <40% 或情绪龙头低开 → 今天不开新仓，持仓按止损位管理",
            ],
            "avoid": [
                "不追高开超过分板溢价被吃线的票（主板 >{main:g}% / 创业·科创 >{gem:g}% / 北交 >{bj:g}% / ST >{st:g}%，隔夜溢价已被吃掉）".format(
                    main=CHASE_OPEN_MAX_PCT["MAIN"], gem=CHASE_OPEN_MAX_PCT["GEM"],
                    bj=CHASE_OPEN_MAX_PCT["BJ"], st=CHASE_OPEN_MAX_PCT["ST"]),
                "不在竞价阶段满仓（9:30 后还有一次分歧检验）",
            ],
            "gaps": ["板块高开家数 / 情绪龙头竞价已接入（见竞价面板）；竞价量比仍需昨日同期数据"],
        },
        {
            "id": "open30", "label": "开盘 30 分钟", "time": "09:30–10:00", "state": states[1],
            "goal": "验证抱团是否延续，决定加仓还是撤退",
            "look": [
                {"k": f"{main['name']}板块涨停", "v": f"当前 {main_limit_ups} 家", "target": f"≥{verify_lu} 家", "state": "baseline"},
                {"k": "炸板率", "v": fail_txt, "target": "≤20%，>25% 证伪",
                 "state": "live" if fail_txt != "待采集（盘中）" else "pending"},
                {"k": "情绪龙头封板时间", "v": "待采集", "target": "不晚于昨日", "state": "pending"},
            ],
            "do": [
                f"板块涨停 ≥{verify_lu} 家且炸板率 ≤20% → 抱团延续，可加第二笔",
                "炸板率 >25% 或板块涨停腰斩 → 有持仓则减半；空仓则停止开新仓、等待",
                f"涨停家数跌破 {limit_floor} → 过热判断采信，仓位上限降到 40%",
            ],
            "avoid": ["不在 9:45 前追高（首波冲高最常见的诱多点）"],
            "gaps": ["需要盘中触板样本才能算真实炸板率（当前派生口径）"],
        },
        {
            "id": "intraday", "label": "盘中", "time": "09:30–15:00（含做 T）", "state": states[2],
            "goal": "盯风格切换与诱多诱空；做 T 全天盘中可做（09:30–15:00）",
            "look": [
                {"k": "中证1000 − 上证50", "v": f"今日 {spread:+.2f}pct", "target": "≥1pct 持续 30 分钟=风格未变", "state": "baseline"},
                ({"k": "两市成交同比（同时点）", "v": f"今日 {same_time_ratio:.2f}x",
                  "target": "10:30 ≥0.9x", "state": "live"}
                 if same_time_ratio is not None else
                 {"k": "两市成交（累计/前5日全天均）", "v": f"今日 {liq['ratio']:.2f}x",
                  "target": "非同时点，盘中不设目标", "state": "baseline"}),
                {"k": "异动板块数", "v": "待采集", "target": "≥3 只同时异动才算切换", "state": "pending"},
            ],
            "do": [
                "结构维度 + 资金维度同时恶化 → 才承认风格切换（单一维度记待定）",
                "跌破关键位但缩量、情绪龙头弱而中军稳 → 诱空，不砍在坑里",
                "突破关键位但 5 分钟量能萎缩 → 诱多，不加仓",
                "做 T 全天可做（09:30–15:00）：按分时均线偏离高抛低吸，仓位 ≤1/3、当日了结；加速市不做反 T，退潮市不做正 T",
            ],
            "avoid": ["不因为单条消息面加减仓（公告只进 LLM 归类，不进规则引擎）", "做 T 不等于可以开新仓——只动已有持仓"],
            "gaps": ["需要 30 分钟级异动计数（Sentinel 实时流），当前为收盘快照"],
        },
        {
            "id": "tail", "label": "尾盘", "time": "14:00–15:00", "state": states[3],
            "goal": "尾盘收尾：决定留不留过夜（做 T 全天可做；未了结的 T 仓必须平掉）",
            "look": [
                {"k": "持仓浮盈 / 止损距离", "v": "见下方持仓卡", "target": "跌破止损无条件走", "state": "live"},
                {"k": "涨停家数变化", "v": f"今日 {b['limit_up']} 家", "target": "尾盘不炸=拥挤", "state": "baseline"},
                {"k": "明日预期", "v": "看竞价再定", "target": "不留满仓过夜", "state": "pending"},
            ],
            "do": [
                "做 T 必须当日了结、仓位 ≤1/3、且设好证伪（放量突破则 T 飞不追）",
                "加速行情不做反 T；退潮行情不做正 T",
                "浮盈 >15% 的持仓，止损上移到成本价",
            ],
            "avoid": ["不在尾盘 5 分钟冲动开新仓（无法承受隔夜跳空）"],
            "gaps": ["做 T 需要分时均线偏离实时值（当前只有日线/收盘分时）"],
        },
        {
            "id": "close", "label": "收盘", "time": "15:00 后", "state": states[4],
            "goal": "复盘今天做对没有，明天改什么",
            "look": [
        {"k": "结构参考（仅参考，非动作）", "v": snap["structure"]["type"], "target": "与盘中判断是否一致", "state": "live"},
                {"k": "涨停 / 跌停", "v": f"{b['limit_up']} / {b['limit_down']}", "target": "环比变化", "state": "baseline"},
                {"k": "判断命中", "v": "待验证（明日 09:15）", "target": "4 条挂起判断逐条打勾", "state": "pending"},
            ],
            "do": [
                "把今天的执行和计划对照：有没有预案外交易、有没有该止损没止损",
                "更新观察池：掉出主线的删掉，新进 ≥3 只异动的加入",
                "把证伪的判断标 ❌，命中的标 ✅（徽章只由验证 Agent 写）",
            ],
            "avoid": ["不用结果好坏评价决策质量（好亏/坏赢都要单独记）"],
            "gaps": ["需要成交回单才能算真实执行偏差（当前无券商接口）"],
        },
    ]


# ------------------------------------------------------------------ 标的计划

def _stance(leader: dict, cards: list[dict]) -> tuple[str, str]:
    chg = leader.get("chg", 0.0)
    overheat = next((c for c in cards if c["agent"] == "RiskAgent"), None)
    # D7-16：涨停判定分板（旧版写死 chg≥19 只对 20cm 板成立，主板涨停会被漏判）
    if is_limit_up(str(leader.get("code", "")), leader.get("name", ""), chg):
        return "只做竞价确认", "今日已涨停，次日开盘价决定一切，不追高开"
    if overheat and overheat["confidence"] >= 0.75:
        return "轻仓试错", "情绪高潮态，单票仓位打七折"
    if leader.get("main_net_yi", 0) < 0 and chg > 0:
        return "观察", "价涨但主力净流出，资金背离"
    return "可计划", "量价与资金同向"


def build_plan(leader: dict, stock: dict, cards: list[dict]) -> dict:
    q = stock["quote"]
    bars = stock.get("kline") or []
    chip = stock.get("chip") or {}
    closes = [b["c"] for b in bars]
    highs = [b["h"] for b in bars]
    lows = [b["l"] for b in bars]
    close = q["close"] or (closes[-1] if closes else 0.0)
    atr = _atr(bars) or close * 0.03
    ma5, ma20 = _ma(closes, 5), _ma(closes, 20)
    prev_high5 = max(highs[-6:-1]) if len(highs) >= 6 else close
    prev_low5 = min(lows[-6:-1]) if len(lows) >= 6 else close * 0.95

    # D7-16：分板阈值——溢价被吃线 / 止损幅度封顶（主板 8%、创业·科创 12%、北交 15%）
    code = str(leader.get("code", ""))
    name = leader.get("name", "")
    bl = board_label(code, name)
    chase_max = chase_open_max(code, name)
    stop_cap = max_stop_pct(code, name) / 100

    # 买点：次日竞价 0~+3%（不追高）；第二买点=突破今高后回踩
    high_today = q.get("high") or (highs[-1] if highs else close)
    entry_lo = round(close * 0.995, 2)
    entry_hi = round(close * 1.03, 2)
    entry = round((entry_lo + entry_hi) / 2, 2)

    # 止损：1.5×ATR，但风险按分板封顶；若 5 日低点在封顶幅度以内则用更紧的结构位
    atr_stop = max(entry - STOP_ATR * atr, entry * (1 - stop_cap))
    struct_stop = prev_low5 * 0.995
    stop = round(max(atr_stop, struct_stop) if struct_stop > entry * 0.90 else atr_stop, 2)
    if stop >= entry:
        stop = round(entry * 0.95, 2)
    stop_pct = min(max((entry - stop) / entry, 0.005), stop_cap)
    r = entry - stop

    target1 = round(entry + 2 * r, 2)
    target2 = round(entry + 3 * r, 2)
    rr = round((target1 - entry) / r, 2) if r > 0 else 0.0
    size = round(min(SINGLE_CAP, RISK_PER_TRADE / stop_pct), 3)

    stance, why = _stance(leader, cards)
    j1 = cards[0] if cards else None
    return {
        "plan_source": "active_amount_leaders",
        "plan_source_label": "成交额活跃股计划（非龙头）",
        "code": leader["code"],
        "name": leader["name"],
        "chg": leader["chg"],
        "close": close,
        "board": bl,
        "chase_max": chase_max,
        "stance": stance,
        "stance_reason": why,
        "entry": {
            "trigger": f"次日竞价高开 0~+3%，且量比 ≥1.2；高开 >{chase_max:g}% 放弃",
            "zone": [entry_lo, entry_hi],
            "basis": f"今收 {close:.2f} ±3%；不追隔夜溢价（{bl}溢价被吃线 {chase_max:g}%）",
        },
        "add": {
            "trigger": f"开盘 30 分钟突破今高 {high_today:.2f} 后回踩不破，且量能不过分放大",
            "zone": [round(high_today * 1.005, 2), round(high_today * 1.02, 2)],
            "basis": "突破-回踩是持续形态的第二买点；回踩跌破今高即作废",
        },
        "stop": {"price": stop, "pct": round(-stop_pct * 100, 2),
                 "basis": f"max(买点 −1.5×ATR({atr:.2f}), 买点×{1 - stop_cap:.2f})，结构位 {struct_stop:.2f}（{bl}封顶 {stop_cap * 100:g}%）"},
        "target": {"t1": target1, "t2": target2, "basis": "T1=2R 或 5 日高点；T2=3R 或 90% 筹码上沿"},
        "rr": rr,
        "size": {"pct": size, "risk_pct": RISK_PER_TRADE,
                 "basis": f"风险 1% ÷ 止损 {stop_pct * 100:.1f}% = {size * 100:.0f}%，封顶 {SINGLE_CAP * 100:.0f}%"},
        "falsify": [
            f"竞价高开 >{chase_max:g}% → 不追（{bl}溢价被吃线）",
            f"跌破 {stop:.2f}（{(-stop_pct) * 100:.1f}%）→ 止损离场",
            f"{leader.get('sector') or '板块'}涨停数腰斩 → 放弃计划",
        ],
        "window": "auction → open30",
        "evidence": [
            f"今日 {leader['chg']:+.2f}%，成交 {leader['amount_yi']:.2f} 亿，换手 {leader['turnover']:.2f}%",
            f"主力净流入 {leader['main_net_yi']:+.2f} 亿",
            f"ATR14 {atr:.2f}，MA5 {ma5:.2f}，MA20 {ma20:.2f}",
            f"筹码峰 {chip.get('peak', 0):.2f}，获利盘 {chip.get('profit_ratio', 0) * 100:.0f}%",
        ],
        "gaps": [
            "缺次日竞价量比 / 高开家数（9:15 实时数据）",
            "仓位按「单笔风险 1%」估算，未接账户资金",
        ],
        "judgement_id": j1["id"] if j1 else None,
    }


# ------------------------------------------------------------------ 持仓

def _holding_action(h: dict, q: dict, prev_low5: float, ma20: float) -> tuple[str, str]:
    code = str(h.get("code", ""))
    name = str(h.get("name", ""))
    cost = h["cost"]
    close = q["close"]
    pnl = (close / cost - 1) * 100 if cost else 0.0
    # D7-16：成本止损地板与浮盈上移线分板（主板 −6%/+15%，创业·科创 −9%/+20%）
    c_stop = cost_stop_pct(code, name)
    trail = trail_profit_pct(code, name)
    stop = max(cost * (1 - c_stop / 100), prev_low5 * 0.995)
    if close <= stop:
        return "止损离场", f"跌破止损位 {stop:.2f}（成本 −{c_stop:g}% 与 5 日低点取高者）"
    if close < ma20:
        return "减半观察", f"跌破 MA20 {ma20:.2f}，趋势转弱但未到止损"
    if pnl >= trail:
        return "持有 + 止损上移", f"浮盈 {pnl:+.1f}% ≥{trail:g}%，止损上移到成本 {cost:.2f}"
    return "持有", f"浮盈 {pnl:+.1f}%，止损 {stop:.2f}（距现价 {(stop / close - 1) * 100:+.1f}%）"


def build_holding(h: dict, stock: dict) -> dict:
    q = stock["quote"]
    bars = stock.get("kline") or []
    lows = [b["l"] for b in bars]
    closes = [b["c"] for b in bars]
    prev_low5 = min(lows[-6:-1]) if len(lows) >= 6 else q["close"] * 0.95
    ma20 = _ma(closes, 20)
    action, reason = _holding_action(h, q, prev_low5, ma20)
    cost, shares = h["cost"], h["shares"]
    # 盘前行情源给 close=0：此时算 (0/cost-1) = -100%，持仓会显示"浮亏 -100%"。
    # 没有行情 ≠ 归零，这里保持 0 并用 no_quote 标出来，前端显示「待开盘」。
    no_quote = q["close"] <= 0
    pnl_pct = (q["close"] / cost - 1) * 100 if (cost and not no_quote) else 0.0
    c_stop = cost_stop_pct(str(h.get("code", "")), str(h.get("name", "")))
    return {
        "code": h["code"],
        "name": h.get("name") or stock.get("name") or h["code"],
        "cost": cost,
        "shares": shares,
        "close": q["close"],
        "pnl_pct": round(pnl_pct, 2),
        "no_quote": no_quote,
        "pnl_amount": round((q["close"] - cost) * shares, 2),
        "value": round(q["close"] * shares, 2),
        "stop": round(max(cost * (1 - c_stop / 100), prev_low5 * 0.995), 2),
        "ma20": round(ma20, 2),
        "action": action,
        "reason": reason,
        "bought_at": h.get("bought_at") or "",
        "falsify": ["跌破止损位即执行，不找理由", "板块涨停数腰斩 → 先减半"],
        "window": "tail",
    }


# ------------------------------------------------------------------ 汇总

def build_action(snap: dict, cards: list[dict], stock_fn, holdings: list[dict],
                 fills: list[dict] | None = None) -> dict:
    phase, note = session_phase()
    windows = build_windows(snap, cards)
    plans = []
    fills = fills or []
    as_of = snap.get("as_of") or ""
    # W3：这批候选是**成交额活跃股**（active_amount_leaders），不是全市场情绪龙头。
    # 计划名称与来源都明确标注；不能再把 leaders[0] 当龙头来发计划。
    for leader in (snap.get("active_amount_leaders") or snap.get("leaders") or [])[:3]:
        try:
            stock = stock_fn(leader["code"])
        except Exception as exc:  # noqa: BLE001 - 单票取数失败不影响整体
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.action:352', exc, kind="degraded")
            continue
        plan = build_plan(leader, stock, cards)
        plan["_stock"] = stock  # 供策略层取 pre_close / 买一量等字段，交付前再剥离
        code = plan["code"]
        today_fills = [f for f in fills
                       if str(f.get("code")) == code and (not f.get("date") or f["date"] == as_of)]
        buys = [f for f in today_fills if f.get("side") == "buy"]
        plan["execution"] = {
            "status": "executed" if buys else "pending",
            "fills_n": len(today_fills),
            "avg_price": round(sum(float(f["price"]) * int(f["shares"]) for f in buys)
                               / max(sum(int(f["shares"]) for f in buys), 1), 2) if buys else None,
        }
        # D7-17：T+1 门控——t1/t2 文本按「未建仓 / 当日建仓 / T-1 建仓」三分支
        pos = position_state(code, as_of, holdings, fills)
        plan["position"] = {k: pos[k] for k in ("state", "label", "since", "sellable", "note")}
        stop_p = plan["stop"]["price"]
        entry_lo, entry_hi = plan["entry"]["zone"]
        chase_max = plan["chase_max"]
        if pos["state"] == "today":
            plan["t1"] = (
                f"T+1：当日已建仓（T+1 锁定，今日不可卖）→ 今天跌破 {stop_p:.2f} 也卖不掉；"
                f"不补仓、不做 T，规划次日开盘出场（低开直接走，高开冲不回成本反弹也走）"
            )
            plan["t2"] = (
                f"T+2：明日起可卖——开盘跌破止损 {stop_p:.2f} 直接离场；"
                f"反弹回成本上方先减半；浮盈 ≥5% 止损上移成本"
            )
        elif pos["state"] == "earlier":
            plan["t1"] = (
                f"T+1：已于 {pos['since']} 建仓（今日可卖）——跌破止损 {stop_p:.2f} 离场；"
                f"高开 ≥{entry_hi:.2f} 不追；回踩 {entry_lo:.2f} 附近可按计划加；"
                f"满足分时偏离可做 T（当日了结、≤1/3 仓）"
            )
            plan["t2"] = "T+2：浮盈 ≥5% 止损上移成本；跌破 MA5 减半；加速后首阴先减半"
        elif pos["state"] == "unknown":
            plan["t1"] = (
                f"T+1：已建仓但未记录建仓日期——按可卖处理：跌破止损 {stop_p:.2f} 离场；"
                f"若实为当日建仓则 T+1 今日卖不掉，请补录持仓日期"
            )
            plan["t2"] = "T+2：浮盈 ≥5% 止损上移成本；跌破 MA5 减半；加速后首阴先减半"
        else:  # none：未建仓
            plan["t1"] = (
                f"T+1：未执行（未建仓）→ 同一触发条件仍有效（竞价 0~+3% 且量比≥1.2），只做确认不追；"
                f"若出现卖出信号（高开 >{chase_max:g}% 或跌破 {stop_p:.2f}）→ 停止建仓、计划作废"
            )
            plan["t2"] = "T+2：连续两日未触发 → 计划作废，按新结构重新生成"
        plans.append(plan)

    hs = []
    for h in holdings:
        try:
            hp = build_holding(h, stock_fn(h["code"]))
            pos = position_state(hp["code"], as_of, holdings, fills)
            hp["position"] = {k: pos[k] for k in ("state", "label", "since", "sellable", "note")}
            if pos["state"] == "today":
                hp["t1"] = (
                    f"T+1：当日建仓（T+1 锁定，今日不可卖）——跌破止损 {hp['stop']:.2f} 今天无法执行；"
                    f"不补仓，规划次日开盘出场"
                )
            elif pos["state"] == "unknown":
                hp["t1"] = (
                    f"T+1：建仓日期未记录，按可卖处理——跌破止损 {hp['stop']:.2f} 离场；"
                    f"浮盈 ≥{trail_profit_pct(hp['code'], hp['name']):g}% 止损上移到成本 {hp['cost']:.2f}"
                )
            else:
                hp["t1"] = (
                    f"T+1（{pos['label']}）：跌破止损 {hp['stop']:.2f} 离场；"
                    f"浮盈 ≥{trail_profit_pct(hp['code'], hp['name']):g}% 止损上移到成本 {hp['cost']:.2f}"
                )
            hp["t2"] = f"T+2：跌破 MA20 {hp['ma20']:.2f} 减半；板块涨停腰斩先减半"
            hs.append(hp)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.action:427', exc, kind="degraded")
            continue

    executable = [p for p in plans if p["stance"] in ("可计划", "轻仓试错", "只做竞价确认")]
    b = snap["breadth"]
    return {
        "plan_source": {
            "key": "active_amount_leaders",
            "label": "成交额活跃股计划（非龙头）",
        },
        "as_of": snap.get("as_of"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "phase": phase,
        "phase_note": note,
        "next_trading_day": next_trading_day(),
        "summary": {
            "stance": "只做确认，不追高" if snap["structure"]["type"] == "情绪高潮" else "按计划执行",
            "executable": len(executable),
            "max_new_positions": min(2, len(executable)),
            "max_total": TOTAL_CAP,
            "headline": (
                f"明日先看竞价：{windows[0]['look'][0]['k']} ≥50% 才开首笔；"
                f"今日涨停 {b['limit_up']} 家、量能 {snap['liquidity']['ratio']:.2f}x，"
                f"结构为{snap['structure']['type']}，不适合满仓过夜。"
            ),
        },
        "windows": windows,
        "plans": plans,
        "holdings": hs,
        "limits": _limits(),
        "gaps": [
            "竞价/盘中实时数据（9:15 竞价、炸板率、异动计数）尚未接入，相关读数为 pending",
            "没有账户资金与成交回单：仓位按风险百分比估算，执行偏差无法自动核对",
            "只支持做多与做 T 建议，不接券商下单",
        ],
    }
