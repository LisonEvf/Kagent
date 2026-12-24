"""5 分钟量能结构 v0（盘后复盘参考层）。

## 它回答什么

比较一天里「上涨的 5 分钟桶」和「下跌的 5 分钟桶」的**每分钟成交量**，
再叠加位置（盘前 pos120/pos250、日内收盘位置）和时点（同时点历史基线），
给出一个**可证伪的资金行为假设**。

## 它不回答什么

1 分钟 / 5 分钟 K 线只有总成交量，没有主动买卖方向。这里的结果是
「行为假设」，**不是**「真实资金意图」；不构成交易建议。

## 口径（v0，全部可在下面的字段里反查）

- 5 分钟桶按 ``scanner_core.bars.minute_index`` 对齐，不按行号硬切；
- 价格用**差分 VWAP**（``bars.filled``），不是分钟末价；
- 桶方向 = 本桶末差分 VWAP / 上一桶末差分 VWAP - 1；
  连续同向的桶合成一条 leg，中性桶单独成 leg，不计入涨跌量；
- **09:30 桶**含集合竞价撮合量、**14:55 桶**含收盘竞价，两个桶的成交量
  从比较里剔除（价格仍用于给下一桶提供前收参考）；
- 同时点量能基线 = 该股之前 20 个交易日、同一 5 分钟桶的成交量均值 / 标准差。
  多桶合并时 ``sigma = sqrt(sum(sigma_b^2))``（与 scanner 的 DEC-16 同口径）；
- 量能比较用**每分钟量**，避免不同方向的持续时间不同；
- 位置用截至分析日前一交易日的 ``pos120/pos250``（与 scanner 盘前语境同源）。

## 纪律

- 基线不足（n_valid < 5）时 ``z=None``，不返回 0 冒充当「中性」；
- 位置未知 / 量能一侧为 0 时，假设直接标「待定」；
- v0 的 1.25 / 0.80 分界阈值**未校准**，仅用于把数据摆出来看效果；
- 这是盘后复盘层，不产生开仓指令，也不接入风控 / 预案。
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from kagent.scanner_core.bars import (
    TOTAL_MINUTES,
    build_day_bars,
    index_to_label,
    minute_index,
)

WINDOW_MINUTES = 5
N_BUCKETS = TOTAL_MINUTES // WINDOW_MINUTES  # 48
LOOKBACK_DAYS = 20
MIN_VALID_DAYS = 5

# 09:30 桶含集合竞价撮合量；14:55 桶含 14:57–14:59 收盘竞价。
EXCLUDED_BUCKETS = (0, N_BUCKETS - 1)

# v0 启发式（未校准）。只用于把材料归类，不是已验证的阈值。
ASYMMETRY_UP = 1.25
ASYMMETRY_DOWN = 0.80
CLOSE_POS_MID = 0.50
# v1 pilot：区分「绝对放量」与「缩量里的相对占优」。未校准，仅用于把材料分开看。
ABS_UP_Z = 0.5
ABS_UP_REL = 1.0

# v0.1 = v0 + mid 分支修复（不改阈值）；任何行为变更都必须升版本，便于回测/UI 对账。
RULE_VERSION = "volstruct-v1-pilot"
DISCLAIMER = (
    "仅为 1 分钟线派生的资金行为假设，不是真实资金意图；K 线没有主动买卖方向。"
    "不做买卖建议。阈值未经统计校准，仅供复盘参考。"
)


def _f(v: Any) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return x


def _num(v: Any, nd: int | None = 2) -> float | None:
    """有限数 → JSON 可序列化的 float；NaN/inf → None。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return round(x, nd) if nd is not None else x


def _volume_regime(up: dict | None, down: dict | None) -> str:
    """v1 pilot：绝对放量 / 仅相对占优（两边都缩量）/ 混合 / 未知。

    量速比只回答「上涨比下跌多」，不回答「是否比自身平时放量」。
    两边 z 都为负时，ratio≥1.25 可能只是下跌缩得更多 → 不能叫放量承接。
    """
    up = up or {}
    down = down or {}
    uz, dz = up.get("z"), down.get("z")
    ur = up.get("rel")
    if uz is None and ur is None:
        return "unknown"
    if uz is not None and dz is not None and uz < 0 and dz < 0:
        return "relative_only"
    if (uz is not None and uz >= ABS_UP_Z) or (ur is not None and ur >= ABS_UP_REL):
        return "absolute_expansion"
    return "mixed"


def _trend_context(position: dict | None) -> str:
    """v1 pilot：把日线 trend/phase 纳入语境；下跌趋势里的低位不是「底」。"""
    p = position or {}
    label = str(p.get("label") or "unknown")
    if not p.get("available") or label == "unknown":
        return "unknown"
    trend = str(p.get("trend") or "")
    phase = str(p.get("phase") or "")
    if label == "low":
        if trend == "down":
            return "low_downtrend_late" if phase in ("mid", "late") else "low_downtrend"
        if trend == "up":
            return "low_uptrend"
    if label == "high" and trend == "up":
        return "high_uptrend"
    if trend == "range":
        return "range"
    return "other"


def _side_efficiency(legs: list[dict], direction: str, rel: float | None) -> float | None:
    """v1 pilot：该方向 leg 的累计 |涨跌%| × 100 ÷ 该方向量能倍数（rel）。"""
    if rel is None or rel <= 0:
        return None
    moves = [abs(float(l.get("ret_pct"))) for l in legs
             if l.get("dir") == direction and l.get("ret_pct") is not None]
    if not moves:
        return None
    return _num(sum(moves) * 100.0 / rel, 3)


def _excluded_meta() -> list[dict]:
    return [
        {"t": index_to_label(EXCLUDED_BUCKETS[0] * WINDOW_MINUTES),
         "why": "含集合竞价撮合量"},
        {"t": index_to_label(EXCLUDED_BUCKETS[-1] * WINDOW_MINUTES),
         "why": "含收盘集合竞价"},
    ]


# ───────────────────────── 5 分钟桶 ─────────────────────────

def _bucket_series(rows: list[dict], window: int = WINDOW_MINUTES) -> tuple[list[dict], list[int]]:
    """把 1 分钟行变成按时间对齐的 N 分钟桶。

    返回 ``(buckets, have_minutes)``。仅保留**完整的**桶（桶内每分钟都有行）。
    价格用 ``scanner_core.bars.build_day_bars`` 的差分 VWAP，不用分钟末价。
    """
    if window <= 0 or TOTAL_MINUTES % window != 0:
        raise ValueError(f"window 必须整除 {TOTAL_MINUTES}")
    need = [{"symbol_key": "_", "time": r.get("t", r.get("time")),
             "price": _f(r.get("price")), "vol": _f(r.get("vol")),
             "avg": _f(r.get("avg"))} for r in rows]
    bars = build_day_bars(need)
    have: set[int] = set()
    for r in need:
        try:
            i = minute_index(r["time"])
        except (ValueError, KeyError):
            continue
        if math.isfinite(r["price"]):
            have.add(i)
    if bars.n == 0:
        return [], []
    px = bars.filled[0] if getattr(bars, "filled", None) is not None else bars.vwap[0]
    vol = bars.vol[0]
    nb = TOTAL_MINUTES // window
    out: list[dict] = []
    prev_close: float | None = None
    for b in range(nb):
        lo, hi = b * window, (b + 1) * window
        if not all(i in have for i in range(lo, hi)):
            continue
        p = px[lo:hi]
        if not np.isfinite(p).any():
            continue
        first = float(p[np.isfinite(p)][0])
        last = float(p[np.isfinite(p)][-1])
        ret = None if prev_close is None or prev_close <= 0 else (last / prev_close - 1.0) * 100.0
        # 先按输出精度取整再判方向：浮点误差不应把 0.000% 变成「上涨/下跌」。
        ret = _num(ret, 4)
        if ret is None:
            d = "flat"
        elif ret > 0:
            d = "up"
        elif ret < 0:
            d = "down"
        else:
            d = "flat"
        out.append({
            "i": b,
            "t": index_to_label(lo),
            "o": _num(first, 4),
            "h": _num(np.max(p[np.isfinite(p)]), 4),
            "l": _num(np.min(p[np.isfinite(p)]), 4),
            "c": _num(last, 4),
            "ret_pct": ret,
            "dir": d,
            "vol": float(np.nansum(vol[lo:hi])),
            "prev_close": _num(prev_close, 4),
        })
        prev_close = last
    return out, sorted(have)


# ───────────────────────── 同时点基线 ─────────────────────────

def _baseline_bucket_stats(vals: np.ndarray) -> dict:
    a = np.asarray(vals, dtype=np.float64)
    a = a[np.isfinite(a) & (a > 0)]
    n = a.size
    if n < MIN_VALID_DAYS:
        return {"mu": None, "sigma": None, "n_valid": n, "usable": False}
    mu = float(a.mean())
    sd = float(a.std(ddof=1)) if n >= 2 else 0.0
    usable = bool(math.isfinite(sd) and sd > 0 and mu > 0)
    return {"mu": mu if usable else None, "sigma": sd if usable else None,
            "n_valid": n, "usable": usable}


def _baseline_from_mats(mats: list[np.ndarray], dates: list[str],
                        lookback: int, window: int) -> dict:
    """纯函数：由按日桶量矩阵建同时点基线。"""
    nb = TOTAL_MINUTES // window
    if not mats:
        return {"available": False, "lookback_days": lookback, "min_valid": MIN_VALID_DAYS,
                "n_days": 0, "dates": [], "buckets": []}
    stack = np.vstack(mats)[-lookback:]
    dd = dates[-len(stack):]
    buckets = []
    for b in range(nb):
        buckets.append(_baseline_bucket_stats(stack[:, b]))
    return {
        "available": any(b["usable"] for b in buckets),
        "lookback_days": lookback,
        "min_valid": MIN_VALID_DAYS,
        "n_days": len(stack),
        "dates": list(dd),
        "buckets": buckets,
    }


@lru_cache(maxsize=64)
def _load_same_time_baseline_cached(code: str, day: str, window: int,
                                    lookback: int, root_key: str) -> dict:
    nb = TOTAL_MINUTES // window
    mats: list[np.ndarray] = []
    dates: list[str] = []
    if root_key == "tdxview":
        # 2026-12-24：生产默认逐只从 canonical md.intraday_minute 取（按日、按票）。
        from kagent.data import intraday_store

        for stem in intraday_store.available_days(before=day)[-lookback:]:
            try:
                df = intraday_store.load_symbol_day_frame(
                    code, stem, columns=["symbol_key", "time", "vol"])
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record("silent.live.volume_structure.baseline", exc, kind="degraded")
                continue
            if df is None or df.empty:
                continue
            arr = np.zeros(TOTAL_MINUTES, dtype=np.float64)
            for t, v in zip(df["time"].tolist(), df["vol"].tolist()):
                try:
                    i = minute_index(t)
                except (ValueError, TypeError, KeyError):
                    continue
                x = _f(v)
                if math.isfinite(x) and x > 0:
                    arr[i] = x
            if arr.sum() <= 0:
                continue
            mats.append(arr.reshape(nb, window).sum(axis=1))
            dates.append(stem)
        return _baseline_from_mats(mats, dates, lookback, window)

    root = Path(root_key)
    if not root.exists():
        return _baseline_from_mats([], [], lookback, window)

    import pyarrow.parquet as pq

    from kagent.ivchannel.datasource import _warehouse_key

    key = _warehouse_key(code)
    files = sorted(p for p in root.glob("*.parquet") if p.stem < day)[-lookback:]
    for p in files:
        try:
            tbl = pq.read_table(
                str(p), columns=["symbol_key", "time", "vol"],
                filters=[("symbol_key", "=", key)],
            ).to_pandas()
        except Exception as exc:  # noqa: BLE001 - 某一天坏了不影响其余基线
            from kagent.runtime import faults as _faults
            _faults.record("silent.live.volume_structure.baseline", exc, kind="degraded")
            continue
        if tbl.empty:
            continue
        arr = np.zeros(TOTAL_MINUTES, dtype=np.float64)
        for t, v in zip(tbl["time"].tolist(), tbl["vol"].tolist()):
            try:
                i = minute_index(t)
            except (ValueError, TypeError, KeyError):
                continue
            x = _f(v)
            if math.isfinite(x) and x > 0:
                arr[i] = x
        if arr.sum() <= 0:
            continue
        mats.append(arr.reshape(nb, window).sum(axis=1))
        dates.append(p.stem)
    return _baseline_from_mats(mats, dates, lookback, window)


def load_same_time_baseline(code: str, day: str, *, 
                            window: int = WINDOW_MINUTES,
                            lookback: int = LOOKBACK_DAYS) -> dict:
    """读本地分钟线，建该股分析日之前的「同时点」量能基线。

    只读 ``day`` 之前的交易日（字符串严格小于 day），不碰当天/之后的文件。
    """
    import os

    from kagent import paths

    root_key = str(paths.intraday_dir()) if os.environ.get("IV_INTRADAY_DIR") else "tdxview"

    return _load_same_time_baseline_cached(
        str(code), str(day), int(window), int(lookback),
        root_key,
    )


def clear_cache() -> None:
    """清掉进程内基线 / 位置缓存（回补数据后或测试用）。"""
    _load_same_time_baseline_cached.cache_clear()
    _daily_position_cached.cache_clear()


def _baseline_meta(baseline: dict | None) -> dict:
    b = baseline or {}
    ds = b.get("dates") or []
    return {
        "available": bool(b.get("available")),
        "lookback_days": int(b.get("lookback_days") or LOOKBACK_DAYS),
        "min_valid": int(b.get("min_valid") or MIN_VALID_DAYS),
        "n_days": int(b.get("n_days") or 0),
        "from": ds[0] if ds else None,
        "to": ds[-1] if ds else None,
        "source": "local_intraday_prev_days",
    }


def _bucket_z(v: float, baseline: dict | None, b: int) -> tuple[float | None, float | None]:
    if not baseline:
        return None, None
    bks = baseline.get("buckets") or []
    if b >= len(bks):
        return None, None
    s = bks[b]
    if not s or not s.get("usable"):
        return None, None
    mu, sd = s.get("mu"), s.get("sigma")
    if mu is None or sd is None or sd <= 0 or mu <= 0:
        return None, None
    return (v - mu) / sd, v / mu


def _combined_z(vals: list[float], indices: list[int],
                baseline: dict | None) -> tuple[float | None, float | None]:
    """一组桶的合计 z：sigma 用方差合成（与 DEC-16 同口径）。"""
    if not baseline or not indices:
        return None, None
    bks = baseline.get("buckets") or []
    mus = 0.0
    var = 0.0
    for i in indices:
        if i < 0 or i >= len(bks) or not bks[i].get("usable"):
            return None, None
        mus += float(bks[i]["mu"])
        var += float(bks[i]["sigma"]) ** 2
    if mus <= 0 or var <= 0:
        return None, None
    actual = float(sum(vals))
    return (actual - mus) / math.sqrt(var), actual / mus


# ───────────────────────── 位置（盘前语境） ─────────────────────────

def _jsonl_daily(code: str) -> list[dict]:
    """离线兜底：``data/history/kline/<code>.jsonl``（可能比实时慢一天）。"""
    try:
        from kagent import paths
        digits = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
        p = paths.data_root() / "history" / "kline" / f"{digits}.jsonl"
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                if _f(r.get("h")) > 0 and _f(r.get("l")) > 0 and _f(r.get("c")) > 0:
                    out.append({"d": str(r.get("d"))[:10], "o": _f(r.get("o")),
                                "h": _f(r.get("h")), "l": _f(r.get("l")),
                                "c": _f(r.get("c")), "v": _f(r.get("v"))})
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
        out.sort(key=lambda x: x["d"])
        return out
    except Exception:  # noqa: BLE001
        return []


@lru_cache(maxsize=64)
def _daily_position_cached(code: str, day: str) -> dict:
    """截至分析日前一交易日的 pos120 / pos250（盘前已知，无未来函数）。"""
    from kagent.scanner_core.features import compute_context

    kline: list[dict] = []
    try:
        from kagent.live.api_iv import _load_kline_ctx

        kline, _ctx = _load_kline_ctx(code)
    except Exception:  # noqa: BLE001 - 取不到日线就退到离线 JSONL
        kline = []
    if not kline:
        kline = _jsonl_daily(code)
    past = [k for k in sorted(kline, key=lambda x: str(x.get("d")))
            if str(k.get("d"))[:10] < day and _f(k.get("h")) > 0 and _f(k.get("c")) > 0]
    if len(past) < 20:
        return {"available": False, "label": "unknown", "pos120": None, "pos250": None,
                "trend": None, "phase": None, "as_of": None, "n_days": len(past),
                "prev_close": past[-1]["c"] if past else None}
    c = compute_context(
        np.array([k["h"] for k in past], dtype=float),
        np.array([k["l"] for k in past], dtype=float),
        np.array([k["c"] for k in past], dtype=float),
    )
    return {
        "available": True,
        "label": getattr(c, "position", "unknown") or "unknown",
        "pos120": _num(getattr(c, "pos120", None), 4),
        "pos250": _num(getattr(c, "pos250", None), 4),
        "trend": getattr(c, "trend", None),
        "phase": getattr(c, "phase", None),
        "as_of": str(past[-1].get("d"))[:10],
        "n_days": len(past),
        "prev_close": _num(past[-1].get("c"), 4),
    }


def daily_position(code: str, day: str) -> dict:
    """公开入口：盘前位置上下文（带缓存，失败返回 unknown）。"""
    try:
        return _daily_position_cached(str(code), str(day))
    except Exception:  # noqa: BLE001
        return {"available": False, "label": "unknown", "pos120": None, "pos250": None,
                "trend": None, "phase": None, "as_of": None, "n_days": 0,
                "prev_close": None}


# ───────────────────────── 假设规则（v0） ─────────────────────────

_POS_LABEL = {"low": "低位", "mid": "中位", "high": "高位", "unknown": "位置未知"}
_TONE = {"positive": "positive", "negative": "negative", "neutral": "neutral",
         "unknown": "unknown"}
_REGIME_LABEL = {
    "absolute_expansion": "绝对放量（up_z≥0.5 或 up.rel≥1.0）",
    "relative_only": "仅相对占优（上涨/下跌 z 均<0，整体缩量）",
    "mixed": "量能混合",
}
_TREND_LABEL = {
    "low_downtrend_late": "低位 + 下跌趋势中段/末段",
    "low_downtrend": "低位 + 下跌趋势初段",
    "low_uptrend": "低位 + 上升趋势",
    "high_uptrend": "高位 + 上升趋势",
    "range": "区间震荡",
    "other": "其他",
}


def _hypothesis(summary: dict, position: dict) -> dict:
    """把量价材料归到一条**待验证**的行为假设。v1 pilot 阈值未校准。"""
    position = position or {}
    pos = str(position.get("label") or "unknown")
    ratio = summary.get("up_down_volume_ratio")
    close_pos = summary.get("close_pos")
    vs_vwap = summary.get("close_vs_vwap_pct")
    above = vs_vwap is not None and vs_vwap >= 0
    cp = close_pos if close_pos is not None else 0.5
    up = summary.get("up") or {}
    down = summary.get("down") or {}
    regime = summary.get("volume_regime") or _volume_regime(up, down)
    trend_ctx = summary.get("trend_context") or _trend_context(position)
    up_eff = summary.get("up_efficiency")
    down_eff = summary.get("down_efficiency")
    if up_eff is None:
        up_eff = up.get("efficiency")
    if down_eff is None:
        down_eff = down.get("efficiency")

    ev: list[str] = []
    if position.get("available") and pos != "unknown":
        ev.append(
            f"位置：{_POS_LABEL.get(pos, pos)}（盘前 pos120 "
            f"{position.get('pos120')} / pos250 {position.get('pos250')}，"
            f"截至 {position.get('as_of')}）"
        )
    else:
        ev.append("位置：盘前日线语境缺失")

    if ratio is not None:
        share = summary.get("up_volume_share")
        share_txt = f"，上行量占比 {share * 100:.0f}%" if share is not None else ""
        ev.append(f"量速：上涨 5 分钟 bar 量/分钟是下跌 bar 的 {ratio:.2f} 倍{share_txt}")
    else:
        ev.append("量速：上涨或下跌一侧成交量为 0，量速比无法计算")

    if close_pos is not None and vs_vwap is not None:
        ev.append(f"日内：收盘处区间 {close_pos * 100:.0f}%，相对 VWAP {vs_vwap:+.2f}%")
    else:
        ev.append("日内：收盘位置 / VWAP 数据缺失")

    up_z, dn_z = up.get("z"), down.get("z")
    if up_z is not None or dn_z is not None:
        ev.append(
            f"同时点量能 z：上涨 bar {('—' if up_z is None else f'{up_z:+.2f}')} / "
            f"下跌 bar {('—' if dn_z is None else f'{dn_z:+.2f}')}"
        )

    if regime != "unknown":
        ev.append(f"量能形态：{_REGIME_LABEL.get(regime, regime)}")
    else:
        ev.append("量能形态：同时点基线不足，无法区分绝对/相对放量")
    if trend_ctx != "unknown":
        ev.append(f"趋势语境：{_TREND_LABEL.get(trend_ctx, trend_ctx)}")
    if up_eff is not None or down_eff is not None:
        ev.append(
            f"推进效率：上涨 {('—' if up_eff is None else f'{up_eff:.1f}')} / "
            f"下跌 {('—' if down_eff is None else f'{down_eff:.1f}')}"
            "（越高=单位量能推动价格越多）"
        )

    def out(key: str, label: str, tone: str, falsify: list[str], note: str = "") -> dict:
        return {
            "key": key, "label": label, "tone": _TONE.get(tone, "unknown"),
            "evidence": ev, "falsify": falsify,
            "note": note or "v1 pilot 启发式，未校准；只作行为假设参考，不是资金意图定论。",
        }

    # 位置未知 / 量速比不可算：不硬给方向假设。
    if pos == "unknown":
        return out("undetermined", "位置缺失 · 待定", "unknown", [])
    if ratio is None:
        return out("undetermined", "量速比不可算 · 待定", "unknown", [])
    if close_pos is None:
        return out("undetermined", "日内位置缺失 · 待定", "unknown", [])

    strong = cp >= CLOSE_POS_MID and above

    if pos == "low":
        # v1：下跌趋势中的低位，先看止跌；不能叫「承接」。
        if trend_ctx.startswith("low_downtrend"):
            return out(
                "low_downtrend_rebound",
                "低位下跌趋势中 · 先看止跌，不叫承接",
                "neutral" if strong else "negative",
                ["缩量止跌、收回 VWAP 且不再创新低（转强）", "继续放量创新低（转弱）"],
            )
        if ratio >= ASYMMETRY_UP and strong:
            if regime == "relative_only":
                return out(
                    "low_relative_only", "低位缩量相对占优 · 抛压衰竭待确认", "neutral",
                    ["缩量止跌后放量收回 VWAP", "再放量创新低"],
                )
            if regime == "absolute_expansion":
                if up_eff is not None and down_eff is not None and up_eff < down_eff:
                    return out(
                        "low_eff_weak", "低位量速占优但推进效率偏弱 · 承接待确认", "neutral",
                        ["放量突破 VWAP 且上攻效率改善", "放量跌破上涨段起点"],
                    )
                return out(
                    "low_absorb_candidate", "低位放量承接候选 · 待验证", "positive",
                    ["放量跌破本段上涨的起点", "回踩跌破 VWAP 且下跌段量能放大"],
                )
            return out(
                "undetermined", "低位量速占优 · 量能形态混合，待定", "unknown",
                ["等同时点基线确认绝对/相对量能"],
            )
        if ratio >= ASYMMETRY_UP and not strong:
            return out(
                "low_weak", "低位量速占优但收弱 · 承接未确认", "negative",
                ["缩量不再创新低并放量收回 VWAP"],
            )
        if ratio <= ASYMMETRY_DOWN and strong:
            return out(
                "low_shrink", "低位量速偏弱 · 抛压衰竭候选（也需防买盘缺失）", "neutral",
                ["再缩量止跌后放量收回 VWAP（转强）", "放量创新低（转弱）"],
            )
        if ratio <= ASYMMETRY_DOWN and not strong:
            return out(
                "low_shrink_weak", "低位量速偏弱 · 抛压未止", "neutral",
                ["缩量止跌并放量收回 VWAP"],
            )
        if strong:
            return out("undetermined", "低位量能均衡 · 承接待确认", "neutral", [])
        return out("undetermined", "低位量能均衡 · 待定", "unknown", [])

    if pos == "high":
        if ratio >= ASYMMETRY_UP:
            if strong:
                return out(
                    "high_push", "高位量速占优 · 加速段（风险与收益并存）", "neutral",
                    ["放量后跌破 VWAP 且回落段放量"],
                )
            down_abs = ((down.get("z") is not None and down.get("z") >= ABS_UP_Z)
                        or (down.get("rel") is not None and down.get("rel") >= ABS_UP_REL))
            eff_weak = (up_eff is not None and down_eff is not None and up_eff < down_eff)
            if down_abs or eff_weak:
                return out(
                    "high_distribution", "高位放量滞涨 · 派发嫌疑", "negative",
                    ["缩量回踩不破 VWAP 后放量再上", "收盘重新站回 VWAP 上方并保持"],
                )
            return out(
                "high_weak_balanced", "高位走弱 · 未见放量下跌确认，待定", "neutral",
                ["放量跌破 VWAP 且下跌段量能放大", "缩量回踩不破 VWAP 后放量再上"],
            )
        if ratio <= ASYMMETRY_DOWN and strong:
            return out(
                "high_shrink_up", "高位量速偏弱仍收高 · 接力不足", "negative",
                ["缩量回踩不破前低后放量突破", "放量站上新高并站稳"],
            )
        if ratio <= ASYMMETRY_DOWN and not strong:
            return out(
                "high_shrink_weak", "高位量速偏弱走弱 · 承接不足", "negative",
                ["缩量止跌后放量收回 VWAP"],
            )
        if not strong:
            return out(
                "high_weak_balanced", "高位走弱 · 量能均衡，承接不足", "negative",
                ["缩量止跌后放量收回 VWAP"],
            )
        return out("undetermined", "高位量能均衡 · 待定", "unknown", [])

    # pos == mid
    if ratio >= ASYMMETRY_UP and strong:
        return out(
            "mid_push", "中位量速占优 · 需回踩确认", "positive",
            ["回踩跌破 VWAP", "跌回本段上涨的起点"],
        )
    if ratio >= ASYMMETRY_UP and not strong:
        return out(
            "mid_fade", "中位量速占优但冲高回落 · 待确认", "neutral",
            ["缩量回踩不破 VWAP 后放量再上"],
        )
    if ratio <= ASYMMETRY_DOWN and strong:
        return out(
            "mid_shrink_up", "中位量速偏弱仍收高 · 待确认", "neutral",
            ["放量站上关键位并站稳", "缩量回踩跌破 VWAP"],
        )
    if ratio <= ASYMMETRY_DOWN and not strong:
        return out(
            "mid_shrink_down", "中位量速偏弱回落 · 观望", "neutral",
            ["缩量止跌后放量收回 VWAP"],
        )
    if strong:
        return out("undetermined", "中位量能均衡 · 待定", "unknown", [])
    return out("undetermined", "中位偏弱 · 量能均衡，待定", "unknown", [])


# ───────────────────────── 主计算 ─────────────────────────

def build_volume_structure(code: str, day: str, rows: list[dict], *,
                           baseline: dict | None = None,
                           position: dict | None = None,
                           window: int = WINDOW_MINUTES) -> dict:
    """纯计算：输入当天 1 分钟行 + 同时点基线 + 盘前位置 → 响应 dict。"""
    position = position or {"available": False, "label": "unknown"}
    baseline = baseline or {}
    base_meta = _baseline_meta(baseline)
    excluded = _excluded_meta()

    if not rows:
        return {
            "code": code, "day": day, "window": window, "available": False,
            "quality": "missing", "reason": "该日没有本地 1 分钟数据（可能停牌或尚未回补）",
            "bars_used": 0, "excluded": excluded, "baseline": base_meta,
            "position": position, "summary": None, "legs": [], "bars": [],
            "hypothesis": {"key": "undetermined", "label": "无数据 · 待定",
                           "tone": "unknown", "evidence": [], "falsify": [],
                           "note": ""},
            "caveats": [], "disclaimer": DISCLAIMER, "rule_version": RULE_VERSION,
        }

    buckets_all, _have_minutes = _bucket_series(rows, window)
    if not buckets_all:
        return {
            "code": code, "day": day, "window": window, "available": False,
            "quality": "missing", "reason": "分钟线不足，无法对齐出完整的 5 分钟桶",
            "bars_used": 0, "excluded": excluded, "baseline": base_meta,
            "position": position, "summary": None, "legs": [], "bars": [],
            "hypothesis": {"key": "undetermined", "label": "数据不足 · 待定",
                           "tone": "unknown", "evidence": [], "falsify": [],
                           "note": ""},
            "caveats": [], "disclaimer": DISCLAIMER, "rule_version": RULE_VERSION,
        }

    # 排除首尾两个竞价桶的**成交量**；价格数据仍可用于下一桶的方向参考。
    analyzed = [b for b in buckets_all if b["i"] not in EXCLUDED_BUCKETS]
    if not analyzed:
        return {
            "code": code, "day": day, "window": window, "available": False,
            "quality": "missing", "reason": "剔除竞价桶后没有可用的 5 分钟桶",
            "bars_used": 0, "excluded": excluded, "baseline": base_meta,
            "position": position, "summary": None, "legs": [], "bars": [],
            "hypothesis": {"key": "undetermined", "label": "数据不足 · 待定",
                           "tone": "unknown", "evidence": [], "falsify": [],
                           "note": ""},
            "caveats": [], "disclaimer": DISCLAIMER, "rule_version": RULE_VERSION,
        }

    # 给每个桶补同时点 z / 量能倍数
    for b in analyzed:
        z, rel = _bucket_z(b["vol"], baseline, b["i"])
        b["z"] = _num(z, 2)
        b["rel"] = _num(rel, 2)

    # 连续同向桶 → leg
    legs_raw: list[list[dict]] = []
    cur: list[dict] = []
    for b in analyzed:
        if cur and b["dir"] != cur[-1]["dir"]:
            legs_raw.append(cur)
            cur = []
        cur.append(b)
    if cur:
        legs_raw.append(cur)

    legs: list[dict] = []
    for seq, group in enumerate(legs_raw, 1):
        idxs = [g["i"] for g in group]
        vals = [g["vol"] for g in group]
        # 复合收益：把同一 leg 内各桶的环比连乘（首桶的 ret 相对上一桶）。
        comp = 1.0
        for g in group:
            r = g.get("ret_pct")
            if r is not None:
                comp *= (1.0 + r / 100.0)
        ret_pct = (comp - 1.0) * 100.0
        minutes = len(group) * window
        vol = float(sum(vals))
        vpm = vol / minutes if minutes else None
        z, rel = _combined_z(vals, idxs, baseline)
        eff = (abs(ret_pct) * 100.0 / rel) if rel and rel > 0 else None
        start_i = group[0]["i"] * window
        end_excl = (group[-1]["i"] + 1) * window
        legs.append({
            "seq": seq,
            "dir": group[0]["dir"],
            "start": index_to_label(start_i),
            "end": index_to_label(end_excl) if end_excl < TOTAL_MINUTES else "15:00",
            "bars": len(group), "minutes": minutes,
            "ret_pct": _num(ret_pct, 3),
            "vol": _num(vol, 2),
            "vol_per_min": _num(vpm, 2),
            "z": _num(z, 2), "rel": _num(rel, 2),
            "efficiency": _num(eff, 3),
        })

    # 汇总：上涨 / 下跌 / 平盘三组
    def side_stats(d: str) -> dict:
        gs = [b for b in analyzed if b["dir"] == d]
        vals = [g["vol"] for g in gs]
        idxs = [g["i"] for g in gs]
        minutes = len(gs) * window
        vol = float(sum(vals))
        z, rel = _combined_z(vals, idxs, baseline) if gs else (None, None)
        avgr = ([b["ret_pct"] for b in gs if b.get("ret_pct") is not None]
                if gs else [])
        return {
            "bars": len(gs), "minutes": minutes, "vol": _num(vol, 2),
            "vol_per_min": _num(vol / minutes, 2) if minutes else None,
            "z": _num(z, 2), "rel": _num(rel, 2),
            "avg_ret_pct": _num(sum(avgr) / len(avgr), 3) if avgr else None,
        }

    up, down, flat = side_stats("up"), side_stats("down"), side_stats("flat")
    up_eff = _side_efficiency(legs, "up", up.get("rel"))
    down_eff = _side_efficiency(legs, "down", down.get("rel"))
    up["efficiency"] = up_eff
    down["efficiency"] = down_eff
    up_vpm, dn_vpm = up.get("vol_per_min"), down.get("vol_per_min")
    ratio = (up_vpm / dn_vpm) if up_vpm is not None and dn_vpm and dn_vpm > 0 else None
    both = (up.get("vol") or 0.0) + (down.get("vol") or 0.0)
    share = (up["vol"] / both) if both > 0 and up.get("vol") is not None else None

    # 日内位置：用原始分钟 price 的高/低/收，避免把插值价当成真实极值
    prices = [ _f(r.get("price")) for r in rows ]
    prices = [p for p in prices if math.isfinite(p) and p > 0]
    if prices:
        hi, lo, close = max(prices), min(prices), prices[-1]
    else:
        hi = lo = close = None
    close_pos = ((close - lo) / (hi - lo)) if (close is not None and hi > lo) else None
    avg_raw = [ _f(r.get("avg")) for r in rows if r.get("avg") is not None ]
    vwap = next((x for x in reversed(avg_raw) if math.isfinite(x) and x > 0), None)
    vs_vwap = (close / vwap - 1.0) * 100.0 if close and vwap else None
    # 使用整段 analyzed 的复合收益作为窗口内涨跌（非官方涨跌幅）
    comp = 1.0
    for g in analyzed:
        r = g.get("ret_pct")
        if r is not None:
            comp *= (1.0 + r / 100.0)
    window_ret = (comp - 1.0) * 100.0
    prev_close = position.get("prev_close")
    chg = ((close / float(prev_close) - 1.0) * 100.0
           if close and prev_close else None)

    summary = {
        "up": up, "down": down, "flat": flat,
        "up_efficiency": up_eff, "down_efficiency": down_eff,
        "volume_regime": _volume_regime(up, down),
        "trend_context": _trend_context(position),
        "up_down_volume_ratio": _num(ratio, 3),
        "up_volume_share": _num(share, 4),
        "close": _num(close, 4), "high": _num(hi, 4), "low": _num(lo, 4),
        "vwap": _num(vwap, 4),
        "close_pos": _num(close_pos, 4),
        "close_vs_vwap_pct": _num(vs_vwap, 3),
        "drawdown_from_high_pct": (_num((close / hi - 1.0) * 100.0, 3)
                                    if close and hi else None),
        "window_ret_pct": _num(window_ret, 3),
        "chg_pct": _num(chg, 3),
        "bars": len(analyzed), "minutes": len(analyzed) * window,
    }

    hyp = _hypothesis(summary, position)
    quality = "ok"
    quality_notes: list[str] = []
    if len(analyzed) < 40:
        quality = "degraded"
        quality_notes.append(f"有效 5 分钟桶只有 {len(analyzed)} 根（完整日应为 {N_BUCKETS - 2}）")
    if not base_meta["available"]:
        quality = "degraded"
        quality_notes.append("同时点基线不可用：z / 量能倍数为空")
    if not position.get("available"):
        quality = "degraded"
        quality_notes.append("盘前位置上下文不可用")
    # 连续 ≥5 分钟零成交：直接看 240 分钟里最长零量 run（不引入 bars.illiquid 的内部细节）
    vol_arr = [ _f(r.get("vol")) for r in rows ]
    longest = run = 0
    for v in vol_arr:
        if not math.isfinite(v) or v <= 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    illiquid = longest >= 5
    if illiquid:
        quality = "degraded"
        quality_notes.append("存在连续 ≥5 分钟零成交（不流动），量能判断降级")

    bars_out = [
        {"t": b["t"], "c": b["c"], "ret_pct": b["ret_pct"], "dir": b["dir"],
         "vol": _num(b["vol"], 2), "z": b.get("z"), "rel": b.get("rel")}
        for b in analyzed
    ]

    caveats = [
        ("阶段 = 连续同向的 5 分钟桶（以差分 VWAP 的收盘变化判方向），中性桶单独成段；"
         "不是事后拟合的拐点。"),
        "已剔除 09:30（含集合竞价撮合量）与 14:55（含收盘集合竞价）两个桶的成交量。",
        ("量速比 = 上涨桶量/分钟 ÷ 下跌桶量/分钟；它衡量的是『成交活跃度』，"
         "不是主动买量/主动卖量。"),
        ("同时点 z / 量能倍数来自此前 20 个交易日同一 5 分钟桶的均值 / 标准差；"
         "n_valid < 5 时留空。"),
        "位置是截至分析日前一交易日的 pos120/pos250（盘前已知），不是盘后偷看。",
        ("v1 pilot 的 1.25 / 0.80 / 0.50 / z≥0.5 / rel≥1.0 阈值均未校准；"
         "结论只作『行为假设』，必须按证伪条件观察。"),
        ("量能形态区分『绝对放量』与『仅相对占优（两边 z 均<0，整体缩量）』；"
         "低位下跌趋势中的票只标『先看止跌』，不叫承接候选。"),
    ]

    return {
        "code": code, "day": day, "window": window, "available": True,
        "quality": quality, "quality_notes": quality_notes, "reason": None,
        "bars_used": len(analyzed), "excluded": excluded,
        "baseline": base_meta, "position": position,
        "summary": summary, "legs": legs, "bars": bars_out,
        "hypothesis": hyp, "caveats": caveats, "disclaimer": DISCLAIMER,
        "rule_version": RULE_VERSION,
    }

__all__ = [
    "DISCLAIMER", "EXCLUDED_BUCKETS", "LOOKBACK_DAYS", "MIN_VALID_DAYS",
    "N_BUCKETS", "RULE_VERSION", "WINDOW_MINUTES", "build_volume_structure",
    "clear_cache", "daily_position", "load_same_time_baseline",
]
