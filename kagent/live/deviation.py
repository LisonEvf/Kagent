"""成交回单 vs 交易计划的执行偏差（纯规则，可单测）。

输入：解析后的 fills、行动台 plans、持仓。
输出：逐笔偏差 + 汇总（预案外 / 追高 / 计划未执行 / 买卖金额）。

规则只引用计划里已经公示过的价位（买点区间、止损位），不新增判断。
"""

from __future__ import annotations

CHASE_TOLERANCE = 0.02  # 高于买点上沿 2% 视为追高


def _issue(code: str, text: str) -> dict:
    return {"code": code, "text": text}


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
