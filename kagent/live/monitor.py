"""盘中实时告警：把「计划里的阈值」变成会自己响的事件。

两层：
- ``evaluate``：纯函数，输入快照/判断卡/持仓/计划/回单/个股行情，输出告警列表（可单测）；
- ``AlertHub``：进程内告警环 + 后台轮询（分时段节奏见 ``pulse.py``），配合
  ``/api/v2/stream`` SSE 推给前端。

规则（全部来自 action/judgement 里已经公示过的阈值，不新增判断）：
1. 持仓跌破止损 → danger ``HOLDING_STOP``；**当日建仓**（T+1 锁定）→ danger ``T1_TRAP``（被骗）
2. 持仓跌破 MA20 → warn ``HOLDING_MA20``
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
    t_dev_pct,
)
from kagent.data.limit_rules import (
    is_limit_up as _is_limit_up,
)
from kagent.live.auction import intraday_t
from kagent.live.service import session_phase
from kagent.live.t1 import TODAY, position_state, sell_gate

# Area 7 §7.3.5：告警去重动态窗口（按类型调整）
DEDUP_WINDOWS: dict[str, int] = {
    "HOLDING_STOP": 1 * 60,       # 持仓止损需即时响应
    "T1_TRAP": 1 * 60,            # T+1 被骗紧急处置
    "BREADTH_COLLAPSE": 5 * 60,   # 全市场风险预警
    "T_OVERHEAT": 5 * 60,         # 做T过热
    "T_OVERSOLD": 5 * 60,         # 做T超卖
    "bull_trap": 5 * 60,          # 诱多窗口短
    "bear_trap": 5 * 60,          # 诱空窗口短
    "CHASE_OFF": 5 * 60,          # 追高拦截
    "STOP": 5 * 60,               # 计划失效
    "structure_alert": 15 * 60,   # 结构异动中等频率
    "flow_alert": 15 * 60,        # 资金背离中等频率
    "accelerate": 10 * 60,        # 加速趋势判断
    "retreat": 10 * 60,           # 退潮趋势判断
    "style_shift": 30 * 60,       # 风格切换宏观判断
}
DEDUP_DEFAULT_S = 15 * 60  # 未注册类型的默认窗口


def _mk(kind: str, level: str, code: str, name: str, title: str, subtitle: str,
        why: list[str], confidence: float, need_confirm: bool = True,
        t1: dict | None = None) -> dict:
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
        "confidence": round(confidence, 2),
        "need_confirm": need_confirm,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "actions": ["open_chart", "accept", "ignore"] if code else ["accept", "ignore"],
    }
    if t1:
        alert["t1"] = t1
    return alert


def evaluate(snap: dict, cards: list[dict], holdings: list[dict], stock_fn,
             auction_t: dict[str, dict] | None = None,
             plans: list[dict] | None = None,
             prev_limit_up_n: int | None = None,
             fills: list[dict] | None = None,
             as_of: str | None = None) -> list[dict]:
    """返回当前时点的告警列表（纯函数，不写任何全局状态）。

    :param plans: 行动台标的计划（含 ``stop.price`` / ``chase_max``），用于
                  「买入建议之后出现卖出信号」的 T+1 门控（D7-17）。
    :param fills: 成交回单（含日期），与持仓一起推断建仓状态。
    :param as_of: 当前交易日（缺省取快照 ``as_of``，再退化为今天）。
    """
    out: list[dict] = []
    b = snap.get("breadth") or {}
    as_of = as_of or snap.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    holdings = holdings or []

    # Fix #5: 数据有效性检查——取数失败时关键字段为 0/空，不应触发告警
    # 当 n（总股票数）为 0 或 up+down+flat 全为 0 时，判定为取数失败而非真实市场状态
    _n = b.get("n", 0)
    _up = b.get("up", 0)
    _down = b.get("down", 0)
    _flat = b.get("flat", 0)
    _data_valid = (_n > 0) or ((_up + _down + _flat) > 0)
    if not _data_valid:
        # 取数失败：静默跳过所有市场级告警，仅保留持仓级告警（持仓数据独立获取）
        # 不返回任何告警，避免「取数为 0 → 误判为宽度崩塌」的假阳性
        pass
    else:
        pass  # 数据有效，继续下方告警评估

    # 5) 宽度崩塌（Fix #5: 仅在数据有效时评估）
    if _data_valid and b.get("up_ratio", 1.0) < 0.30:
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
    idx = {x["code"]: x for x in snap.get("indexes", [])}
    cyb = idx.get("399006", {})
    if _data_valid and cyb.get("chg", 0) <= -2.0:
        out.append(_mk(
            "INDEX_DROP", "warn", "", "创业板指",
            f"创业板指 {cyb.get('chg', 0):+.2f}%，跌幅扩大",
            f"现价 {cyb.get('close', 0):.2f}",
            [f"创业板 {cyb.get('chg', 0):+.2f}% ≤ -2%", "持仓先减半、不开新仓"],
            0.65, need_confirm=False,
        ))

    # 1/2/3/4) 持仓相关
    held_codes = {str(h.get("code")) for h in holdings}
    for h in holdings:
        code = h["code"]
        try:
            stock = stock_fn(code)
        except Exception:  # noqa: BLE001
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
        except Exception:  # noqa: BLE001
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
        triggers: list[str] = []
        # Fix #3: 先检查是否有卖出触发条件（高开超限 / 跌破止损）
        if gap is not None and gap > chase_max:
            triggers.append(f"竞价/开盘高开 {gap:+.2f}% 超过{bl}溢价被吃线 {chase_max:g}%")
        if stop_price and close and close <= stop_price:
            triggers.append(f"现价 {close:.2f} 跌破计划止损 {stop_price:.2f}")

        # Fix #3: 建仓信号——未建仓 + 无卖出触发 + **价格真的落在计划买点区间内** → 发 PLAN_ENTRY。
        # 语义收敛（2026-12-01）：此前的放宽版「只要没触发卖出就提示建仓」会在
        # 「已过买点、价格贴着止损」时误报，与计划执行口径不符；
        # 计划未给 entry.zone 时无从判断是否到买点，一律不发，避免噪音。
        if (pos["state"] == "none" and not triggers and close > 0
                and len(entry_zone) == 2):
            in_zone = entry_zone[0] <= close <= entry_zone[1]
            if in_zone:
                gate = sell_gate("PLAN_ENTRY", pos)
                zone_text = f"买点区间 {entry_zone[0]:.2f}–{entry_zone[1]:.2f}"
                out.append(_mk(
                    "PLAN_ENTRY", "info", code, name,
                    f"{name} 进入{zone_text}",
                    f"现价 {close:.2f} · 仓位上限 {round(float((p.get('size') or {}).get('pct') or 0) * 100)}%",
                    [
                        f"价格 {close:.2f} 落在{zone_text}",
                        f"止损 {stop_price:.2f}；单笔风险 1%",
                        "只做首笔（≤单票上限一半），不一次打满",
                    ],
                    0.65, need_confirm=False, t1=gate,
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
                key = f"{a['kind']}:{a.get('code') or 'MKT'}"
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
                except Exception:  # noqa: BLE001 - 后台线程不能死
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
    "PLAN_ENTRY": ("PlanAgent", "预案", "plan", "normal"),
    "T_OVERHEAT": ("TTradingAgent", "做T", "ttrade", "warn"),
    "T_OVERSOLD": ("TTradingAgent", "做T", "ttrade", "warn"),
    "BREADTH_COLLAPSE": ("ReviewAgent", "复盘", "review", "warn"),
    "BREADTH_DECAY": ("ReviewAgent", "复盘", "review", "warn"),
    "BREADTH_SURGE": ("ReviewAgent", "复盘", "review", "normal"),
    "INDEX_DROP": ("ReviewAgent", "复盘", "review", "warn"),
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
