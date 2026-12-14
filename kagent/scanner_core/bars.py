"""分钟 Bar 化与价格序列重建（M1 / DEC-58 / DEC-59 / DEC-60）。

本模块只做**数据准备**，不做任何判断：

1. 把 ``(symbol, time, price, vol, avg)`` 长表转成 ``(N, 240)`` 矩阵；
2. 用**累计均价差分**还原每一分钟的真实成交均价（差分 VWAP）；
3. 零成交分钟显式处理（``flat`` / ``illiquid``），**禁止前值填充参与形态计算**；
4. 区间聚合，含**带量极值**（极值必须有量支撑，否则削平并标记）。

## 为什么不能用末笔价

分时接口的 ``price`` 是该分钟**最后一笔**成交价，``vol`` 是**全部**成交量。
实测末笔价把 5 分钟窗口收益的 std 放大 3.8×，且**越缩量越假**——
而「缩量上涨/缩量下跌」（规则 1/6/9/20）恰好落在价格最不可靠的地方。

## 差分 VWAP 公式

接口给的 ``avg`` 是**从开盘累计到该分钟**的 VWAP（已在 2026-10-19 实测验证
``cum_vol × avg`` 严格单调递增）。所以：:

    vwap_m = (avg_m·CumV_m − avg_{m−1}·CumV_{m−1}) / (CumV_m − CumV_{m−1})

其中 CumV 为**当日累计量**（不是单分钟量）。

## 时间轴约定

``09:30 → 0``，``11:29 → 119``，``13:00 → 120``，``14:59 → 239``。
午休不计时。区间表来自 ``config/scanner.yaml``，本模块**不硬编码任何时刻**。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time as _time

import numpy as np

from .config import (
    Interval,
    SubSegment,
    _load_yaml,
    load_sub_segments,
    SCANNER_YAML,
)

# 交易日程：09:30–11:30 + 13:00–15:00 = 240 分钟（与数仓 intraday 对齐）
MORNING = 120
AFTERNOON = 120
TOTAL_MINUTES = MORNING + AFTERNOON

# 标签形状小到可以内联；用 (N,) 的 int8 数组存
FLAT_NONE = 0
FLAT_ZERO_VOL = 1       # 该分钟零成交，价格沿用上一有效值
FLAT_ILLIQUID = 2       # 连续 >= 5 分钟零成交，整段标记


def minute_index(t: _time | str) -> int:
    """把时间（``datetime.time`` 或 ``HH:MM[:SS]``）映射到 0..239。

    午休（11:30–13:00）无效，抛 ValueError。11:30 本身不属于任何分钟 bar。
    """
    if isinstance(t, str):
        parts = t.split(":")
        h, m = int(parts[0]), int(parts[1])
    else:
        h, m = t.hour, t.minute
    minutes = h * 60 + m
    if 9 * 60 + 30 <= minutes < 11 * 60 + 30:
        return minutes - (9 * 60 + 30)
    if 13 * 60 <= minutes < 15 * 60:
        return MORNING + (minutes - 13 * 60)
    raise ValueError(f"{t} 不在交易时段内（09:30–11:29 / 13:00–14:59）")


def index_to_label(i: int) -> str:
    """0..239 → ``HH:MM``。"""
    if not 0 <= i < TOTAL_MINUTES:
        raise ValueError(f"分钟下标越界：{i}")
    base = 9 * 60 + 30 + i if i < MORNING else 13 * 60 + (i - MORNING)
    return f"{base // 60:02d}:{base % 60:02d}"


# ───────────────────────── 矩阵容器 ─────────────────────────
@dataclass
class DayBars:
    """一天的分钟矩阵。所有字段都是 ``(N, 240)`` 或 ``(N,)``。"""

    symbols: list[str]
    vol: np.ndarray            # (N, 240) float64，单位：手
    vwap: np.ndarray           # (N, 240) float64，差分 VWAP；零成交处为 NaN
    last_price: np.ndarray     # (N, 240) float64，末笔价（**只做交叉校验**）
    flat: np.ndarray           # (N, 240) int8，见 FLAT_*
    illiquid: np.ndarray       # (N,) bool，连续 >=5 分钟零成交
    unit_warn: np.ndarray = field(default=None)  # (N,) bool，均价×量×100 与成交额偏差 > 2%
    filled: np.ndarray = field(default=None)     # (N, 240) 插值后的价格矩阵（零成交分钟已补）

    @property
    def n(self) -> int:
        return len(self.symbols)


def _empty(n: int) -> DayBars:
    return DayBars(
        symbols=[],
        vol=np.zeros((n, TOTAL_MINUTES), dtype=np.float64),
        vwap=np.full((n, TOTAL_MINUTES), np.nan, dtype=np.float64),
        last_price=np.full((n, TOTAL_MINUTES), np.nan, dtype=np.float64),
        flat=np.zeros((n, TOTAL_MINUTES), dtype=np.int8),
        illiquid=np.zeros(n, dtype=bool),
        unit_warn=np.zeros(n, dtype=bool),
        filled=np.full((n, TOTAL_MINUTES), np.nan),
    )


# ───────────────────────── 从长表构建 ─────────────────────────
def build_day_bars(
    rows: list[dict],
    *,
    min_illiquid_run: int = 5,
) -> DayBars:
    """从分时长表构建 :class:`DayBars`。

    ``rows`` 每项需含 ``symbol_key / time / price / vol / avg``。
    单位约定：``vol`` 已经是**手**（与 scanner 全链路一致，DEC-19）。
    """
    # 1) 按标的聚合，同一标的同一分钟只保留最后一条（合并写入时可能有重复）
    by_sym: dict[str, dict[int, tuple[float, float, float]]] = {}
    for r in rows:
        sym = str(r.get("symbol_key") or r.get("sym") or "")
        if not sym:
            continue
        try:
            i = minute_index(r["time"])
        except (ValueError, KeyError):
            continue
        v = _f(r.get("vol"))
        p = _f(r.get("price"))
        a = _f(r.get("avg"))
        by_sym.setdefault(sym, {})[i] = (p, v, a)

    symbols = sorted(by_sym)
    n = len(symbols)
    bars = _empty(n)
    bars.symbols = symbols

    for si, sym in enumerate(symbols):
        m = by_sym[sym]
        idx = np.array(sorted(m), dtype=np.int64)
        p = np.array([m[i][0] for i in idx], dtype=np.float64)
        v = np.array([m[i][1] for i in idx], dtype=np.float64)
        a = np.array([m[i][2] for i in idx], dtype=np.float64)

        bars.vol[si, idx] = np.nan_to_num(v, nan=0.0)
        bars.last_price[si, idx] = p
        bars.vwap[si, idx] = _diff_vwap(v, a)
        _mark_flat(bars, si, idx, v, min_illiquid_run)

    # 预计算插值后的价格矩阵：每个边界都要用，逐标的现算等于重复 9 次
    bars.filled = np.full_like(bars.vwap, np.nan)
    for si in range(n):
        bars.filled[si] = _interp_series(bars.vwap[si])
    return bars


def _interp_series(row: np.ndarray, end: int = TOTAL_MINUTES) -> np.ndarray:
    """单行差分 VWAP 的零成交分钟线性插值（只看 [0, end)）。"""
    s = row[:end].copy()
    ok = np.isfinite(s)
    if not ok.any() or ok.all():
        return s
    pos = np.arange(len(s))
    s[~ok] = np.interp(pos[~ok], pos[ok], s[ok])
    return s


def _diff_vwap(vol: np.ndarray, avg: np.ndarray) -> np.ndarray:
    """用**累计均价**差分还原每分钟真实成交均价（DEC-58）。

    逐元素返回；零成交处与首分钟无前值时返回 NaN（由调用方后续插值）。
    """
    out = np.full(len(vol), np.nan, dtype=np.float64)
    if len(vol) == 0:
        return out
    v = np.nan_to_num(vol, nan=0.0)
    cum = np.cumsum(v)
    amt = cum * np.nan_to_num(avg, nan=0.0)     # 累计成交额
    prev_cum = np.concatenate(([0.0], cum[:-1]))
    prev_amt = np.concatenate(([0.0], amt[:-1]))
    dv = cum - prev_cum
    ok = dv > 0
    out[ok] = (amt[ok] - prev_amt[ok]) / dv[ok]
    # 首分钟：prev 全 0，直接就是 avg（若该分钟有量）
    return out


def _mark_flat(bars: DayBars, si: int, idx: np.ndarray, vol: np.ndarray, min_run: int) -> None:
    """零成交分钟标记 + 连续零成交判定（DEC-60）。"""
    zero_pos = idx[np.nan_to_num(vol, nan=0.0) <= 0]
    bars.flat[si, zero_pos] = FLAT_ZERO_VOL

    # 连续 >= min_run 分钟零成交 → illiquid
    if len(zero_pos) == 0:
        return
    run = 1
    longest = 1
    for a, b in zip(zero_pos, zero_pos[1:]):
        run = run + 1 if b == a + 1 else 1
        longest = max(longest, run)
    if longest >= min_run:
        bars.illiquid[si] = True
        bars.flat[si, zero_pos] = FLAT_ILLIQUID


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


# ───────────────────────── 价格序列（插值） ─────────────────────────
def filled_vwap(bars: DayBars, si: int, *, end: int = TOTAL_MINUTES) -> np.ndarray:
    """返回可用价格序列：差分 VWAP + 零成交分钟前后有效点线性插值。

    只在 ``[0, end)`` 范围内插值，**不越界看未来**（铁律 B2）。
    整段无有效价时返回全 NaN。
    """
    return _interp_series(bars.vwap[si], end)


# ───────────────────────── 区间聚合 ─────────────────────────
@dataclass
class IntervalAgg:
    """单个标的在一个评估区间上的聚合结果（价格层 + 量能层原始量）。"""

    code: str
    iv_code: str
    iv_idx: int
    volume: float                 # 区间累计量（手），**已剔除子段**
    open_: float = float("nan")
    high: float = float("nan")
    low: float = float("nan")
    close: float = float("nan")
    prev_close: float = float("nan")
    suppressed_extreme: bool = False
    illiquid: bool = False
    flat_minutes: int = 0
    n_valid_minutes: int = 0


def interval_slices(
    intervals: list[Interval],
    subs: list[SubSegment] | None = None,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """把每个区间映射成 ``(计入分钟下标, 子段分钟下标)``。

    返回 ``{code: (keep_idx, sub_idx)}``；只含行情段（跳过 PRE/POST）。
    """
    subs = subs if subs is not None else load_sub_segments()
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for iv in intervals:
        if iv.code in ("PRE", "POST"):
            continue
        keep, sub = [], []
        for i in range(TOTAL_MINUTES):
            label = index_to_label(i)
            hh, mm = label.split(":")
            tmin = int(hh) * 60 + int(mm)
            if not (_min_of(iv.start) <= tmin < _min_of(iv.end)):
                continue
            in_sub = any(
                s.interval == iv.code and _min_of(s.start) <= tmin < _min_of(s.end) for s in subs
            )
            (sub if in_sub else keep).append(i)
        out[iv.code] = (np.array(keep, dtype=np.int64), np.array(sub, dtype=np.int64))
    return out


def _min_of(t: _time) -> int:
    return t.hour * 60 + t.minute


def aggregate_interval(
    bars: DayBars,
    si: int,
    iv: Interval,
    keep_idx: np.ndarray,
    *,
    extreme_min_vol_multiple: float = 1.0,
) -> IntervalAgg:
    """聚合一个标的在一个区间的 OHLC + 成交量（差分 VWAP 口径 + 带量极值，DEC-59）。"""
    sym = bars.symbols[si]
    ag = IntervalAgg(code=sym, iv_code=iv.code, iv_idx=iv.idx, volume=0.0)
    if len(keep_idx) == 0:
        return ag

    px = bars.filled[si] if getattr(bars, "filled", None) is not None else filled_vwap(bars, si)
    vol = bars.vol[si, keep_idx]
    price = px[keep_idx]
    finite = np.isfinite(price)
    ag.n_valid_minutes = int(finite.sum())
    ag.flat_minutes = int((bars.flat[si, keep_idx] != FLAT_NONE).sum())
    ag.illiquid = bool(bars.illiquid[si])
    ag.volume = float(np.nansum(vol))

    if ag.n_valid_minutes == 0:
        return ag

    ag.open_ = float(price[finite][0])
    ag.close = float(price[finite][-1])

    # 带量极值：极值必须在「量 >= k × 区间分钟量中位」的分钟上产生
    med = float(np.median(vol[vol > 0])) if (vol > 0).any() else 0.0
    thresh = extreme_min_vol_multiple * med if med > 0 else 0.0
    backed = vol >= thresh if thresh > 0 else np.ones_like(vol, dtype=bool)
    backed &= finite
    if backed.any():
        h_pos = np.nanargmax(np.where(backed, price, -np.inf))
        l_pos = np.nanargmin(np.where(backed, price, np.inf))
        ag.high = float(price[h_pos])
        ag.low = float(price[l_pos])
        raw_high = float(np.nanmax(price[finite]))
        raw_low = float(np.nanmin(price[finite]))
        ag.suppressed_extreme = bool(
            raw_high > ag.high + 1e-12 or raw_low < ag.low - 1e-12
        )
    else:
        ag.high = float(np.nanmax(price[finite]))
        ag.low = float(np.nanmin(price[finite]))

    # 区间起点价 = 上一区间收盘（区间收益 P1 的定义）
    prev_pos = keep_idx[0] - 1
    while prev_pos >= 0 and not np.isfinite(px[prev_pos]):
        prev_pos -= 1
    if prev_pos >= 0:
        ag.prev_close = float(px[prev_pos])
    else:
        ag.prev_close = ag.open_
    return ag


def load_config_price_settings() -> dict:
    cfg = _load_yaml(SCANNER_YAML)
    return cfg.get("price_series") or {}


__all__ = [
    "DayBars", "IntervalAgg", "TOTAL_MINUTES", "MORNING", "AFTERNOON",
    "FLAT_NONE", "FLAT_ZERO_VOL", "FLAT_ILLIQUID",
    "build_day_bars", "filled_vwap", "minute_index", "index_to_label",
    "interval_slices", "aggregate_interval", "load_config_price_settings",
    "_diff_vwap",
]
