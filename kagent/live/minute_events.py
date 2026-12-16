"""分钟事件抽取：把一只票的当日分时 → 可复核的硬事件。

## 为什么需要这一层

2026-12-16 的能力评估里，项目能给出「收盘结构 / 涨停数 / 炸板率 / 题材线」，
但给不出「9:42 浙江荣泰首封二板、09:48 新筑炸板、10:21 巨轮回封」这种事。
原始分钟线（``data/intraday/{date}.parquet``，240 点/票）是有的，缺的是把它
读成「状态迁移」的一层。这里只做纯函数：不读盘、不联网、不调用 LLM。

## 口径（全部用**分钟最后成交价**）

- 涨停态：``price >= limit_up_price - 0.005``；跌停态对称。
- ``first_limit_up``：第一次进入涨停态（*首封*，不是「最终封住」）。
- ``limit_up_break``：上一分钟仍在涨停态，这一分钟跌破涨停价（*炸板*）。
- ``limit_up_reseal``：炸板之后再次进入涨停态（*回封*）。
- 跌停同理：``first_limit_down`` / ``limit_down_open``（*翘板*）/
  ``limit_down_reseal``（*再封跌停*）。
- ``turn_red``：开盘后至少在昨收下方，第一次重回昨收上方（翻红）。
- ``fade_from_high``：盘中高点之后，从高点回落 ≥ ``fade_pct``（默认 3%）。

⚠️ 已知边界：分钟线是**分钟最后成交价**，不是逐笔。若一分钟内炸板又回封、
最后一笔仍在涨停价，这一层看不见这次开板。要拿逐笔层得接 ``transaction``。
所以这里的 `limit_up_break_count` 是「分钟级可见开板次数」而不是交易所口径的开板次数。
``seal_stats.seal_time_from_minutes`` 只看首封；本模块把状态机补齐。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import time as _dt_time
from typing import Any

# 与 seal_stats 同一容差（元）
PRICE_TOL = 0.005
# 冲高回落判定：从盘中高点回落多少（%）算一次事件
DEFAULT_FADE_PCT = 3.0

EVENT_LABELS = {
    "first_limit_up": "首封涨停",
    "limit_up_break": "炸板",
    "limit_up_reseal": "回封",
    "first_limit_down": "跌停",
    "limit_down_open": "翘板",
    "limit_down_reseal": "再封跌停",
    "turn_red": "翻红",
    "fade_from_high": "冲高回落",
}

_BOARD_LABELS = {
    1: "首板", 2: "二板", 3: "三板", 4: "四板", 5: "五板",
    6: "六板", 7: "七板", 8: "八板", 9: "九板", 10: "十板",
}


def hhmm(v: Any) -> str:
    """``datetime.time`` / ``"9:42"`` / ``"09:42:00"`` → ``"09:42"``。"""
    if isinstance(v, _dt_time):
        return f"{v.hour:02d}:{v.minute:02d}"
    s = str(v or "").strip()
    parts = s.split(":")
    try:
        h = int(parts[0] or 0)
        m = int(parts[1] or 0)
    except (TypeError, ValueError, IndexError):
        return ""
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return ""
    return f"{h:02d}:{m:02d}"


def board_label(n: int | None) -> str:
    """连板数 → 中文板名；未知返回空串。"""
    n = int(n or 0)
    if n <= 0:
        return ""
    return _BOARD_LABELS.get(n, f"{n}板")


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _pct(price: float | None, pre_close: float | None) -> float | None:
    if price is None or pre_close is None or pre_close <= 0:
        return None
    return round((price / pre_close - 1.0) * 100.0, 2)


def _points(rows: Iterable[dict]) -> list[tuple[str, float, float]]:
    """规整成按时间升序的 ``(HH:MM, price, vol)``，丢掉无效价。

    接受 dict 行（parquet / ``stock_tick`` 的形态）或者已规整的
    ``(time, price, vol)`` 三元组（建库侧逐组遍历时少建一层 dict）。
    """
    out: list[tuple[str, float, float]] = []
    for r in rows or []:
        if isinstance(r, dict):
            t = hhmm(r.get("time"))
            px = _num(r.get("price"))
            vol = _num(r.get("vol")) or 0.0
        else:
            t = hhmm(r[0])
            px = _num(r[1])
            vol = _num(r[2]) if len(r) > 2 else 0.0
        if not t or px is None or px <= 0:
            continue
        out.append((t, px, vol))
    out.sort(key=lambda x: x[0])
    return out


def extract_stock_events(
    rows: Iterable[dict],
    *,
    code: str,
    name: str = "",
    date: str = "",
    pre_close: float | None = None,
    limit_up_price: float | None = None,
    limit_down_price: float | None = None,
    boards: int = 0,
    prev_limit_up: bool = False,
    fade_pct: float = DEFAULT_FADE_PCT,
) -> dict[str, Any]:
    """把一只票的分时抽成 profile（含 events 列表）。

    ``rows`` 至少要有 ``time`` 与 ``price``（``data/intraday`` / ``stock_tick``
    的返回都能直接喂）。缺昨收或涨跌停价时，相应状态机不工作（不会猜）。
    """
    pts = _points(rows)
    code = str(code or "").strip()
    name = str(name or "")
    pre_close = _num(pre_close)
    lu = _num(limit_up_price)
    ld = _num(limit_down_price)
    lu = lu if (lu and lu > 0) else None
    ld = ld if (ld and ld > 0) else None

    out: dict[str, Any] = {
        "code": code, "name": name, "date": date,
        "pre_close": pre_close,
        "limit_up_price": round(lu, 3) if lu else None,
        "limit_down_price": round(ld, 3) if ld else None,
        "boards": int(boards or 0), "board_label": board_label(boards),
        "prev_limit_up": bool(prev_limit_up),
        "n_minutes": len(pts),
        "first_limit_up": None, "last_limit_up": None,
        "limit_up_sealed_close": False, "limit_up_failed": False,
        "limit_up_break_count": 0, "limit_up_reseal_count": 0,
        "limit_up_sealed_minutes": 0,
        "first_limit_down": None, "last_limit_down": None,
        "limit_down_sealed_close": False,
        "limit_down_open_count": 0, "limit_down_reseal_count": 0,
        "limit_down_open_times": [],
        "turned_red": None,
        "faded": False,
        "events": [],
    }
    if not pts:
        return out

    raw_events: list[tuple[str, int, dict]] = []
    seq = 0

    def add_event(t: str, typ: str, px: float, **extra) -> None:
        nonlocal seq
        seq += 1
        ev = {
            "time": t, "type": typ, "label": EVENT_LABELS.get(typ, typ),
            "code": code, "name": name, "price": round(px, 3),
            "pct": _pct(px, pre_close),
            "boards": int(boards or 0),
            "board_label": board_label(boards),
        }
        ev.update(extra)
        raw_events.append((t, seq, ev))

    first_px = pts[0][1]
    last_px = pts[-1][1]
    out["open_price"] = round(first_px, 3)
    out["close_price"] = round(last_px, 3)
    out["open_pct"] = _pct(first_px, pre_close)
    out["close_pct"] = _pct(last_px, pre_close)

    # ---- 盘中高 / 低 ----
    hi = max(pts, key=lambda x: (x[1], -int(x[0].replace(":", ""))))
    lo = min(pts, key=lambda x: (x[1], int(x[0].replace(":", ""))))
    out["high"] = round(hi[1], 3)
    out["high_time"] = hi[0]
    out["high_pct"] = _pct(hi[1], pre_close)
    out["low"] = round(lo[1], 3)
    out["low_time"] = lo[0]
    out["low_pct"] = _pct(lo[1], pre_close)
    out["drawdown_from_high_pct"] = round((hi[1] - last_px) / hi[1] * 100.0, 2) if hi[1] else None

    # ---- 涨停 / 炸板 / 回封 ----
    touched = False
    prev_up = False
    for t, px, _ in pts:
        up = bool(lu and px >= lu - PRICE_TOL)
        if up:
            out["limit_up_sealed_minutes"] += 1
        if up and not prev_up:
            if not touched:
                touched = True
                out["first_limit_up"] = t
                extra = {"detail": (f"{board_label(boards)} 首封" if boards else "首封")}
                add_event(t, "first_limit_up", px, **extra)
            else:
                out["limit_up_reseal_count"] += 1
                add_event(t, "limit_up_reseal", px)
        elif prev_up and not up:
            out["limit_up_break_count"] += 1
            add_event(t, "limit_up_break", px)
        prev_up = up
    if pts:
        last_up = bool(lu and pts[-1][1] >= lu - PRICE_TOL)
        out["limit_up_sealed_close"] = bool(touched and last_up)
        out["limit_up_failed"] = bool(touched and not last_up)
        out["last_limit_up"] = max(
            (t for t, px, _ in pts if lu and px >= lu - PRICE_TOL), default=None
        )

    # ---- 跌停 / 翘板 / 再封 ----
    touched_down = False
    prev_down = False
    for t, px, _ in pts:
        down = bool(ld and px <= ld + PRICE_TOL)
        if down and not prev_down:
            if not touched_down:
                touched_down = True
                out["first_limit_down"] = t
                add_event(t, "first_limit_down", px)
            else:
                out["limit_down_reseal_count"] += 1
                add_event(t, "limit_down_reseal", px)
        elif prev_down and not down:
            out["limit_down_open_count"] += 1
            out["limit_down_open_times"].append(t)
            add_event(t, "limit_down_open", px)
        prev_down = down
    if touched_down:
        out["last_limit_down"] = max(t for t, px, _ in pts if ld and px <= ld + PRICE_TOL)
        out["limit_down_sealed_close"] = bool(ld and pts[-1][1] <= ld + PRICE_TOL)

    # ---- 翻红（曾在水下，第一次回到昨收上方）----
    if pre_close and pre_close > 0:
        below = False
        low_pct_before = None
        for t, px, _ in pts:
            p = (px / pre_close - 1.0) * 100.0
            if p < 0:
                below = True
                low_pct_before = p if low_pct_before is None else min(low_pct_before, p)
            if below and p > 0:
                out["turned_red"] = t
                add_event(t, "turn_red", px,
                          low_pct_before=round(low_pct_before, 2) if low_pct_before is not None else None)
                break

    # ---- 冲高回落 ----
    hi_i = next(i for i, x in enumerate(pts) if x[0] == hi[0] and x[1] == hi[1])
    # 「冲高回落」先得是冲高：高点在昨收上方。否则像 9.6 → 9.0 的跌停票
    # 也会被判成冲高回落，把真正的事件流淹掉。
    # 摸过涨停的票，回落已经被「炸板」表达；再记一次「冲高回落」只会双重计数。
    if (fade_pct and fade_pct > 0 and hi_i < len(pts) - 1 and hi[1] > 0
            and pre_close and hi[1] > pre_close and not touched):
        for t, px, _ in pts[hi_i + 1:]:
            if (hi[1] - px) / hi[1] * 100.0 >= fade_pct:
                out["faded"] = True
                out["fade_time"] = t
                add_event(t, "fade_from_high", px,
                          high=round(hi[1], 3), high_time=hi[0],
                          drawdown_pct=round((hi[1] - px) / hi[1] * 100.0, 2))
                break

    # ---- 稳定 event id（按时间顺序）----
    raw_events.sort(key=lambda x: (x[0], x[1]))
    compact = date.replace("-", "")
    for i, (_, _, ev) in enumerate(raw_events, 1):
        ev["id"] = f"EVT-{compact}-{code}-{i:02d}"
        ev["date"] = date
    out["events"] = [ev for _, _, ev in raw_events]
    return out


def is_limit_price_settings(limit_pct: float | None) -> dict[str, float]:
    """``limit_pct``（百分数，如 10.0）→ 上下浮比例（小数）。仅供取价用。"""
    try:
        p = float(limit_pct) / 100.0
    except (TypeError, ValueError):
        return {}
    return {"up": p, "down": p} if p > 0 else {}


__all__ = [
    "DEFAULT_FADE_PCT",
    "EVENT_LABELS",
    "PRICE_TOL",
    "board_label",
    "extract_stock_events",
    "hhmm",
]
