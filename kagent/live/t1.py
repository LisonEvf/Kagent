"""T+1 交易规则门控（D7-17）：卖出信号必须先回答「到底建没建仓、哪天建的」。

A 股 T+1：**当日买入的股份当日不能卖出**；昨日及更早建仓的股份今日可卖。
因此同一条「卖出信号」（跌破止损 / 溢价被吃 / 破位），在不同持仓状态下
含义完全不同：

- **未建仓**（none）    → 警示「停止建仓」：买入建议已被证伪，今天不许再开仓；
- **当日建仓**（today） → 警示「被骗」：T+1 锁仓今日卖不掉，止损当天无法执行，
  只能规划次日出场，且当天不许补仓摊薄、不许做 T；
- **T-1 建仓**（earlier）→ 可卖：按止损纪律执行；满足偏离条件提示做 T
  （先卖后买回，当日了结、仓位 ≤1/3）；
- **建仓日期未记录**（unknown）→ 按可卖处理但显式提示：若实为当日建仓则今日
  卖不掉，应补录 ``bought_at``。

持仓状态来源优先级：``holdings.bought_at`` > 当日买入回单（fills）> 历史买入
回单；三者都缺 → unknown。纯函数、无 I/O，可单测。
"""

from __future__ import annotations

# 状态常量
NONE = "none"        # 未建仓
TODAY = "today"      # 当日建仓（T+1 锁定，今日不可卖）
EARLIER = "earlier"  # T-1 或更早建仓（今日可卖）
UNKNOWN = "unknown"  # 有持仓但建仓日期未知

_LABEL = {
    NONE: "未建仓",
    TODAY: "当日建仓 · T+1 锁定",
    EARLIER: "T-1 建仓 · 今日可卖",
    UNKNOWN: "建仓日期未记录",
}


def _valid_date(s: object) -> str | None:
    """宽松校验 YYYY-MM-DD；非法返回 None。"""
    if not isinstance(s, str):
        return None
    t = s.strip()
    if len(t) != 10 or t[4] != "-" or t[7] != "-":
        return None
    y, m, d = t[:4], t[5:7], t[8:10]
    if not (y.isdigit() and m.isdigit() and d.isdigit()):
        return None
    if not ("01" <= m <= "12" and "01" <= d <= "31"):
        return None
    return t


def position_state(code: str, as_of: str | None, holdings: list[dict] | None,
                   fills: list[dict] | None) -> dict:
    """判定某代码相对 ``as_of``（今日）的建仓状态。

    :returns: ``{"state", "label", "since", "sellable", "source", "note"}``
      - ``sellable``：True=今日可卖 / False=T+1 锁定 / None=无持仓或未知。
    """
    code = str(code or "").strip()
    as_of = _valid_date(as_of)
    holding = next((h for h in (holdings or [])
                    if str(h.get("code", "")).strip() == code), None)

    buy_dates: list[str] = []
    for f in fills or []:
        if str(f.get("code", "")).strip() != code or f.get("side") != "buy":
            continue
        d = _valid_date(f.get("date"))
        if d:
            buy_dates.append(d)
    buys_today = [d for d in buy_dates if as_of and d == as_of]
    buys_earlier = [d for d in buy_dates if as_of and d < as_of]

    def mk(state: str, since: str | None, source: str, note: str) -> dict:
        sellable = {TODAY: False, EARLIER: True}.get(state)
        return {"state": state, "label": _LABEL[state], "since": since,
                "sellable": sellable, "source": source, "note": note}

    if holding is not None:
        bought = _valid_date(holding.get("bought_at"))
        if bought:
            if as_of and bought == as_of:
                return mk(TODAY, bought, "holdings.bought_at",
                          "当日建仓：T+1 今日不可卖")
            if as_of and bought > as_of:
                # 建仓日期晚于今日（录错/时区）——按当日建仓保守处理
                return mk(TODAY, bought, "holdings.bought_at",
                          f"建仓日期 {bought} 晚于交易日 {as_of}，按当日建仓保守处理")
            return mk(EARLIER, bought, "holdings.bought_at", "")
        if buys_today:
            return mk(TODAY, as_of, "fills", "持仓未录日期，但今日有买入回单 → 按当日建仓")
        if buys_earlier:
            return mk(EARLIER, max(buys_earlier), "fills",
                      "持仓未录日期，按最近一笔历史买入回单推断")
        return mk(UNKNOWN, None, "holdings(无日期)",
                  "未记录建仓日期：若为当日建仓则 T+1 今日不可卖，请补录")

    if buys_today:
        return mk(TODAY, as_of, "fills", "今日有买入回单但未录入持仓，请补录持仓")
    if buys_earlier:
        return mk(NONE, None, "",
                  "有历史买入回单但当前无持仓记录：按未建仓处理，请核对回单/持仓")
    return mk(NONE, None, "", "")


def sell_gate(kind: str, pos: dict) -> dict:
    """把卖出侧信号按持仓状态门控成「一句话结论 + 行动清单」。

    :param kind: 触发的卖出信号类型（如 ``HOLDING_STOP`` / ``PLAN_STOP`` /
                 ``PLAN_CHASE_OFF`` / ``HOLDING_MA20``）。
    :param pos: :func:`position_state` 的输出。
    :returns: ``{"state", "sellable", "headline", "advice": [str], "note"}``
    """
    state = pos.get("state", NONE)
    base = {"state": state, "sellable": pos.get("sellable"),
            "note": pos.get("note", ""), "since": pos.get("since")}

    if state == NONE:
        return {**base,
                "headline": "未建仓 → 停止建仓",
                "advice": [
                    "买入建议之后出现卖出信号：该计划已证伪，今天停止建仓、不接飞刀",
                    "已下的委托应撤单；标的退回观察池，等新结构重新生成计划",
                ]}
    if state == TODAY:
        return {**base,
                "headline": "被骗：当日建仓，T+1 锁定今日卖不掉",
                "advice": [
                    "当日买入的股份 T+1 今日不可卖：止损今天无法执行，不要刷屏找卖点",
                    "当天不补仓摊薄、不做 T（没有可卖的底仓）",
                    "规划次日出场：低开直接走；高开冲不回成本价，反弹也走",
                    "记一笔执行偏差（追高/未等确认），复盘时对照 plan §10",
                ]}
    if state == EARLIER:
        if kind in ("HOLDING_STOP", "PLAN_STOP"):
            adv = [
                "T-1 及更早建仓的股份今日可卖：跌破止损直接离场，不找理由",
                "离场后不接回：等新结构重新生成计划再考虑",
            ]
        else:
            adv = [
                "T-1 及更早建仓的股份今日可卖：趋势转弱可先减半观察",
                "满足分时偏离 + 量能衰减可做 T 降本（先卖后买回或先买后卖旧仓）",
                "做 T 必须当日了结、仓位 ≤1/3（R4 铁律）",
            ]
        return {**base, "headline": "T-1 建仓 → 今日可卖", "advice": adv}
    return {**base,
            "headline": "建仓日期未记录 → 按可卖处理，但先核对",
            "advice": [
                "默认视为 T-1 建仓（今日可卖）：触发止损/减半条件时按纪律执行",
                "若实际为当日建仓：T+1 今日卖不掉，转为「次日出场」预案",
                "请在持仓里补录建仓日期（bought_at），让 T+1 门控生效",
            ]}
