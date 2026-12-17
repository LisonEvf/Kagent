"""盘中实时告警：把「计划里的阈值」变成会自己响的事件。

两层：
- ``evaluate``：纯函数，输入快照/判断卡/持仓/计划/回单/个股行情，输出告警列表（可单测）；
- ``AlertHub``：进程内告警环 + 后台轮询（分时段节奏见 ``pulse.py``），配合
  ``/api/v2/stream`` SSE 推给前端。

规则（全部来自 action/judgement 里已经公示过的阈值，不新增判断）：
1. 持仓跌破止损 → danger ``HOLDING_STOP``；**当日建仓**（T+1 锁定）→ danger ``T1_TRAP``（被骗）
2. 持仓跌破 MA20 → warn ``HOLDING_MA20``
2.1 持仓级主动预警（P_STOCK_04，全部**早于**止损，给用户反应时间）：
   - 现价距止损 ≤ 半个止损地板 → warn ``HOLDING_NEAR_STOP``
   - 浮盈曾达分板止盈线、现已回吐 ≥ 1/3，且低于日内高点 3% → warn ``HOLDING_PROFIT_GIVEBACK``
   - 浮盈 ≥ 止盈线且当日涨幅 ≥ 延伸线 → warn ``HOLDING_ADD_OVERHEAT``（**不许追着加仓**）
   - 所属板块当日 ≤ −3% 而个股未跌破 MA20 → warn ``HOLDING_SECTOR_RETREAT``
   - 14:30 后满足减半条件且当日可卖 → warn ``HOLDING_TAIL_EXIT``（最后一次执行机会）
3. 分时偏离 ≥ 分板阈值且量能衰减 → warn ``T_OVERHEAT``（反T 机会）
4. 分时偏离 ≤ −分板阈值且量能衰减 → warn ``T_OVERSOLD``（正T 机会）
5. 上涨占比 <30% → danger ``BREADTH_COLLAPSE``
6. 创业板单日 ≤−2% → warn ``INDEX_DROP``
7. 计划标的（D7-16/17）：
   - 未建仓 + 高开超过分板「溢价被吃」线 → warn ``PLAN_CHASE_OFF``（停止建仓）
   - 未建仓 + 现价跌破计划止损 → warn ``PLAN_STOP``（停止建仓、计划作废）
   - 当日建仓 + 上述任一卖出信号 → danger ``T1_TRAP``（被骗：T+1 今日卖不掉）

分板阈值（D7-16）：止损地板 / 做 T 偏离取自 ``kagent.data.limit_rules``，
创业板/科创板/北交所不再套用主板的固定百分比。
T+1 门控（D7-17）：每条卖出侧告警都带 ``t1`` 字段（建仓状态 + 行动清单），
由 ``kagent.live.t1`` 纯函数生成。

去重：同 ``kind + code`` 30 分钟内只推一次（plan §5.1 防轰炸）。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from kagent.data.limit_rules import (
    board_label,
    chase_open_max,
    cost_stop_pct,
    extend_line_pct,
    t_dev_pct,
    trail_profit_pct,
)
from kagent.data.limit_rules import (
    is_limit_up as _is_limit_up,
)
from kagent.live import entry_gate
from kagent.live.auction import intraday_t
from kagent.live.service import session_phase
from kagent.live.t1 import TODAY, position_state, sell_gate
from kagent.rules.thresholds import threshold_config


def gate_advice(gate) -> dict:
    """把 :class:`entry_gate.GateResult` 转成告警的 ``t1`` 结构（UI 直接展示）。"""
    return {
        "state": "none",
        "headline": gate.headline,
        "advice": list(gate.advice),
        "verdict": gate.verdict,
        "streak": gate.streak,
        "needed": gate.needed,
        "failed": list(gate.failed),
    }

# Area 7 §7.3.5：告警去重动态窗口（按类型调整）
DEDUP_WINDOWS: dict[str, int] = {
    "HOLDING_STOP": 1 * 60,       # 持仓止损需即时响应
    "T1_TRAP": 1 * 60,            # T+1 被骗紧急处置
    # P_STOCK_04 新增的持仓级预警（都早于止损，属于「还有时间反应」的窗口）
    "HOLDING_NEAR_STOP": 8 * 60,      # 接近止损：提醒但不轰炸
    "HOLDING_PROFIT_GIVEBACK": 20 * 60,  # 浮盈回撤：止盈纪律，慢频
    "HOLDING_ADD_OVERHEAT": 15 * 60,  # 加仓过热：拦住"涨了就追着加"
    "HOLDING_SECTOR_RETREAT": 20 * 60,  # 板块退潮：中频
    "HOLDING_TAIL_EXIT": 10 * 60,     # 尾盘决策窗：当日最后一次执行机会
    "BREADTH_COLLAPSE": 5 * 60,   # 全市场风险预警
    "T_OVERHEAT": 5 * 60,         # 做T过热
    "T_OVERSOLD": 5 * 60,         # 做T超卖
    "bull_trap": 5 * 60,          # 诱多窗口短
    "bear_trap": 5 * 60,          # 诱空窗口短
    "CHASE_OFF": 5 * 60,          # 追高拦截
    "STOP": 5 * 60,               # 计划失效
    # 建仓信号：买点机会需及时但不刷屏。10 分钟足够覆盖一轮回踩确认，
    # 又不会在区间内反复震荡时每次脉冲都推一条。
    "PLAN_ENTRY": 10 * 60,
    # 等回踩提示：更长的静默期，避免"高于区间"时每轮都提醒
    "PLAN_WAIT_PULLBACK": 30 * 60,
    # 候选雷达（L1，只读观察）：新进/进入买点区是提示，不是买入建议。
    "CANDIDATE_NEW": 60 * 60,
    "CANDIDATE_ENTER_ZONE": 15 * 60,
    "structure_alert": 15 * 60,   # 结构异动中等频率
    "flow_alert": 15 * 60,        # 资金背离中等频率
    "accelerate": 10 * 60,        # 加速趋势判断
    "retreat": 10 * 60,           # 退潮趋势判断
    "style_shift": 30 * 60,       # 风格切换宏观判断
    # 数据质量：快照降级说明「当前看到的可能是旧数据或残缺数据」，
    # 这条必须持续可见（不随窗口消失），否则用户会把「没告警」读成「没风险」。
    "DATA_DEGRADED": 10 * 60,
}
DEDUP_DEFAULT_S = 15 * 60  # 未注册类型的默认窗口


def _mk(kind: str, level: str, code: str, name: str, title: str, subtitle: str,
        why: list[str], confidence: float, need_confirm: bool = True,
        t1: dict | None = None, dedup_key: str = "") -> dict:
    """构造一条告警。

    :param dedup_key: 可选的去重标识（缺省用 ``kind:code``）。市场级告警没有
        ``code``，多个同类告警（如 6 个指数各自破位）会挤进同一个 key 而只剩一条；
        需要逐条区分的场景显式传入。
    """
    alert = {
        "id": f"LA-{kind}-{code or 'MKT'}-{int(time.time())}",
        "level": level,
        "kind": kind,
        "code": code,
        "name": name,
        "title": title,
        "subtitle": subtitle,
        "why": why,
        "judgement_id": None,
        "dedup_key": dedup_key or f"{kind}:{code or 'MKT'}",
        "confidence": round(confidence, 2),
        "need_confirm": need_confirm,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "actions": ["open_chart", "accept", "ignore"] if code else ["accept", "ignore"],
    }
    if t1:
        alert["t1"] = t1
    return alert


def _sector_chg(stock: dict, snap: dict) -> float | None:
    """个股所属板块的当日涨跌（%），取行业/概念中**最弱**的那个。

    取最弱而不是最强：持仓预警关心的是"我这条线的逻辑是否正在塌"，
    用户持有的是具体板块，最强的那个通常不是他押注的那条线。
    拿不到板块数据时返回 ``None``（宁可少报，不误报）。
    """
    sec = (stock or {}).get("sector") or {}
    names = set(str(x) for x in (sec.get("industry") or []))
    names |= set(str(x) for x in (sec.get("concepts") or [])[:8])
    if not names:
        return None
    worst: float | None = None
    for key in ("industries", "concepts"):
        for b in (snap or {}).get(key) or []:
            nm = str(b.get("name") or "")
            chg = b.get("chg")
            if nm in names and chg is not None:
                v = float(chg)
                worst = v if worst is None else min(worst, v)
    return worst


def _holding_watch_alerts(*, code: str, name: str, h: dict, stock: dict, q: dict,
                          cost: float, stop: float, c_stop: float, ma20: float,
                          prev_low5: float, pos: dict, at_limit: bool,
                          sector_retreat: float | None,
                          now_hm: str | None = None) -> list[dict]:
    """持仓级**主动性**预警（P_STOCK_04）——都是"还没到止损，但该动手了"的信号。

    与既有的 ``HOLDING_STOP``（破了才响）互补：用户要的是"提前知道"，而不是
    "跌穿了才收到消息"。全部按规则阈值判定，不做方向预测：

    - ``HOLDING_NEAR_STOP``      距止损 ≤ 半个止损地板 → 提前想好怎么走
    - ``HOLDING_PROFIT_GIVEBACK``浮盈曾达止盈线又回吐 → 止盈纪律（落袋/上移止损）
    - ``HOLDING_ADD_OVERHEAT``   已浮盈且当日 rushing → **不许追着加仓**
    - ``HOLDING_SECTOR_RETREAT`` 板块退潮而个股还没破位 → 提前减半
    - ``HOLDING_TAIL_EXIT``      尾盘窗口内满足减半条件且可卖 → 当日最后机会

    所有卖出侧建议统一经 :func:`sell_gate` 做 T+1 门控——当日建仓的票
    无论信号多急，都只能变成「次日处置」话术。
    """
    out: list[dict] = []
    close = float(q.get("close") or 0)
    if close <= 0 or cost <= 0:
        return out
    pnl_pct = (close / cost - 1) * 100
    trail_th = trail_profit_pct(code, name)
    sellable = pos.get("sellable")
    t1_note = "" if sellable is not False else "·当日建仓 T+1 锁定，以下为次日预案"

    # ---- ① 接近止损（还没破，但空间不够了）----
    if stop > 0 and close > stop:
        room_pct = (close / stop - 1) * 100
        near_frac = float(threshold_config("monitor.holding.near_stop_frac", 0.5) or 0.5)
        if room_pct <= c_stop * near_frac:
            gate = sell_gate("HOLDING_NEAR_STOP", pos)
            out.append(_mk(
                "HOLDING_NEAR_STOP", "warn", code, name,
                f"{name} 距止损仅 {room_pct:.2f}%（止损 {stop:.2f}）{t1_note}",
                f"现价 {close:.2f}（{q.get('chg', 0):+.2f}%）· 成本 {cost:.2f} · "
                f"浮盈 {pnl_pct:+.1f}% · {gate['headline']}",
                [f"止损位 {stop:.2f}（成本 −{c_stop:g}% 与 5 日低点取高者）",
                 f"剩余空间 {room_pct:.2f}% ≤ 止损地板的 {near_frac:g} 倍（{c_stop * near_frac:g}%）",
                 "现在决定：是跌破就走（把离场价写下来），还是先减半降风险",
                 *gate["advice"][:2]],
                0.8, need_confirm=(sellable is not False), t1=gate,
            ))

    # ---- ② 浮盈回吐（止盈纪律）----
    if pnl_pct >= trail_th:
        bars = stock.get("kline") or []
        hi_today = float(q.get("high") or 0)
        prev_highs = [float(b.get("h") or 0) for b in bars[-10:]]
        peak_pnl = max([pnl_pct] + [(h_ / cost - 1) * 100 for h_ in prev_highs if h_ > 0])
        give_frac = float(threshold_config("monitor.holding.profit_giveback_frac",
                                           1 / 3) or 1 / 3)
        drawdown_pct = float(threshold_config(
            "monitor.holding.profit_giveback_drawdown_pct", 3.0) or 3.0)
        given_back = peak_pnl - pnl_pct
        dd = ((hi_today - close) / hi_today * 100) if hi_today > close else 0.0
        if peak_pnl > 0 and given_back >= peak_pnl * give_frac and dd >= drawdown_pct:
            gate = sell_gate("HOLDING_PROFIT_GIVEBACK", pos)
            out.append(_mk(
                "HOLDING_PROFIT_GIVEBACK", "warn", code, name,
                f"{name} 浮盈回吐：{peak_pnl:+.1f}% → {pnl_pct:+.1f}%{t1_note}",
                f"现价 {close:.2f} · 日内高 {hi_today:.2f}（回撤 {dd:.1f}%）· 成本 {cost:.2f}",
                [f"最高浮盈 {peak_pnl:+.1f}%（已超止盈线 {trail_th:g}%）",
                 f"已回吐 {given_back:.1f} 个百分点 ≥ 峰值的 {give_frac:.0%}，"
                 f"且距日内高点回撤 {dd:.1f}%",
                 "按纪律：止损上移到成本（至少保住不亏），或减半锁住利润",
                 *gate["advice"][:2]],
                0.75, need_confirm=(sellable is not False), t1=gate,
            ))

    # ---- ③ 加仓过热（涨了就追着加 = 最典型的亏钱动作）----
    if pnl_pct > 0 and not at_limit:
        chg = float(q.get("chg") or 0)
        ext = extend_line_pct(code, name)
        ratio = float(threshold_config("monitor.holding.add_overheat_ratio", 1.0) or 1.0)
        if ext > 0 and chg >= ext * ratio and close >= ma20 >= 0:
            gate = sell_gate("HOLDING_ADD_OVERHEAT", pos)
            out.append(_mk(
                "HOLDING_ADD_OVERHEAT", "warn", code, name,
                f"{name} 已浮盈 {pnl_pct:+.1f}% 且当日 {chg:+.2f}%：不要追着加仓",
                f"现价 {close:.2f} · 延伸线 {ext:g}% · 成本 {cost:.2f}",
                [f"当日涨幅 {chg:+.2f}% ≥ {board_label(code, name)}延伸线 {ext:g}%",
                 f"已有浮盈 {pnl_pct:+.1f}%：继续加仓会把成本抬到现价附近，"
                 f"一旦回落，浮盈先被吃掉、止损又踩着成本",
                 "要加只加在回踩不破的关键位，不在这里追",
                 *gate["advice"][:1]],
                0.7, need_confirm=False, t1=gate,
            ))

    # ---- ④ 板块退潮（个股还没破位，但逻辑在塌）----
    if sector_retreat is not None:
        th = float(threshold_config("monitor.holding.sector_retreat_pct", -3.0) or -3.0)
        if sector_retreat <= th and pnl_pct < trail_th and (not ma20 or close >= ma20):
            gate = sell_gate("HOLDING_SECTOR_RETREAT", pos)
            out.append(_mk(
                "HOLDING_SECTOR_RETREAT", "warn", code, name,
                f"{name} 所属板块退潮（{sector_retreat:+.2f}%），个股尚未破位{t1_note}",
                f"现价 {close:.2f}（{q.get('chg', 0):+.2f}%）· 浮盈 {pnl_pct:+.1f}%",
                [f"所属板块当日 {sector_retreat:+.2f}% ≤ {th:g}%",
                 "个股暂未跌破 MA20/止损，但持仓的**逻辑前提**在走坏",
                 "先减半降低暴露；板块回暖再考虑接回",
                 *gate["advice"][:2]],
                0.65, need_confirm=(sellable is not False), t1=gate,
            ))

    # ---- ⑤ 尾盘决策窗（当日最后一次可执行机会）----
    tail = str(threshold_config("monitor.holding.tail_window", "14:30") or "14:30")
    hm = now_hm or datetime.now().strftime("%H:%M")
    if hm >= tail and sellable is True:
        tighten = (ma20 and close < ma20) or (prev_low5 > 0 and close < prev_low5)
        if tighten:
            gate = sell_gate("HOLDING_TAIL_EXIT", pos)
            out.append(_mk(
                "HOLDING_TAIL_EXIT", "warn", code, name,
                f"{name} 尾盘决策窗（{hm}）：趋势已转弱，今日最后一次执行机会",
                f"现价 {close:.2f} · MA20 {ma20:.2f} · 浮盈 {pnl_pct:+.1f}%",
                [f"已跌破 {'MA20 ' + format(ma20, '.2f') if ma20 and close < ma20 else ''}"
                 f"{'前5日低点 ' + format(prev_low5, '.2f') if prev_low5 > 0 and close < prev_low5 else ''}",
                 f"当前 {tail} 之后：今天还能卖，明天可能直接低开",
                 "要减就现在减；不减就把止损写下来，明天按价执行",
                 *gate["advice"][:1]],
                0.7, need_confirm=True, t1=gate,
            ))
    return out


def index_window_open(now: datetime | None = None) -> bool:
    """指数破位告警的**评估窗口**：连续竞价 + 收盘集合竞价（09:30–15:00）。

    为什么单独一个函数（P0-3e）：尾盘 14:57–15:00 是收盘集合竞价，指数在这三分钟
    里还在撮合、还在定价，而「尾盘处置窗口」恰恰是系统最该说话的时候。
    把评估窗口绑死在 ``market_open_now`` 上（或任何 14:30 就收工的口径），
    尾盘破位就会**整段静默**——用户看到的是一份「下午一切正常」的假报告。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    if not is_trading_day(now):
        return False
    hm = now.hour * 60 + now.minute
    return (570 <= hm < 690) or (780 <= hm < 900)


def evaluate(snap: dict, cards: list[dict], holdings: list[dict], stock_fn,
             auction_t: dict[str, dict] | None = None,
             plans: list[dict] | None = None,
             prev_limit_up_n: int | None = None,
             fills: list[dict] | None = None,
             as_of: str | None = None,
             entry_tracker: "entry_gate.EntryTracker | None" = None,
             now_hm: str | None = None) -> list[dict]:
    """返回当前时点的告警列表（纯函数，不写任何全局状态）。

    :param plans: 行动台标的计划（含 ``stop.price`` / ``chase_max``），用于
                  「买入建议之后出现卖出信号」的 T+1 门控（D7-17）。
    :param fills: 成交回单（含日期），与持仓一起推断建仓状态。
    :param as_of: 当前交易日（缺省取快照 ``as_of``，再退化为今天）。
    :param entry_tracker: 建仓确认状态机（D11-29）。给出时启用「连续站稳确认」；
        缺省时按 ``confirm_ticks=1`` 退化（保持旧的单次行为，仅为兼容既有调用方）。
    :param now_hm: 当前时刻 ``HH:MM``（仅用于尾盘决策窗判定）；缺省取系统时间。

    D11-29：``entry_tracker`` 由调用方（脉冲线程）持有并跨脉冲复用——
    它记录每只票「连续几次站在买点区间内」。**纯函数的边界没有破坏**：
    tracker 是外部传入的可变状态，``evaluate`` 本身仍然只依赖入参。
    """
    out: list[dict] = []
    b = snap.get("breadth") or {}
    as_of = as_of or snap.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    holdings = holdings or []
    _entry_streaks: dict[str, int] = entry_tracker.snapshot()["streak"] if entry_tracker else {}

    # Fix #5: 数据有效性检查——取数失败时关键字段为 0/空，不应触发告警
    # 当 n（总股票数）为 0 或 up+down+flat 全为 0 时，判定为取数失败而非真实市场状态
    _n = b.get("n", 0)
    _up = b.get("up", 0)
    _down = b.get("down", 0)
    _flat = b.get("flat", 0)
    _data_valid = (_n > 0) or ((_up + _down + _flat) > 0)

    # D12-13：把「数据不可信」本身显式化成一条告警。
    #
    # 旧行为有两个静默缺口，都是监控系统最危险的失效方式——**它不报错，只是不响**：
    #   ① 取数失败 → 市场级规则被跳过，用户看到的「0 条告警」既可能是
    #      「今天没事」，也可能是「今天没数据」，两者无法区分；
    #   ② 取数失败回退磁盘旧快照 → 快照自带 ``quality=degraded``，
    #      但 ``evaluate`` 从来不读这个字段，旧数据被当成实时数据照常评估。
    #
    # 现在：只要快照不是 ``ok``（或横截面为空），就先发一条 danger 级
    # ``DATA_DEGRADED``，并**继续**评估其余规则（能报的先报），
    # 只是把不确定性明写进告警，而不是让它消失。
    _quality = str(snap.get("quality") or "ok")
    if _quality != "ok" or not _data_valid:
        _reason = str(snap.get("quality_reason") or "").strip()
        if not _data_valid:
            _reason = "横截面为空（全A快照取数失败或返回 0 行）" + (
                f"；{_reason}" if _reason else "")
        out.append(_mk(
            "DATA_DEGRADED", "danger", "", "数据质量",
            "数据不可信：当前盘面数字可能是旧数据或残缺数据",
            f"快照质量 {_quality}" + (f" · {_reason}" if _reason else ""),
            [
                "**本条不是行情判断，而是对判断本身的警告**",
                "市场级告警可能因数据缺失而漏报——没看到告警 ≠ 没风险",
                "所有开仓/确认类动作应按数据缺失处理（quality_gate 会拦截）",
            ],
            0.9, need_confirm=False,
        ))

    # 5) 宽度崩塌（Fix #5: 仅在数据有效时评估）
    _breadth_th = float(threshold_config("monitor.breadth_weak_ratio", 0.30) or 0.30)
    if _data_valid and b.get("up_ratio", 1.0) < _breadth_th:
        out.append(_mk(
            "BREADTH_COLLAPSE", "danger", "", "全市场",
            f"宽度转弱：上涨占比仅 {b['up_ratio']:.0%}",
            f"上涨 {b['up']} / 下跌 {b['down']} · 涨停 {b['limit_up']} 家",
            [f"上涨占比 {b['up_ratio']:.1%} < 30%", "规则 R_STRUCT_04（撤退特征）"],
            0.8, need_confirm=False,
        ))

    # 5.1) 赚钱效应扩散 / 退潮（Fix #5: 仅在数据有效时评估）
    if _data_valid and prev_limit_up_n and prev_limit_up_n > 0:
        ratio = b.get("limit_up", 0) / prev_limit_up_n
        if ratio >= 1.3:
            out.append(_mk(
                "BREADTH_SURGE", "info", "", "全市场",
                f"涨停 {b.get('limit_up', 0)} 家，是昨日 {prev_limit_up_n} 家的 {ratio:.2f}x",
                "赚钱效应扩散，主线晋级概率上升",
                [f"涨停 {b.get('limit_up', 0)} / 昨日 {prev_limit_up_n} = {ratio:.2f}x ≥1.3",
                 "观察池可保留，但不追高（高开 >5% 不参与）"],
                0.6, need_confirm=False,
            ))
        elif ratio <= 0.6:
            out.append(_mk(
                "BREADTH_DECAY", "warn", "", "全市场",
                f"涨停 {b.get('limit_up', 0)} 家，仅为昨日 {prev_limit_up_n} 家的 {ratio:.2f}x",
                "赚钱效应退潮，昨天晋级的今天可能补跌",
                [f"涨停 {b.get('limit_up', 0)} / 昨日 {prev_limit_up_n} = {ratio:.2f}x ≤0.6",
                 "持仓先减半，计划标的停止建仓"],
                0.75, need_confirm=False,
            ))

    # 6) 指数回撤（Fix #5: 仅在数据有效时评估）
    #
    # D12-13：旧实现只看创业板指（399006）。上证破位、科创 50 杀跌、
    # 小盘指数崩塌——只要创业板当天扛住就一条也不响。「大盘在跌、账户没感觉」
    # 恰恰是最需要被提醒的场景，所以改成**逐指数评估**，每个触发的指数各发一条，
    # 不再让某一个指数的平稳掩盖其它指数的破位。
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    _IDX_NAMES = {
        "000001": "上证指数", "399001": "深证成指", "399006": "创业板指",
        "000688": "科创50", "000852": "中证1000", "000016": "上证50",
    }
    _IDX_TH = float(threshold_config("monitor.index_drop_pct", -2.0) or -2.0)
    for _code, _label in _IDX_NAMES.items():
        _ix = idx.get(_code) or {}
        _chg = _ix.get("chg")
        if not _data_valid or _chg is None:
            continue
        if float(_chg) <= _IDX_TH:
            _dev = _ix.get("dev_ma20")
            _broke_ma = _dev is not None and float(_dev) < 0
            out.append(_mk(
                "INDEX_DROP", "warn", "", _label,
                f"{_label} {float(_chg):+.2f}%，跌幅扩大",
                f"现价 {_ix.get('close', 0):.2f}"
                + (f" · 偏离 MA20 {float(_dev):+.2f}%" if _dev is not None else ""),
                [
                    f"{_label} {float(_chg):+.2f}% ≤ {_IDX_TH:g}%",
                    *([f"且已跌破 MA20（偏离 {float(_dev):+.2f}%），趋势与跌幅同向"]
                      if _broke_ma else []),
                    "持仓先减半、不开新仓",
                ],
                0.7 if _broke_ma else 0.65, need_confirm=False,
                dedup_key=f"INDEX_DROP:{_code}",
            ))

    # 1/2/3/4) 持仓相关
    held_codes = {str(h.get("code")) for h in holdings}
    for h in holdings:
        code = h["code"]
        try:
            stock = stock_fn(code)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.monitor:440', exc, kind="degraded")
            continue
        q = stock.get("quote") or {}
        # Fix #5: 个股取数失败（close=0 且 pre_close=0）时跳过，避免误触发止损告警
        if not q.get("close") and not q.get("pre_close"):
            continue
        bars = stock.get("kline") or []
        closes = [x["c"] for x in bars]
        lows = [x["l"] for x in bars]
        ma20 = sum(closes[-20:]) / len(closes[-20:]) if len(closes) >= 20 else 0.0
        prev_low5 = min(lows[-6:-1]) if len(lows) >= 6 else q["close"] * 0.95
        cost = float(h.get("cost") or 0)
        name = h.get("name") or stock.get("name") or code
        # Fix #2: 检测标的是否已涨停——已涨停时非紧急告警降级为静默（不弹窗）
        at_limit = _is_limit_up(code, name, q.get("chg", 0),
                                q.get("pre_close"), q.get("close"))
        # D7-16：止损地板分板（主板 -6%、创业/科创 -9%、北交 -12%、ST -4%）
        c_stop = cost_stop_pct(code, name)
        stop = max(cost * (1 - c_stop / 100), prev_low5 * 0.995)
        # D7-17：先判建仓状态，卖出信号按 T+1 门控
        pos = position_state(code, as_of, holdings, fills)

        if q["close"] <= stop:
            if pos["state"] == TODAY:
                gate = sell_gate("HOLDING_STOP", pos)
                out.append(_mk(
                    "T1_TRAP", "danger", code, name,
                    f"{name} 被骗：当日建仓即跌破止损 {stop:.2f}（T+1 今日卖不掉）",
                    f"现价 {q['close']:.2f}（{q['chg']:+.2f}%）· 成本 {cost:.2f} · {gate['headline']}",
                    [f"止损位 {stop:.2f}（成本 −{c_stop:g}% 与 5 日低点取高者）",
                     "当日买入 T+1 锁定：今天无法止损，停止一切补仓",
                     *gate["advice"]],
                    0.9, t1=gate,
                ))
            else:
                gate = sell_gate("HOLDING_STOP", pos)
                why = [f"止损位 {stop:.2f}（成本 −{c_stop:g}% 与 5 日低点取高者）",
                       "按纪律执行，不找理由"]
                if pos["state"] == "earlier":
                    why.insert(1, f"T-1 建仓（{pos['since']}）今日可卖：直接离场")
                elif pos["state"] == "unknown":
                    why.insert(1, "建仓日期未记录：若实为当日建仓则 T+1 今日卖不掉，请补录")
                out.append(_mk(
                    "HOLDING_STOP", "danger", code, name,
                    f"{name} 跌破止损 {stop:.2f}",
                    f"现价 {q['close']:.2f}（{q['chg']:+.2f}%）· 成本 {cost:.2f} · {gate['headline']}",
                    why,
                    0.9, t1=gate,
                ))
        elif ma20 and q["close"] < ma20:
            gate = sell_gate("HOLDING_MA20", pos)
            # Fix #2: 已涨停标的跌破MA20告警降级为静默（涨停时价格失真）
            ma_level = "info" if at_limit else "warn"
            ma_confirm = False if at_limit else True
            out.append(_mk(
                "HOLDING_MA20", ma_level, code, name,
                f"{name} {'已涨停但' if at_limit else ''}跌破 MA20 {ma20:.2f}",
                f"现价 {q['close']:.2f} · 浮盈 {(q['close'] / cost - 1) * 100:+.1f}% · {gate['headline']}",
                [f"跌破 MA20 {ma20:.2f}", "趋势转弱但未到止损 → 减半观察",
                 *(["当日建仓 T+1 锁定：今日无法减半，明日开盘再执行"] if pos["state"] == TODAY else []),
                 *(["已涨停：价格可能失真，仅记录供盘后复盘"] if at_limit else [])],
                0.7, need_confirm=ma_confirm, t1=gate,
            ))

        # P_STOCK_04：持仓级主动预警（接近止损 / 浮盈回吐 / 加仓过热 / 板块退潮 / 尾盘窗）
        # 放在止损与 MA20 之后：破了止损的票已经有更重的告警，不必再叠四层提示。
        if q["close"] > stop:
            out.extend(_holding_watch_alerts(
                code=code, name=name, h=h, stock=stock, q=q, cost=cost, stop=stop,
                c_stop=c_stop, ma20=ma20, prev_low5=prev_low5, pos=pos,
                at_limit=at_limit, sector_retreat=_sector_chg(stock, snap),
                now_hm=now_hm,
            ))

        t = (auction_t or {}).get(code) or intraday_t(stock.get("intraday") or [],
                                                      q.get("pre_close", 0))
        dev = t.get("deviation_pct", 0.0)
        vr = t.get("vol_ratio", 1.0)
        # D7-16：做 T 偏离阈值分板（主板 ±5%、创业/科创 ±7%、北交 ±8%）
        dev_th = t_dev_pct(code, name)
        if abs(dev) >= dev_th and vr < 1:
            overheat = dev > 0
            kind = "T_OVERHEAT" if overheat else "T_OVERSOLD"
            gate = sell_gate(kind, pos)
            if pos["sellable"] is False:
                # 当日建仓：底仓被 T+1 锁定，做 T 建议降级为提示（今日无法执行）
                out.append(_mk(
                    kind, "info", code, name,
                    f"{name} 分时偏离 {dev:+.2f}%，但当日建仓 T+1 锁定，今日不做 T",
                    f"现价 {q['close']:.2f} · 均价 {t.get('avg', 0):.2f} · 量能 {vr:.2f}x",
                    [f"偏离 {dev:+.2f}% 超过 {board_label(code, name)}阈值 ±{dev_th:g}%，量能 {vr:.2f}x <1",
                     "没有可卖底仓：正 T / 反 T 今日都无法完成",
                     "记录该偏离，作为次日开盘处理的参考"],
                    0.5, need_confirm=False, t1=gate,
                ))
                continue
            side = "反 T（先卖后接）" if overheat else "正 T（先接后卖）"
            # Fix #2: 已涨停标的做T告警降级为静默（涨停无法卖出，弹窗无意义）
            t_level = "info" if at_limit else "warn"
            t_confirm = False if at_limit else True
            t_title = (f"{name} 已涨停，分时偏离 {dev:+.2f}%（静默记录）"
                       if at_limit else f"{name} 分时偏离 {dev:+.2f}%，量能 {vr:.2f}x")
            out.append(_mk(
                kind, t_level, code, name,
                t_title,
                f"现价 {q['close']:.2f} · 均价 {t.get('avg', 0):.2f}",
                [f"偏离 {dev:+.2f}% 超过 {board_label(code, name)}阈值 ±{dev_th:g}%，后 5 分钟量能 {vr:.2f}x <1",
                 *(["已涨停无法卖出，仅记录偏离供次日参考"] if at_limit else
                   [f"考虑{side}，当日了结、仓位≤1/3"])],
                0.7, need_confirm=t_confirm, t1=gate,
            ))

    # 7) 计划标的：买入建议之后出现卖出信号 → 先核对是否真的建仓（D7-17）
    for p in plans or []:
        code = str(p.get("code") or "")
        if not code or code in held_codes:
            continue  # 持仓标的已在上面按卖出侧处理，避免重复告警
        try:
            stock = stock_fn(code)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.monitor:561', exc, kind="degraded")
            continue
        q = stock.get("quote") or {}
        # Fix #5: 计划标的取数失败时跳过，避免误触发停止建仓告警
        if not q.get("close") and not q.get("pre_close"):
            continue
        name = p.get("name") or stock.get("name") or code
        pos = position_state(code, as_of, holdings, fills)
        pre = float(q.get("pre_close") or 0)
        open_ = float(q.get("open") or 0)
        close = float(q.get("close") or 0)
        gap = (open_ / pre - 1) * 100 if pre > 0 and open_ > 0 else None
        chase_max = float(p.get("chase_max") or chase_open_max(code, name))
        stop_price = float((p.get("stop") or {}).get("price") or 0)
        bl = board_label(code, name)

        entry_zone = (p.get("entry") or {}).get("zone") or []
        has_zone = len(entry_zone) == 2
        in_zone = has_zone and entry_zone[0] <= close <= entry_zone[1]
        # D11-29：每次脉冲推进一次「连续站稳」计数（离开区间即归零）。
        # tracker 为 None 时退化：只按当前这一次算，等价于旧的单点行为。
        if entry_tracker is not None:
            _entry_streaks[code] = entry_tracker.tick(code, in_zone)
        triggers: list[str] = []
        # Fix #3: 先检查是否有卖出触发条件（高开超限 / 跌破止损）
        chase_trigger = gap is not None and gap > chase_max
        stop_trigger = bool(stop_price and close and close <= stop_price)
        if chase_trigger:
            triggers.append(f"竞价/开盘高开 {gap:+.2f}% 超过{bl}溢价被吃线 {chase_max:g}%")
        if stop_trigger:
            triggers.append(f"现价 {close:.2f} 跌破计划止损 {stop_price:.2f}")

        # ---- 建仓判定（D11-29：7 道闸门，替换旧的「价格在区间内就发」） ----
        #
        # 旧实现的三个症状（用户反馈）：
        #   ① 草率给出：`close ∈ [lo, hi]` 一条就发 PLAN_ENTRY —— 单点判定；
        #   ② 不久又撤销：信号无冷却，状态一变立刻反向，来回刷屏；
        #   ③ 到涨停才证实：只看「是否已到区间」，不看「还有多少空间」。
        #
        # 现在进入区间只是**上膛（ARMED）**，必须连续 N 次脉冲站稳 + 盘口/分时/量能
        # 全部通过才**击发（READY）**；有硬伤（剧本禁止/无人接/破位）直接 BLOCKED。
        if pos["state"] == "none" and has_zone and close > 0:
            # D11-29：当日已作废（触发过停止建仓/追高拦截）→ 不再给建仓建议。
            # 这是「撤销必须有代价」的落地：避免撤了又喊、来回刷屏。
            void_reason = entry_tracker.invalidated(code) if entry_tracker else None
            if void_reason:
                continue
            gate = entry_gate.evaluate_entry(
                code=code, name=name,
                quote={**q, "close": close, "pre_close": pre},
                entry_zone=(float(entry_zone[0]), float(entry_zone[1])),
                playbook_action=p.get("playbook_action"),
                streak=_entry_streaks.get(code, 0),
                intraday=(stock.get("intraday") or stock.get("tick") or None),
            )
            zone_text = f"买点区间 {entry_zone[0]:.2f}–{entry_zone[1]:.2f}"
            if gate.verdict == entry_gate.READY:
                size_pct = round(float((p.get('size') or {}).get('pct') or 0) * 100)
                out.append(_mk(
                    "PLAN_ENTRY", "warn", code, name,
                    f"可建仓（已确认）：{name} 在{zone_text}站稳",
                    f"现价 {close:.2f} · 建议首笔 {max(1, size_pct // 2)}% 仓 · 止损 {stop_price:.2f}",
                    [*gate.passed[:4], "只做首笔（≤单票上限一半），不一次打满"],
                    0.8, need_confirm=True, t1=gate_advice(gate),
                ))
                continue
            if gate.verdict == entry_gate.ARMED:
                # **不是买入建议**：只是"已进入盯盘状态"，等确认
                out.append(_mk(
                    "PLAN_ARMING", "info", code, name,
                    f"上膛（未确认）：{name} 刚进入{zone_text}",
                    f"现价 {close:.2f} · 还需 {max(0, gate.needed - gate.streak)} 次脉冲站稳",
                    [*gate.failed, *gate.advice[:2]],
                    0.45, need_confirm=False, t1=gate_advice(gate),
                ))
                continue
            if gate.verdict == entry_gate.BLOCKED and in_zone:
                out.append(_mk(
                    "PLAN_BLOCKED", "warn", code, name,
                    f"不建仓：{name} 在区间内但不满足条件",
                    f"现价 {close:.2f}",
                    [*gate.failed, *gate.advice[:2]],
                    0.7, need_confirm=False, t1=gate_advice(gate),
                ))
                continue

        # 价格已过买点但仍在止损之上、且**未触发追高拦截** → 明确"等回踩"，而不是沉默。
        # 注意顺序：追高拦截（PLAN_CHASE_OFF）优先——既然今天已经"溢价被吃"，
        # 就不该再给一条温和的"等回踩"，否则两条信息互相打架。
        if (pos["state"] == "none" and has_zone and not in_zone
                and not stop_trigger and not chase_trigger and close > entry_zone[1]):
            out.append(_mk(
                "PLAN_WAIT_PULLBACK", "info", code, name,
                f"{name} 高于买点区间上沿，等回踩",
                f"现价 {close:.2f} · 区间 {entry_zone[0]:.2f}–{entry_zone[1]:.2f}",
                [
                    f"现价高于区间上沿 {entry_zone[1]:.2f}（超出 {(close / entry_zone[1] - 1) * 100:+.2f}%）",
                    "不追高：回落到区间内再按计划建首笔",
                    "若直接冲高不回，视为错过，宁可不开",
                ],
                0.5, need_confirm=False,
            ))
            continue

        # triggers 已在上方提前检查；无卖出触发则跳过（不应到达此处）
        if not triggers:
            continue

        if pos["state"] == TODAY:
            gate = sell_gate("PLAN_STOP", pos)
            out.append(_mk(
                "T1_TRAP", "danger", code, name,
                f"{name} 被骗：当日建仓后出现卖出信号（T+1 今日卖不掉）",
                f"现价 {close:.2f} · {gate['headline']}",
                [*triggers, "当日买入 T+1 锁定：今天的卖出信号无法执行", *gate["advice"]],
                0.85, t1=gate,
            ))
        elif pos["state"] == "none":
            if gap is not None and gap > chase_max:
                gate = sell_gate("PLAN_CHASE_OFF", pos)
                out.append(_mk(
                    "PLAN_CHASE_OFF", "warn", code, name,
                    f"{name} 高开 {gap:+.2f}% 超 {chase_max:g}%：溢价被吃 → 停止建仓",
                    f"现价 {close:.2f} · {gate['headline']}",
                    [*triggers, "未建仓 → 计划作废，今天不再开仓、不追", *gate["advice"]],
                    0.8, t1=gate,
                ))
            else:
                gate = sell_gate("PLAN_STOP", pos)
                out.append(_mk(
                    "PLAN_STOP", "warn", code, name,
                    f"{name} 未建仓即跌破计划止损 {stop_price:.2f} → 停止建仓",
                    f"现价 {close:.2f} · {gate['headline']}",
                    [*triggers, "未建仓 → 计划作废，不接飞刀", *gate["advice"]],
                    0.8, t1=gate,
                ))
        else:
            # earlier/unknown 但不在 holdings（理论上 earlier 只会来自回单且无持仓
            # → position_state 已归为 none）；保守按未建仓处理
            gate = sell_gate("PLAN_STOP", pos)
            out.append(_mk(
                "PLAN_STOP", "warn", code, name,
                f"{name} 出现卖出信号（建仓状态：{pos['label']}）→ 停止建仓",
                f"现价 {close:.2f} · {gate['headline']}",
                [*triggers, *gate["advice"]],
                0.75, t1=gate,
            ))

    return out


class AlertHub:
    """告警环 + 后台轮询（节奏分时段，见 ``pulse.poll_interval``）。"""

    def __init__(self, maxlen: int = 60) -> None:
        self.alerts: list[dict] = []
        self._seen: dict[str, float] = {}
        self._lock = threading.RLock()
        self._maxlen = maxlen
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._seq = 0

    # ---- 存取 ----
    def push(self, alerts: list[dict]) -> list[dict]:
        """去重后入环，返回真正新增的告警。"""
        fresh: list[dict] = []
        now = time.time()
        with self._lock:
            for a in alerts:
                # dedup_key 允许同类告警逐条区分（如 6 个指数各发一条），
                # 缺省仍退化为 kind:code 的旧口径。
                key = str(a.get("dedup_key") or f"{a['kind']}:{a.get('code') or 'MKT'}")
                # Area 7：按告警类型动态去重窗口
                window = DEDUP_WINDOWS.get(a["kind"], DEDUP_DEFAULT_S)
                if now - self._seen.get(key, 0) < window:
                    continue
                self._seen[key] = now
                self._seq += 1
                a = {**a, "seq": self._seq}
                self.alerts.append(a)
                fresh.append(a)
            if len(self.alerts) > self._maxlen:
                self.alerts = self.alerts[-self._maxlen:]
        return fresh

    def count_would_suppress(self, alerts: list[dict]) -> int:
        """预演 ``push``：这批告警里会有几条被去重窗口挡掉。

        P2-4 用它把「规则没产出」与「产出但被去重」分开计数
        （``/pulse.coverage.suppressed_dedup``）。只读，不改变 ``_seen``。
        """
        now = time.time()
        seen: dict[str, float] = {}
        suppressed = 0
        with self._lock:
            for a in alerts:
                key = str(a.get("dedup_key") or f"{a['kind']}:{a.get('code') or 'MKT'}")
                window = DEDUP_WINDOWS.get(a["kind"], DEDUP_DEFAULT_S)
                last = seen.get(key, self._seen.get(key, 0))
                if now - last < window:
                    suppressed += 1
                    continue
                seen[key] = now
        return suppressed

    def force(self, alert: dict) -> list[dict]:
        """绕过去重（演示/测试用）。"""
        with self._lock:
            self._seq += 1
            alert = {**alert, "seq": self._seq}
            self.alerts.append(alert)
            if len(self.alerts) > self._maxlen:
                self.alerts = self.alerts[-self._maxlen:]
            return [alert]

    def since(self, seq: int) -> list[dict]:
        with self._lock:
            return [a for a in self.alerts if a.get("seq", 0) > seq]

    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def list(self) -> list[dict]:
        with self._lock:
            return list(self.alerts)

    def clear(self) -> None:
        with self._lock:
            self.alerts.clear()
            self._seen.clear()
            self._seq = 0

    # ---- 后台轮询 ----
    def start(self, runner, interval_fn=None) -> None:
        """runner() -> list[alert]；仅在交易时段调用。

        :param interval_fn: 每轮开始时求值一次的轮询间隔（秒）；缺省 60s。
                            生产传入 ``pulse.poll_interval``（分时段节奏）。
        """
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            first = True
            while True:
                if not first:
                    try:
                        wait_s = int(interval_fn()) if interval_fn else 60
                    except Exception:  # noqa: BLE001
                        wait_s = 60
                    wait_s = max(5, min(wait_s, 3600))
                    if self._stop.wait(wait_s):
                        return
                first = False
                try:
                    # Area 10 fix: CLOSE_JOURNAL 加入白名单，收盘后脉冲不停转
                    if session_phase()[0] not in ("AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW", "CLOSE_JOURNAL"):
                        continue
                    self.push(runner())
                except Exception as exc:  # noqa: BLE001 - 后台线程不能死
                    from kagent.runtime import faults as _faults
                    _faults.record('silent.live.monitor:805', exc, kind="degraded")
                    continue

        self._thread = threading.Thread(target=loop, name="alert-hub", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()


# ---------------------------------------------------------------- 告警 → 讨论流消息

# 每条告警落到哪个 Agent 嘴里（plan §5.2 职责矩阵）
_AGENT_OF_KIND = {
    "HOLDING_STOP": ("RiskAgent", "风控", "risk", "block"),
    "T1_TRAP": ("RiskAgent", "风控", "risk", "block"),
    "HOLDING_MA20": ("RiskAgent", "风控", "risk", "warn"),
    "PLAN_STOP": ("PlanAgent", "预案", "plan", "warn"),
    "PLAN_CHASE_OFF": ("PlanAgent", "预案", "plan", "warn"),
    "PLAN_ENTRY": ("PlanAgent", "预案", "plan", "warn"),
    # D11-29：上膛（进入区间但未确认）——中性提示，**不是**买入建议
    "PLAN_ARMING": ("PlanAgent", "预案", "plan", "normal"),
    # D11-29：在区间内但不满足条件（含「距涨停太近 = 失去意义」）——需要被看见
    "PLAN_BLOCKED": ("PlanAgent", "预案", "plan", "warn"),
    # 高于买点区间上沿：不追高，等回踩（中性提示，不弹窗）
    "PLAN_WAIT_PULLBACK": ("PlanAgent", "预案", "plan", "normal"),
    "CANDIDATE_NEW": ("IntradaySentinel", "监控", "sentinel", "normal"),
    "CANDIDATE_ENTER_ZONE": ("IntradaySentinel", "监控", "sentinel", "normal"),
    "T_OVERHEAT": ("TTradingAgent", "做T", "ttrade", "warn"),
    "T_OVERSOLD": ("TTradingAgent", "做T", "ttrade", "warn"),
    "BREADTH_COLLAPSE": ("ReviewAgent", "复盘", "review", "warn"),
    "BREADTH_DECAY": ("ReviewAgent", "复盘", "review", "warn"),
    "BREADTH_SURGE": ("ReviewAgent", "复盘", "review", "normal"),
    "INDEX_DROP": ("ReviewAgent", "复盘", "review", "warn"),
    "DATA_DEGRADED": ("IntradaySentinel", "监控", "sentinel", "block"),
}
_DEFAULT_AGENT = ("IntradaySentinel", "监控", "sentinel", "normal")


def alert_to_message(alert: dict) -> dict:
    """把告警变成一条讨论流消息（同一条告警 id → 同一条消息，前端按 id 去重）。"""
    kind = str(alert.get("kind") or "")
    agent, role, role_key, tone = _AGENT_OF_KIND.get(kind, _DEFAULT_AGENT)
    now = datetime.now()
    why = "；".join(str(w) for w in (alert.get("why") or [])[:2])
    t1 = alert.get("t1") or {}
    headline = t1.get("headline") or ""
    text = alert.get("title") or ""
    if why:
        text += f"。{why}"
    if headline:
        text += f"。{headline}"
    refs = []
    if alert.get("name"):
        refs.append({"label": alert.get("name"), "value": alert.get("subtitle") or "",
                     "field": f"alert.{kind}"})
    return {
        "id": f"LM-{alert.get('id')}",
        "event_id": str(alert.get("id") or ""),
        "date": now.strftime("%Y-%m-%d"),
        "agent": agent,
        "agent_role": role,
        "role_key": role_key,
        "time": now.strftime("%H:%M"),
        "text": text,
        "refs": refs,
        "at": [],
        "rule_version": "LIVE:1.0",
        "tone": tone,
        "card_id": alert.get("judgement_id"),
        "tag": "实时",
    }
