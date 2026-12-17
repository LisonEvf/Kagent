"""聚焦观察（focus watch）：从观察名单里挑「加速上涨」或「题材线引领」的标的。

## 为什么要有这一层

用户反馈：**「目前对封死涨停板的标的关注过多，应当聚焦观察名单中的
加速上涨或者对其题材线表现出引领作用的标的」**。

封死涨停的含义是「买不到、接力结果已定」——它只能当主线强度的**证据**，
不该再占据「现在盯谁」的位置。真正值得盯的是**还在动**的：

- **加速上涨**：未封板、涨幅明显强于自身近 5 日日均、放量、贴近日内高点；
- **题材线引领**：在其所属题材线里是规则认定的 龙头 / 先锋 / 中军，
  且这条线本身是强的。

这两个信号都由**当时可见的字段**算出（`_rows` 的 chg / vol_ratio / high /
chg_5d、`theme_lines.lines[].roles`），每条结论都给出 `why` 与 `facts`，
不调用 LLM、不产生交易指令。

## 不是什么

- 不是「可买清单」：只是**聚焦观察**的排序与过滤；买不买仍由剧本/7 闸/凯利决定。
- 不是「所有关注」的替代：完整关注仍看 观察池 / 候选雷达 / 关注档案；
  这里只回答「如果只看几只，看哪几只」。
- 不把封死涨停叫做「坏」：它仍然出现在观察池与关注档案里，只是不占聚焦位。
"""

from __future__ import annotations

from typing import Any

# ------------------------------------------------------------------ 阈值（透明、可复核）

#: 最多返回多少只聚焦标的（按 score 取前 N）
FOCUS_MAX = 12

#: 加速上涨：当日涨幅下限（%）
ACCEL_MIN_CHG = 3.0
#: 加速上涨：量比下限
ACCEL_MIN_VOL_RATIO = 1.3
#: 加速上涨：今日涨幅 − 近 5 日日均涨幅（百分点）——衡量「今天比前几天更猛」
ACCEL_MIN_ABOVE_AVG5 = 1.5
#: 加速上涨：现价 / 日内最高价 的下限（贴近日内高点，没被回落打下来）
ACCEL_MIN_HIGH_PROX = 0.97

#: 题材线引领：线内被规则认定的引领角色
LEAD_ROLES = ("龙头", "先锋", "中军")
#: 题材线引领：所属线涨幅下限（%）
LEAD_MIN_LINE_CHG = 3.0

_LABELS = {"accel": "加速上涨", "lead": "题材线引领"}


def _f(v: Any) -> float:
    try:
        x = float(v)
        return x if x == x else 0.0
    except (TypeError, ValueError):
        return 0.0


def _row_map(snap: dict) -> dict[str, dict]:
    """全 A 行 → {code: row}；没有 `_rows` 时退回 leaders（字段少一些）。"""
    rows = snap.get("_rows") or []
    m: dict[str, dict] = {str(r.get("code") or ""): r for r in rows if r.get("code")}
    if not m:
        for r in snap.get("leaders") or []:
            if r.get("code"):
                m[str(r["code"])] = r
    return m


def _watch_codes(snap: dict, bootstrap: dict | None) -> set[str]:
    """观察名单的股票池：观察池 L2 + 市场龙头 + 题材线的 龙头/先锋/中军。"""
    codes: set[str] = set()
    wl = (bootstrap or {}).get("watchlist") or {}
    for x in wl.get("L2") or []:
        if x.get("code"):
            codes.add(str(x["code"]))
    for x in snap.get("leaders") or []:
        if x.get("code"):
            codes.add(str(x["code"]))
    for x in (bootstrap or {}).get("market", {}).get("leaders") or []:
        if x.get("code"):
            codes.add(str(x["code"]))
    tl = snap.get("theme_lines") or {}
    for line in tl.get("lines") or []:
        for r in line.get("roles") or []:
            if r.get("code") and r.get("role") in LEAD_ROLES:
                codes.add(str(r["code"]))
    return codes


def _line_leadership(snap: dict) -> dict[str, list[dict]]:
    """code → 它在哪些题材线里是引领角色（龙头/先锋/中军，且该线够强）。"""
    out: dict[str, list[dict]] = {}
    tl = snap.get("theme_lines") or {}
    for line in tl.get("lines") or []:
        line_chg = _f(line.get("chg"))
        heat_trend = line.get("heat_trend")
        strong = line_chg >= LEAD_MIN_LINE_CHG or heat_trend == "up"
        if not strong:
            continue
        for r in line.get("roles") or []:
            role = r.get("role")
            if role not in LEAD_ROLES or not r.get("code"):
                continue
            code = str(r["code"])
            out.setdefault(code, []).append({
                "line_id": str(line.get("line_id") or ""),
                "line_name": str(line.get("name") or ""),
                "role": str(role),
                "line_chg": round(line_chg, 2),
                "heat_trend": heat_trend,
                "heat_delta": line.get("heat_delta"),
            })
    return out


def build_focus(snap: dict, bootstrap: dict | None = None, *,
                limit: int = FOCUS_MAX) -> dict:
    """从观察名单里选出聚焦标的（加速上涨 / 题材线引领），封死涨停不进聚焦。

    :param snap: market snapshot（含 `_rows` / `leaders` / `theme_lines`）
    :param bootstrap: 可选（用来取 ``watchlist.L2``）
    :returns: ``{"as_of", "items": [...], "summary": {...}, "note": ...}``
    """
    snap = snap or {}
    rows = _row_map(snap)
    universe = _watch_codes(snap, bootstrap)
    leads = _line_leadership(snap)

    items: list[dict] = []
    n_sealed = 0
    n_scanned = 0

    for code in sorted(universe):
        row = rows.get(code)
        if not row:
            continue
        n_scanned += 1
        is_limit_up = bool(row.get("is_limit_up"))
        if is_limit_up:
            # 封死涨停：买不到、接力结果已定 —— 不占聚焦位（仍在观察池/档案里）
            n_sealed += 1
            continue

        chg = _f(row.get("chg"))
        vr = _f(row.get("vol_ratio"))
        high = _f(row.get("high"))
        close = _f(row.get("close"))
        chg5 = _f(row.get("chg_5d"))
        avg5 = chg5 / 5.0
        gap = (high - close) / high * 100.0 if high > 0 else 0.0
        high_prox = close / high if high > 0 else 0.0
        amount = _f(row.get("amount_yi") or (row.get("amount") or 0) / 1e8)
        main = _f(row.get("main_net"))
        main_yi = main / 1e8 if abs(main) > 1e6 else main    # 行字段是元，龙头字段是亿
        above_avg = chg - avg5

        why: list[str] = []
        signals: list[str] = []

        # ① 加速上涨（价格加速 + 放量 + 贴近日内高点 + 强于自身 5 日均）
        if (chg >= ACCEL_MIN_CHG and vr >= ACCEL_MIN_VOL_RATIO
                and high_prox >= ACCEL_MIN_HIGH_PROX
                and above_avg >= ACCEL_MIN_ABOVE_AVG5):
            signals.append("accel")
            why.append(
                f"加速：今日 {chg:+.2f}% · 量比 {vr:.2f} · 距日内高点 {gap:.1f}%"
                f" · 5日日均 {avg5:+.2f}%（今日高 {above_avg:+.1f} 个点）"
            )

        # ② 题材线引领（线内 龙头/先锋/中军，且该线是强的）
        my_lines = leads.get(code) or []
        if my_lines:
            signals.append("lead")
            ln = my_lines[0]
            trend = ""
            if ln.get("heat_trend"):
                trend = f" · 热度 {ln['heat_trend']}" + (
                    f" ({ln['heat_delta']:+.2f})" if isinstance(ln.get("heat_delta"), (int, float)) else "")
            why.append(
                f"引领：{ln['line_name']} · 线内{ln['role']}（所属线 {ln['line_chg']:+.2f}%{trend}）"
            )
            for extra in my_lines[1:3]:
                why.append(f"亦领：{extra['line_name']} · 线内{extra['role']}")

        if not signals:
            continue

        score = (50 if "accel" in signals else 0) + (40 if "lead" in signals else 0) + min(max(chg, 0), 20)
        items.append({
            "code": code,
            "name": str(row.get("name") or ""),
            "chg": round(chg, 2),
            "close": round(close, 2),
            "signals": signals,
            "signal_labels": [_LABELS[s] for s in signals],
            "why": why,
            "score": round(score, 1),
            "lines": [{"line_id": x["line_id"], "line_name": x["line_name"],
                       "role": x["role"], "line_chg": x["line_chg"]} for x in my_lines[:3]],
            "facts": {
                "chg": round(chg, 2), "chg_5d": round(chg5, 2), "chg_20d": round(_f(row.get("chg_20d")), 2),
                "vol_ratio": round(vr, 2), "high_prox": round(high_prox, 3),
                "amount_yi": round(amount, 2), "main_net_yi": round(main_yi, 2),
                "turnover": round(_f(row.get("turnover")), 2),
                "is_limit_up": False,
            },
        })

    items.sort(key=lambda x: (-x["score"], -x["chg"]))
    items = items[: limit or FOCUS_MAX]

    return {
        "as_of": str(snap.get("as_of") or ""),
        "items": items,
        "summary": {
            "n": len(items),
            "n_accel": sum(1 for x in items if "accel" in x["signals"]),
            "n_lead": sum(1 for x in items if "lead" in x["signals"]),
            "n_both": sum(1 for x in items if len(x["signals"]) > 1),
            "n_scanned": n_scanned,
            "n_sealed_excluded": n_sealed,
        },
        "note": (
            "聚焦观察：剔除封死涨停（买不到）后，只看加速上涨或题材线引领的标的。"
            "只做观察排序，不是买入建议；买不买仍由剧本/风控闸门决定。"
        ),
    }


__all__ = ["build_focus", "FOCUS_MAX"]
