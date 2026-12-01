"""成交回单 vs 交易计划的执行偏差（纯规则，可单测）。

输入：解析后的 fills、行动台 plans、持仓。
输出：逐笔偏差 + 汇总（预案外 / 追高 / 计划未执行 / 买卖金额）。

规则只引用计划里已经公示过的价位（买点区间、止损位），不新增判断。
"""

from __future__ import annotations

from dataclasses import dataclass

from kagent.contracts.human_decision import HumanDecision
from kagent.contracts.risk import TradeIntent

CHASE_TOLERANCE = 0.02  # 高于买点上沿 2% 视为追高


def _issue(code: str, text: str) -> dict:
    return {"code": code, "text": text}

# Area 4：执行偏差来源标记
SOURCE_PROXY = "human_decision_proxy"   # 接券商前：人工决策台近似核对
SOURCE_BROKER = "broker_fill"           # 接券商后：真实成交回单


@dataclass
class ExecutionDeviation:
    """单笔执行偏差（Area 4 §4.3.1）。

    ``suggested_action`` / ``suggested_size`` 来自 TTradingAgent 的 TradeIntent；
    ``human_decision`` / ``confirmed_size`` 来自人工决策台（proxy）或成交回单
    （broker）。``deviation_pct = (确认-建议)/建议``。``off_plan`` 恒应为 False
    （经 R1/R6 校验；做双保险统计）。``source`` 标注估算来源。
    """

    date: str
    suggested_action: str
    human_decision: str
    suggested_size: float
    confirmed_size: float
    deviation_pct: float
    off_plan: bool
    source: str
    note: str

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "suggested_action": self.suggested_action,
            "human_decision": self.human_decision,
            "suggested_size": self.suggested_size,
            "confirmed_size": self.confirmed_size,
            "deviation_pct": self.deviation_pct,
            "off_plan": self.off_plan,
            "source": self.source,
            "note": self.note,
        }


def estimate_confirmed_size(
    suggested_size: float, action: str, amend_factor: float = 1.0,
) -> float:
    """proxy 路径：按人工动作估算确认规模。

    - ``reject`` → 0（不执行）；
    - ``amend`` → 建议规模 × ``amend_factor``（人工调整的缩放比例）；
    - ``confirm`` / 其它 → 建议规模不变。
    """
    if action == "reject":
        return 0.0
    if action == "amend":
        return round(suggested_size * amend_factor, 4)
    return round(float(suggested_size), 4)


def compute_deviation_pct(suggested_size: float, confirmed_size: float) -> float:
    """执行偏差率 = (确认-建议)/建议；建议为 0 时按绝对偏差归一。"""
    if suggested_size == 0:
        return 0.0 if confirmed_size == 0 else (1.0 if confirmed_size > 0 else -1.0)
    return round((confirmed_size - suggested_size) / suggested_size, 4)


def check_execution_deviation(
    *,
    date: str,
    intent: TradeIntent,
    decision: HumanDecision,
    in_pool: bool = True,
    amend_factor: float = 1.0,
    source: str = SOURCE_PROXY,
    confirmed_size_override: float | None = None,
) -> ExecutionDeviation:
    """核对单笔执行偏差（Area 4）。

    :param date: 交易日 YYYY-MM-DD。
    :param intent: TTradingAgent 的 TradeIntent（建议动作/规模）。
    :param decision: 人工决策台 HumanDecision（confirm/reject/amend）。
    :param in_pool: 标的是否在观察池（off_plan 双保险校验，对齐 R1/R6）。
    :param amend_factor: amend 时的规模缩放比例（proxy 估算用）。
    :param source: human_decision_proxy | broker_fill。
    :param confirmed_size_override: broker 路径传入真实确认规模。
    :returns: :class:`ExecutionDeviation`。
    """
    action = decision.action
    if source == SOURCE_BROKER:
        # 券商路径：confirmed_size 来自真实成交回单
        confirmed_size = float(confirmed_size_override
                               if confirmed_size_override is not None else 0.0)
        note = "真实执行偏差（券商成交回单）"
    else:
        confirmed_size = estimate_confirmed_size(intent.size_ratio, action, amend_factor)
        note = "估算，无券商回单（human_decision proxy）"

    suggested_action = intent.type or (intent.direction or "")
    return ExecutionDeviation(
        date=date,
        suggested_action=suggested_action,
        human_decision=action,
        suggested_size=float(intent.size_ratio),
        confirmed_size=confirmed_size,
        deviation_pct=compute_deviation_pct(intent.size_ratio, confirmed_size),
        off_plan=not in_pool,
        source=source,
        note=note,
    )


def summarize_deviations(rows: list[ExecutionDeviation]) -> dict:
    """聚合执行偏差率（喂给 Area 2 DeviationAggregator / 治理看板质量维度）。"""
    rows = rows or []
    if not rows:
        return {"n": 0, "deviation_rate": 0.0, "off_plan": 0, "clean": True}
    n = len(rows)
    off_plan = sum(1 for r in rows if r.off_plan)
    # 执行偏差率：确认规模偏离建议规模的绝对偏差均值
    deviation_rate = round(sum(abs(r.deviation_pct) for r in rows) / n, 4)
    return {
        "n": n,
        "deviation_rate": deviation_rate,
        "off_plan": off_plan,
        "clean": off_plan == 0 and deviation_rate == 0.0,
    }


def analyze(fills: list[dict], plans: list[dict], holdings: list[dict]) -> dict:
    plan_by = {str(p.get("code")): p for p in plans or []}
    hold_by = {str(h.get("code")): h for h in holdings or []}
    rows: list[dict] = []
    counts = {"off_plan": 0, "chase": 0, "below_stop": 0, "sell_no_position": 0,
              "average_down": 0}
    buy_amount = sell_amount = 0.0

    for f in fills or []:
        code = str(f.get("code") or "")
        side = f.get("side")
        price = float(f.get("price") or 0)
        shares = int(f.get("shares") or 0)
        amount = round(price * shares, 2)
        plan = plan_by.get(code)
        issues: list[dict] = []

        if not plan and code not in hold_by:
            issues.append(_issue("OFF_PLAN", "预案外标的（不在计划、也不在持仓）"))
            counts["off_plan"] += 1

        if side == "buy":
            buy_amount += amount
            if plan:
                lo, hi = plan["entry"]["zone"]
                if price > hi * (1 + CHASE_TOLERANCE):
                    issues.append(_issue("CHASE", f"高于买点上沿 {hi:.2f} 的 {CHASE_TOLERANCE:.0%}，属追高"))
                    counts["chase"] += 1
                elif price < float(plan["stop"]["price"]):
                    issues.append(_issue("BELOW_STOP", f"买在止损位 {plan['stop']['price']:.2f} 下方"))
                    counts["below_stop"] += 1
            elif code in hold_by:
                issues.append(_issue("AVERAGE_DOWN", "持仓加仓（未在计划内）"))
                counts["average_down"] += 1
        elif side == "sell":
            sell_amount += amount
            if code not in hold_by:
                issues.append(_issue("SELL_NO_POSITION", "无持仓卖出（回单与持仓不一致）"))
                counts["sell_no_position"] += 1

        rows.append({
            "code": code,
            "name": f.get("name") or (plan["name"] if plan else hold_by.get(code, {}).get("name", "")),
            "side": side,
            "price": round(price, 2),
            "shares": shares,
            "amount": amount,
            "time": f.get("time") or "",
            "date": f.get("date") or "",
            "plan": plan["name"] if plan else None,
            "plan_zone": [round(x, 2) for x in plan["entry"]["zone"]] if plan else None,
            "issues": issues,
        })

    filled_buy = {str(f.get("code")) for f in fills or [] if f.get("side") == "buy"}
    not_executed = [
        {"code": p["code"], "name": p["name"], "zone": [round(x, 2) for x in p["entry"]["zone"]],
         "stop": p["stop"]["price"]}
        for p in plans or [] if str(p.get("code")) not in filled_buy
    ]

    return {
        "rows": rows,
        "summary": {
            "n": len(rows),
            "buy_n": sum(1 for f in fills or [] if f.get("side") == "buy"),
            "sell_n": sum(1 for f in fills or [] if f.get("side") == "sell"),
            "buy_amount": round(buy_amount, 2),
            "sell_amount": round(sell_amount, 2),
            "net_cash": round(sell_amount - buy_amount, 2),
            **counts,
            "not_executed": len(not_executed),
            "clean": all(not r["issues"] for r in rows) and not not_executed,
        },
        "not_executed": not_executed,
    }
