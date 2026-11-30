"""Auction / board / intraday helpers for the A-share watch system.

Standard library only.  No I/O, no network, no global state, no printing.
All public functions are defensive: malformed input never raises.
"""

from typing import Any, Optional


def _safe_float(value: Any) -> Optional[float]:
    """Return ``value`` as float or ``None`` when it cannot be interpreted."""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return num


def _round2(value: Any) -> float:
    """Coerce ``value`` to a float rounded to 2 decimals, defaulting to 0."""
    num = _safe_float(value)
    if num is None:
        return 0.0
    return round(num, 2)


def _round4(value: Any) -> float:
    """Coerce ``value`` to a float rounded to 4 decimals, defaulting to 0."""
    num = _safe_float(value)
    if num is None:
        return 0.0
    return round(num, 4)


def _safe_int(value: Any) -> int:
    """Coerce ``value`` to an int, defaulting to 0 on bad input."""
    num = _safe_float(value)
    if num is None:
        return 0
    return int(round(num))


def _hhmm(time_str: Any) -> str:
    """Extract the ``HH:MM`` prefix from a time string, tolerating junk."""
    if not isinstance(time_str, str):
        return ""
    text = time_str.strip()
    if not text:
        return ""
    head = text.split(":", 1)[0].strip()
    body = text[3:5] if len(text) >= 5 else ""
    if not body.isdigit():
        return ""
    return f"{head}:{body}"


def _clamp(value: float, low: float, high: float) -> float:
    """Clamp ``value`` into the inclusive ``[low, high]`` range."""
    return max(low, min(high, value))


def _uniform_sample(values: list, count: int) -> list:
    """Return up to ``count`` evenly spaced samples (always including ends)."""
    n = len(values)
    if n == 0:
        return []
    if count <= 1:
        return [values[0]]
    if count >= n:
        return list(values)
    step = (n - 1) / (count - 1)
    seen = set()
    out = []
    for i in range(count - 1):
        idx = int(round(i * step))
        if idx in seen:
            continue
        seen.add(idx)
        out.append(values[idx])
    out.append(values[-1])
    return out


def summarize_auction(items: list, pre_close: float) -> dict:
    """Summarise a call-auction series from ``opentdx stock_auction``.

    ``items`` is a time-ascending list of dicts shaped like::

        {"time": "09:15:00", "price": 116.48, "matched": 11, "unmatched": -260}

    ``price`` may be ``0``/``None`` and ``matched``/``unmatched`` may be
    negative; every problem is tolerated.  Percentages use the ``%`` unit.
    """
    clean: list[dict] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        price = _safe_float(raw.get("price"))
        if price is None or price <= 0:
            continue
        clean.append(
            {
                "t": _hhmm(raw.get("time")),
                "p": price,
                "m": _safe_int(raw.get("matched")),
                "u": _safe_int(raw.get("unmatched")),
            }
        )

    pre_close_r = _round2(pre_close)
    if len(clean) < 2:
        return {
            "ok": False,
            "pre_close": pre_close_r,
            "last_price": 0.0,
            "open_pct": 0.0,
            "matched_last": 0,
            "unmatched_last": 0,
            "trend": "平",
            "series": [],
            "n": 0,
        }

    first_price = clean[0]["p"]
    last_price = clean[-1]["p"]
    open_pct = round((last_price / pre_close_r - 1) * 100, 2) if pre_close_r > 0 else 0.0
    if last_price > first_price * 1.005:
        trend = "抬价"
    elif last_price < first_price * 0.995:
        trend = "压价"
    else:
        trend = "平"

    series_in = [
        {"t": c["t"], "p": _round2(c["p"]), "m": c["m"]} for c in clean
    ]
    sampled = _uniform_sample(series_in, 40)

    return {
        "ok": True,
        "pre_close": pre_close_r,
        "last_price": _round2(last_price),
        "open_pct": open_pct,
        "matched_last": clean[-1]["m"],
        "unmatched_last": clean[-1]["u"],
        "trend": trend,
        "series": sampled,
        "n": len(clean),
    }


def summarize_board_open(members: list) -> dict:
    """Summarise how a board's constituents opened relative to their prev close.

    ``members`` is a list of dicts shaped like::

        {"code": "300308", "name": "中际旭创", "open": 434.95,
         "pre_close": 430.18, "close": 516.15}

    A stock counts as "high open" when ``open > pre_close`` (both > 0),
    "flat" when equal, and "low open" when ``open < pre_close``.
    """
    n = 0
    up_open = 0
    flat_open = 0
    down_open = 0
    candidates: list[dict] = []

    for raw in members or []:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        name = name if isinstance(name, str) else str(name)
        open_p = _safe_float(raw.get("open"))
        pre_close = _safe_float(raw.get("pre_close"))
        if open_p is None or pre_close is None or open_p <= 0 or pre_close <= 0:
            continue

        n += 1
        if open_p > pre_close:
            up_open += 1
            candidates.append({"name": name, "open_pct": round((open_p / pre_close - 1) * 100, 2)})
        elif open_p < pre_close:
            down_open += 1
        else:
            flat_open += 1

    ratio = round(up_open / n, 4) if n else 0.0
    if n == 0:
        label = "无数据"
    elif ratio >= 0.5:
        label = "高开过半"
    elif ratio >= 0.4:
        label = "高开不足"
    else:
        label = "低开为主"

    strong = sorted(candidates, key=lambda c: c["open_pct"], reverse=True)[:3]

    return {
        "n": n,
        "up_open": up_open,
        "flat_open": flat_open,
        "down_open": down_open,
        "ratio": ratio,
        "label": label,
        "strong": strong,
    }


def intraday_t(points: list, pre_close: float, dev_th: float = 3.0) -> dict:
    """Summarise a 1-minute intraday tick series.

    ``points`` is a time-ascending list shaped like::

        {"t": "09:30", "p": 10.2, "avg": 10.18, "v": 1200}

    ``p``/``avg`` may be ``0``; every problem is tolerated.  ``pre_close`` is
    accepted for interface compatibility but not required by the metrics.

    ``dev_th`` is the deviation threshold (percent) used for the 正T/反T side
    hint.  The default 3.0 matches the main-board convention; callers should
    pass a board-aware value (创业板/科创板/北交所 tolerate larger swings —
    see ``kagent.data.limit_rules.t_dev_pct``, D7-16).
    """
    try:
        dev_th = float(dev_th)
    except (TypeError, ValueError):
        dev_th = 3.0
    if dev_th <= 0:
        dev_th = 3.0
    observe = f"观察（不满足偏离{dev_th:g}%或量能未衰减）"
    clean: list[dict] = []
    for raw in points or []:
        if not isinstance(raw, dict):
            continue
        price = _safe_float(raw.get("p"))
        avg = _safe_float(raw.get("avg"))
        if price is None or avg is None or price <= 0 or avg <= 0:
            continue
        clean.append(
            {
                "p": price,
                "avg": avg,
                "v": _safe_float(raw.get("v")) or 0.0,
            }
        )

    ok = len(clean) >= 10
    if not clean:
        return {
            "ok": False,
            "last_p": 0.0,
            "avg": 0.0,
            "deviation_pct": 0.0,
            "vol_ratio": 1.0,
            "side": observe,
            "reason": "无有效分时点",
        }

    last_p = clean[-1]["p"]
    avg = clean[-1]["avg"]
    deviation_pct = round((last_p / avg - 1) * 100, 2) if avg > 0 else 0.0

    recent = [c["v"] for c in clean[-5:]]
    earlier = [c["v"] for c in clean[-10:-5]]
    recent_avg = sum(recent) / len(recent) if recent else 0.0
    earlier_avg = sum(earlier) / len(earlier) if earlier else 0.0
    vol_ratio = round(recent_avg / earlier_avg, 2) if earlier_avg > 0 else 1.0

    if deviation_pct >= dev_th and vol_ratio < 1:
        side = "反T（先卖后接）"
    elif deviation_pct <= -dev_th and vol_ratio < 1:
        side = "正T（先接后卖）"
    else:
        side = observe

    reason = f"偏离 {deviation_pct:+.2f}%，后5分钟量能 {vol_ratio:.2f}x"

    return {
        "ok": ok,
        "last_p": _round2(last_p),
        "avg": _round2(avg),
        "deviation_pct": deviation_pct,
        "vol_ratio": vol_ratio,
        "side": side,
        "reason": reason,
    }


def auction_verdict(board_ratio: float, leader_open_pct: float, leader_name: str = "龙头",
                    chase_max: float = 5.0) -> dict:
    """把「竞价三看」压成一个可执行结论。

    参数：``board_ratio`` 板块高开家数占比（0~1），``leader_open_pct`` 龙头竞价末价相对昨收（%），
    ``chase_max`` 分板「溢价被吃」高开票（%，D7-16：主板 5 / 创业·科创 8 / 北交 12 / ST 2.5，
    调用方按龙头所属板块用 ``kagent.data.limit_rules.chase_open_max`` 传入）。
    返回 ``{"level": ok|half|wait|no, "text": str, "checks": [...]}``。
    """
    ratio = float(board_ratio or 0.0)
    open_pct = float(leader_open_pct or 0.0)
    try:
        chase_max = float(chase_max)
    except (TypeError, ValueError):
        chase_max = 5.0
    over = open_pct > chase_max
    checks = [
        {"k": "板块高开家数 ≥50%", "ok": ratio >= 0.5, "value": f"{ratio * 100:.1f}%"},
        {"k": f"{leader_name} 高开 ≥2%", "ok": open_pct >= 2.0, "value": f"{open_pct:+.2f}%"},
        {"k": f"高开未超溢价被吃线 {chase_max:g}%", "ok": not over, "value": f"{open_pct:+.2f}%"},
        {"k": "竞价量比 ≥1.2", "ok": False, "value": "缺昨日同期竞价量"},
    ]
    if over:
        level, text = "no", (
            f"{leader_name} 竞价高开 {open_pct:+.2f}% 已超过溢价被吃线 {chase_max:g}%："
            f"隔夜溢价被吃 → 停止追高、停止建仓；持仓按止损位管理"
        )
    elif ratio >= 0.5 and open_pct >= 2.0:
        level, text = "ok", "竞价达标：可按计划开首笔（≤单票上限一半），开盘 30 分钟再看板块涨停"
    elif ratio >= 0.5 and open_pct >= 0.0:
        level, text = "half", f"板块达标但{leader_name}溢价不足：只做半仓试错，等 9:45 板块涨停确认再加"
    elif ratio >= 0.4:
        level, text = "wait", "高开不足（40%~50%）：只做观察池核心，不扩池、不开新标的"
    else:
        level, text = "no", "低开为主：今天不开新仓，持仓按止损位管理"
    return {"level": level, "text": text, "checks": checks}
