"""超跌反弹参考标准（v1，reference_only）。

它不是选股模板，也不是交易信号：只把「已经跌得多、今天收得回来」的样本
摊开，供市场读数、复盘和回测对照。任何调用方都不得把本模块的输出塞进
``entry_setups`` / ``playbook`` / ``allocations`` / 纸面执行链。

默认口径（未校准，仅是可复述的公开定义）：

* 可观察样本：有 20 日涨跌幅、非 ST、非北交所、非新股的快照行；
* 超跌：``chg_20d <= -20%``（20 个交易日累计涨跌幅）；
* 收阳收回：当日上涨、``close > open``，且收盘位置 ``(close-low)/(high-low) >= 0.6``。

两条阈值都通过 ``threshold_config`` 管理，不在一处代码里另写一套。缺
``chg_20d`` 的行不补 0，也不计入「没有超跌」的结论。
"""

from __future__ import annotations

from math import isfinite
from statistics import median
from typing import Any

from kagent.data.limit_rules import board_of, is_st

REFERENCE_VERSION = "oversold-rebound-reference-v1"

DEFAULT_OVERSOLD_20D = -20.0
DEFAULT_CLOSE_POS_MIN = 0.6
DEFAULT_MIN_UNIVERSE = 100
DEFAULT_TOP_N = 20


def _num(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) else None


def close_position(high: Any, low: Any, close: Any) -> float | None:
    """收盘在当日振幅中的位置（0=最低，1=最高）；无振幅返回 None。"""
    h, l, c = _num(high), _num(low), _num(close)
    if h is None or l is None or c is None or h <= l:
        return None
    return round(max(0.0, min(1.0, (c - l) / (h - l))), 4)


def _round2(value: Any) -> float | None:
    x = _num(value)
    return None if x is None else round(x, 2)


def _row_payload(row: dict) -> dict:
    return {
        "code": str(row.get("code") or ""),
        "name": str(row.get("name") or ""),
        "chg": _round2(row.get("chg")),
        "chg_5d": _round2(row.get("chg_5d")),
        "chg_20d": _round2(row.get("chg_20d")),
        "close_pos": close_position(row.get("high"), row.get("low"), row.get("close")),
        "amount_yi": _round2(row.get("amount_yi")),
        "vol_ratio": _round2(row.get("vol_ratio")),
    }


def _excluded(row: dict) -> bool:
    """与正式入场模板同口径：ST / 北交所 / 新股不进可交易参考池。"""
    name = str(row.get("name") or "")
    code = str(row.get("code") or "")
    return (
        bool(row.get("is_st")) or is_st(name)
        or bool(row.get("is_bj")) or board_of(code) == "BJ"
        or bool(row.get("is_new_listing"))
    )


def _is_rebound(row: dict, close_pos_min: float) -> bool:
    chg = _num(row.get("chg"))
    close = _num(row.get("close"))
    open_ = _num(row.get("open"))
    pos = close_position(row.get("high"), row.get("low"), row.get("close"))
    return (
        chg is not None and chg > 0
        and close is not None and open_ is not None and close > open_
        and pos is not None and pos >= close_pos_min
    )


def build_oversold_rebound_reference(
    snap: dict,
    *,
    oversold_20d: float = DEFAULT_OVERSOLD_20D,
    close_pos_min: float = DEFAULT_CLOSE_POS_MIN,
    min_universe: int = DEFAULT_MIN_UNIVERSE,
    top_n: int = DEFAULT_TOP_N,
) -> dict:
    """把一份 live 快照转成超跌反弹参考读数。

    只读 ``snap["_rows"]``，不写回，不依赖 strategy/live 的其他模块。
    ``available=False`` 时也必须保留 ``state="unknown"`` 和缺失原因，
    不能把「没有数据」当成「没有超跌」。
    """
    rows = snap.get("_rows")
    if not isinstance(rows, list):
        return {
            "version": REFERENCE_VERSION,
            "available": False,
            "reference_only": True,
            "is_decision": False,
            "influences_score": False,
            "state": "unknown",
            "label": "样本不足",
            "thresholds": {
                "chg_20d_max": oversold_20d,
                "close_pos_min": close_pos_min,
                "min_universe": min_universe,
                "top_n": top_n,
            },
            "counts": {},
            "rates": {},
            "items": [],
            "missing": ["snapshot._rows"],
            "note": "缺全 A 快照行，无法给出超跌反弹参考；不把缺数据读成 0 只。",
            "caveats": [
                "仅作参考标准，不是买入信号，不进入评分、仓位、模板或纸面执行链。",
            ],
        }

    eligible = [
        r for r in rows
        if isinstance(r, dict) and not _excluded(r) and _num(r.get("chg_20d")) is not None
    ]
    total_rows = len(rows)
    missing_chg_20d = sum(
        1 for r in rows if isinstance(r, dict) and _num(r.get("chg_20d")) is None
    )
    universe_n = len(eligible)

    if universe_n < int(min_universe):
        return {
            "version": REFERENCE_VERSION,
            "available": False,
            "reference_only": True,
            "is_decision": False,
            "influences_score": False,
            "state": "unknown",
            "label": "样本不足",
            "thresholds": {
                "chg_20d_max": oversold_20d,
                "close_pos_min": close_pos_min,
                "min_universe": min_universe,
                "top_n": top_n,
            },
            "counts": {
                "rows": total_rows,
                "universe": universe_n,
                "missing_chg_20d": missing_chg_20d,
            },
            "rates": {},
            "items": [],
            "missing": ["snapshot._rows[chg_20d]"],
            "note": (
                f"可评估样本仅 {universe_n} 只（需要 ≥{int(min_universe)}），"
                "不足以给出超跌反弹参考。"
            ),
            "caveats": [
                "仅作参考标准，不是买入信号，不进入评分、仓位、模板或纸面执行链。",
            ],
        }

    oversold = [
        r for r in eligible
        if (_num(r.get("chg_20d")) is not None
            and float(_num(r.get("chg_20d"))) <= float(oversold_20d))
    ]
    rebound = [r for r in oversold if _is_rebound(r, float(close_pos_min))]
    positive = [
        r for r in oversold
        if (_num(r.get("chg")) is not None and float(_num(r.get("chg"))) > 0)
    ]

    chg20s = [float(_num(r.get("chg_20d"))) for r in oversold
              if _num(r.get("chg_20d")) is not None]
    chg5s = [float(_num(r.get("chg_5d"))) for r in oversold
             if _num(r.get("chg_5d")) is not None]
    chgs = [float(_num(r.get("chg"))) for r in oversold
            if _num(r.get("chg")) is not None]

    if not oversold:
        state, label = "none", "无超跌样本"
    elif not rebound:
        state, label = ("stabilizing", "超跌后转正，尚未收阳收回"
                        if positive else "有超跌样本，未见反弹")
    else:
        state, label = "rebound", "出现超跌反弹样本"

    ordered = sorted(rebound, key=lambda r: (
        -_num(r.get("chg")), -_num(r.get("chg_20d")) if _num(r.get("chg_20d")) is not None else 0
    ))
    items = [_row_payload(r) for r in ordered[:int(top_n)]]

    def _med(values: list[float]) -> float | None:
        return round(median(values), 2) if values else None

    rates = {
        "positive_of_oversold": round(len(positive) / len(oversold), 4) if oversold else None,
        "rebound_of_oversold": round(len(rebound) / len(oversold), 4) if oversold else None,
    }
    return {
        "version": REFERENCE_VERSION,
        "available": True,
        "reference_only": True,
        "is_decision": False,
        "influences_score": False,
        "state": state,
        "label": label,
        "thresholds": {
            "chg_20d_max": oversold_20d,
            "close_pos_min": close_pos_min,
            "min_universe": min_universe,
            "top_n": top_n,
        },
        "definition": (
            f"20日涨跌幅 ≤ {float(oversold_20d):g}% 为超跌；"
            f"当日上涨、收阳且收盘位置 ≥ {float(close_pos_min):g} 为收阳收回参考。"
        ),
        "counts": {
            "rows": total_rows,
            "universe": universe_n,
            "missing_chg_20d": missing_chg_20d,
            "oversold": len(oversold),
            "positive": len(positive),
            "rebound": len(rebound),
            "items_shown": len(items),
        },
        "rates": rates,
        "medians": {
            "chg": _med(chgs),
            "chg_5d": _med(chg5s),
            "chg_20d": _med(chg20s),
        },
        "items": items,
        "missing": [],
        "note": "仅参考：把超跌与收阳收回的样本摊开；不是买入信号。",
        "caveats": [
            "阈值是未校准的透明启发式，不是预注册 OOS 结论。",
            "仅作参考标准，不进入评分、仓位、模板或纸面执行链。",
            "chg_20d 是供应商的 20 日累计涨跌幅，不是从 20 日最高点的回撤。",
            "参考池只陈述今天已经发生的形态，不预测次日收益。",
        ],
    }


def is_oversold_rebound_bar(
    bars: list[dict],
    i: int,
    *,
    oversold_20d: float = DEFAULT_OVERSOLD_20D,
    close_pos_min: float = DEFAULT_CLOSE_POS_MIN,
) -> bool:
    """历史日 K 的同口径判断，供回测参考组使用。

    与 live 的 ``chg_20d`` 同义：当前收盘 / 20 个交易日前收盘 - 1。
    缺一根或没有振幅时返回 False（不拿缺数据冒充没有超跌——调用方在
    「可评估样本」里另行计缺失；这里只是成员筛选）。
    """
    if i < 20 or i >= len(bars):
        return False
    cur, base_bar = bars[i], bars[i - 20]
    c, c0 = _num(cur.get("c")), _num(base_bar.get("c"))
    if c is None or c0 is None or c0 <= 0:
        return False
    if (c / c0 - 1.0) * 100.0 > float(oversold_20d):
        return False
    prev_c = _num(bars[i - 1].get("c"))
    if prev_c is None or prev_c <= 0:
        return False
    chg = (c / prev_c - 1.0) * 100.0
    open_, high, low = _num(cur.get("o")), _num(cur.get("h")), _num(cur.get("l"))
    if chg <= 0 or open_ is None or high is None or low is None or c <= open_:
        return False
    pos = close_position(high, low, c)
    return pos is not None and pos >= float(close_pos_min)


__all__ = [
    "DEFAULT_CLOSE_POS_MIN",
    "DEFAULT_MIN_UNIVERSE",
    "DEFAULT_OVERSOLD_20D",
    "DEFAULT_TOP_N",
    "REFERENCE_VERSION",
    "build_oversold_rebound_reference",
    "close_position",
    "is_oversold_rebound_bar",
]
