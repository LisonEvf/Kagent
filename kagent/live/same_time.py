"""同时点量能比（盘中成交额的真正同口径比较）。

旧实现用「今日累计成交 / 前 5 日全天均额」算 ``liquidity.ratio``：09:44 永远
只有 0.1~0.2x，把算术必然当成“缩量”；0.85 阈值要到 14:20 后才可能达到。

这里利用 ``data/intraday`` 的分钟成交（price×vol×100，全 A 汇总）重建前 N 日
**同一时刻**的累计成交额曲线，再与今日当前累计成交额相比：

    ratio_same_time = 今日累计成交额 / mean(前5日同一 HH:MM 的累计成交额)

输入:
- ``data/intraday/YYYY-MM-DD.parquet``（历史日终文件，非今日文件）；
- 今日快照的 ``liquidity.amount_yi``；
- 当前时钟 HH:MM。

边界:
- 前 5 日文件不足 3 个 → 不可用（返回 available=False，不猜）；
- 今日 09:30 前/未开盘 → 不可用；
- 只读历史 parquet，不写任何文件；失败绝不影响快照。
"""

from __future__ import annotations

import bisect
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from kagent.paths import data_root

INTRADAY_DIR = data_root() / "intraday"
PRIOR_DAYS = 5
MIN_PRIOR_DAYS = 3
EARLIEST_MINUTE = "09:30"
LATEST_MINUTE = "15:00"


def _minute_of(t) -> str:
    return t.strftime("%H:%M") if hasattr(t, "strftime") else str(t)[:5]


@lru_cache(maxsize=12)
def _curve_cached(path_str: str, mtime_ns: int, size: int):
    """返回 (分钟字符串 tuple, 累计成交额亿 tuple)；按文件 mtime/size 缓存。"""
    import pandas as pd

    df = pd.read_parquet(path_str, columns=["time", "price", "vol"])
    if df.empty:
        return (), ()
    mins = df["time"].map(_minute_of)
    amt = (df["price"].astype(float) * df["vol"].astype(float) * 100.0)
    g = amt.groupby(mins, sort=True).sum()
    cum = (g.cumsum() / 1e8)
    return tuple(cum.index.tolist()), tuple(float(x) for x in cum.values)


def _curve(path: Path):
    st = path.stat()
    return _curve_cached(str(path), st.st_mtime_ns, st.st_size)


def _cum_at(curve, minute: str) -> float:
    mins, vals = curve
    if not mins:
        return 0.0
    i = bisect.bisect_right(mins, minute) - 1
    return vals[i] if i >= 0 else 0.0


def compute(as_of: str, current_amount_yi: float | None,
            *, now: datetime | None = None, prior_days: int = PRIOR_DAYS,
            intraday_dir: Path | None = None) -> dict:
    """计算同时点量能比；不可用时 available=False 并给 reason（不编造）。"""
    now = now or datetime.now()
    minute = now.strftime("%H:%M")
    out = {
        "available": False,
        "ratio": None,
        "state": "UNKNOWN",
        "minute": minute,
        "as_of": str(as_of or ""),
        "prior_days": 0,
        "days": [],
        "avg_same_time_yi": None,
        "current_amount_yi": current_amount_yi,
        "method": "current_cum_amount / mean(prior same-clock cum_amount from intraday parquet)",
    }
    try:
        current = float(current_amount_yi) if current_amount_yi is not None else 0.0
    except (TypeError, ValueError):
        current = 0.0
    if current <= 0:
        out["reason"] = "今日累计成交额缺失/为 0"
        return out
    if str(now.date().isoformat()) != str(as_of or "")[:10]:
        out["reason"] = "当前时钟与快照交易日不一致，无法做同时点归一"
        return out
    if minute < EARLIEST_MINUTE:
        out["reason"] = "尚未开盘（09:30 前没有同时点累计成交）"
        return out
    if minute > LATEST_MINUTE:
        minute = LATEST_MINUTE
        out["minute"] = minute
    vals: list[float] = []
    days: list[str] = []
    from kagent.data import intraday_store

    if intraday_dir is None and not intraday_store.legacy_mode():
        # 2026-12-24：生产默认从 canonical md.intraday_minute 聚合每日分钟成交额。
        prior = intraday_store.available_days(before=str(as_of)[:10])[-max(1, int(prior_days)):]
        if len(prior) < MIN_PRIOR_DAYS:
            out["reason"] = f"历史分钟文件不足（需≥{MIN_PRIOR_DAYS}，实际 {len(prior)}）"
            return out
        for stem in prior:
            try:
                v = _cum_at(intraday_store.day_amount_curve(stem), minute)
            except Exception as exc:  # noqa: BLE001 - 单日损坏不拖垮其余
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.same_time.canonical', exc, kind="degraded")
                continue
            if v > 0:
                vals.append(v)
                days.append(stem)
    else:
        d = Path(intraday_dir) if intraday_dir else INTRADAY_DIR
        if not d.exists():
            out["reason"] = f"无分钟成交目录：{d}"
            return out
        files: list[tuple[str, Path]] = []
        for p in d.glob("*.parquet"):
            stem = p.stem
            if len(stem) == 10 and stem < str(as_of)[:10]:
                files.append((stem, p))
        files.sort(reverse=True)
        files = files[:max(1, int(prior_days))]
        if len(files) < MIN_PRIOR_DAYS:
            out["reason"] = f"历史分钟文件不足（需≥{MIN_PRIOR_DAYS}，实际 {len(files)}）"
            return out
        for stem, p in files:
            try:
                v = _cum_at(_curve(p), minute)
            except Exception as exc:    # noqa: BLE001 - 单日损坏不拖垮其余
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.same_time:123', exc, kind="degraded")
                continue
            if v > 0:
                vals.append(v)
                days.append(stem)
    if len(vals) < MIN_PRIOR_DAYS:
        out["reason"] = f"可用的同时点历史值不足（需≥{MIN_PRIOR_DAYS}，实际 {len(vals)}）"
        out["days"] = days
        return out
    avg = sum(vals) / len(vals)
    ratio = round(current / avg, 4) if avg > 0 else None
    if ratio is None:
        out["reason"] = "历史同刻均值异常为 0"
        return out
    out.update({
        "available": True,
        "ratio": ratio,
        "state": ("EXPANDING" if ratio >= 1.15
                  else "CONTRACTING" if ratio <= 0.85 else "NEUTRAL"),
        "prior_days": len(vals),
        "days": sorted(days),
        "avg_same_time_yi": round(avg, 1),
        "current_amount_yi": round(current, 1),
        "reason": "ok",
    })
    return out


def reset_cache() -> None:
    """测试用：清掉 parquet 曲线缓存。"""
    _curve_cached.cache_clear()
