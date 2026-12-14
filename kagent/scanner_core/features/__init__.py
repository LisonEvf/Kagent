"""区间向量（区间级特征）：量能 / 形态 / 语境 / 横截面。

对每个标的、每个评估区间，产出一个可直接喂给规则库的扁平特征向量。

## 口径来源（唯一）

- 量能四指标 V1–V4：QUANT_SPEC §2
- 价格形态 P0–P8：QUANT_SPEC §3
- 语境（位置/趋势/阶段/波动）：QUANT_SPEC §1

本模块**只做数值计算**，不做门控、不出方向——那是 ``rules/`` 的事。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from ..baseline import Baseline, pctl_rank
from ..bars import TOTAL_MINUTES, IntervalAgg
from ..config import THRESHOLDS_YAML, _load_yaml


@dataclass
class VolumeState:
    """量能层（SPEC §2）。"""

    z_pts: float = float("nan")       # V1 同时点累计量 z
    pctl120: float = float("nan")     # V3 历史百分位
    accel: float = float("nan")       # V4 区间内加速度（后半/前半每分钟量）
    peak_cnt: int = 0                 # 量峰数
    ridge_cnt: int = 0                # 量岭分钟数
    volume: float = float("nan")      # 区间累计量（手）
    n_valid: int = 0
    pending_missing: bool = True      # n_valid 不足 → 不出方向


@dataclass
class PriceState:
    """价格层（SPEC §3，全部基于差分 VWAP）。"""

    iv_ret: float = float("nan")      # P1 区间收益（C_iv / C_{iv-1} - 1）
    body_ratio: float = float("nan")  # P2
    upper_shadow: float = float("nan")  # P3
    lower_shadow: float = float("nan")  # P4
    close_pos: float = float("nan")   # P5
    range_pct: float = float("nan")   # 区间振幅 / 昨收
    suppressed_extreme: bool = False  # P8 带量极值未被采信
    close: float = float("nan")
    high: float = float("nan")
    low: float = float("nan")


@dataclass
class ContextState:
    """语境（SPEC §1，盘前一次性算好、全天冻结）。"""

    pos120: float = float("nan")
    pos250: float = float("nan")
    trend: str = "range"              # up | down | range
    phase: str = "mid"                # early | mid | late
    vol_state: str = "normal"         # high | normal | low
    position: str = "mid"             # low | mid | high（双键判定）

    @property
    def ctx_ok(self) -> bool:
        return np.isfinite(self.pos120) and np.isfinite(self.pos250)


@dataclass
class IvVector:
    """一个标的在一个区间上的完整特征向量（规则库的唯一输入）。"""

    code: str
    iv_code: str
    iv_idx: int
    vol: VolumeState = field(default_factory=VolumeState)
    px: PriceState = field(default_factory=PriceState)
    ctx: ContextState = field(default_factory=ContextState)
    illiquid: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# ───────────────────────── 价格层 ─────────────────────────
def price_state(ag: IntervalAgg) -> PriceState:
    """由 :class:`IntervalAgg` 算 P1–P7。区间振幅为 0 时相关比率返回 NaN。"""
    ps = PriceState(close=ag.close, high=ag.high, low=ag.low,
                    suppressed_extreme=ag.suppressed_extreme)
    if not np.isfinite(ag.close):
        return ps
    if np.isfinite(ag.prev_close) and ag.prev_close > 0:
        ps.iv_ret = ag.close / ag.prev_close - 1.0

    rng = ag.high - ag.low
    if np.isfinite(rng) and rng > 0:
        ps.body_ratio = abs(ag.close - ag.open_) / rng
        ps.upper_shadow = (ag.high - max(ag.open_, ag.close)) / rng
        ps.lower_shadow = (min(ag.open_, ag.close) - ag.low) / rng
        ps.close_pos = (ag.close - ag.low) / rng
        if np.isfinite(ag.prev_close) and ag.prev_close > 0:
            ps.range_pct = rng / ag.prev_close
    return ps


# ───────────────────────── 量能层 ─────────────────────────
def volume_state(
    interval_vol: float,
    baseline: Baseline | None,
    history: np.ndarray | None = None,
    *,
    minute_vol: np.ndarray | None = None,
    minute_base: np.ndarray | None = None,
) -> VolumeState:
    """算 V1/V3/V4 + 峰岭谷。

    ``baseline`` 为 None 或不可用 → ``pending_missing=True``（D3：不知道就不说）。
    """
    vs = VolumeState(volume=float(interval_vol) if np.isfinite(interval_vol) else float("nan"))
    if baseline is not None:
        vs.n_valid = baseline.n_valid
        if baseline.usable:
            vs.z_pts = baseline.z(float(interval_vol))
    if history is not None and history.size:
        vs.pctl120 = pctl_rank(float(interval_vol), history)
    if minute_vol is not None and len(minute_vol) >= 10:
        vs.accel = _accel(minute_vol)
    if minute_vol is not None and minute_base is not None and len(minute_vol) == len(minute_base):
        vs.peak_cnt, vs.ridge_cnt = _peak_ridge(minute_vol, minute_base)
    vs.pending_missing = not (np.isfinite(vs.z_pts))
    return vs


def _accel(minute_vol: np.ndarray) -> float:
    """V4：区间后半段每分钟量均值 ÷ 前半段每分钟量均值。"""
    v = np.asarray(minute_vol, dtype=np.float64)
    half = len(v) // 2
    if half == 0:
        return float("nan")
    first, second = v[:half], v[half:]
    m1 = np.nanmean(first) if first.size else float("nan")
    m2 = np.nanmean(second) if second.size else float("nan")
    if not np.isfinite(m1) or m1 <= 0 or not np.isfinite(m2):
        return float("nan")
    return float(m2 / m1)


def _peak_ridge(minute_vol: np.ndarray, minute_base: np.ndarray, thr: float = 1.0) -> tuple[int, int]:
    """峰/岭划分（SPEC §2.4）。

    ``z_m = (V_m − μ_m) / σ_m``；``z_m > thr`` 为「喷发」。

    - 量峰：孤立喷发（前后都不喷发）；
    - 量岭：连续 >= 2 分钟喷发。
    """
    v = np.asarray(minute_vol, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (v - minute_base) / np.where(minute_base > 0, minute_base, np.nan)
    burst = np.nan_to_num(z, nan=-np.inf) > thr
    peaks = 0
    ridge_min = 0
    i = 0
    n = len(burst)
    while i < n:
        if not burst[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and burst[j + 1]:
            j += 1
        length = j - i + 1
        if length == 1:
            peaks += 1
        else:
            ridge_min += length
        i = j + 1
    return peaks, ridge_min


# ───────────────────────── 语境层 ─────────────────────────
# DEC-21：阈值只允许出现在 ``config/thresholds.yaml``，代码里不写死。
# 这里以前是四个模块级字面常量（0.30 / 0.40 / 0.70 / 0.60），与 yaml 的
# ``context.position`` 是**同一组数字的第二份拷贝**——改了 yaml 不会改到这里，
# 于是规则用一套、文档用一套，而且没有任何测试能发现。
_CTX_POS: dict = ((_load_yaml(THRESHOLDS_YAML).get("context") or {}).get("position") or {})


def _ctx_num(section: str, key: str, default: float) -> float:
    """取 ``context.position.{section}.{key}``；缺失或非法时回退到原字面值。"""
    sec = _CTX_POS.get(section)
    try:
        return float(sec[key])  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return default


LOW_POS120_MAX = _ctx_num("low", "pos120_max", 0.30)
LOW_POS250_MAX = _ctx_num("low", "pos250_max", 0.40)
HIGH_POS120_MIN = _ctx_num("high", "pos120_min", 0.70)
HIGH_POS250_MIN = _ctx_num("high", "pos250_min", 0.60)


def position_label(pos120: float, pos250: float) -> str:
    """双键判定（SPEC §1.2）：单用 pos120 会把「跌久了」和「翻倍了」混为一谈。

    「低」「高」都要求 ``pos120`` 与 ``pos250`` **同时**越线；阈值取自
    ``thresholds.yaml`` 的 ``context.position``，不在代码里写死。
    """
    if np.isfinite(pos120) and np.isfinite(pos250):
        if pos120 < LOW_POS120_MAX and pos250 < LOW_POS250_MAX:
            return "low"
        if pos120 > HIGH_POS120_MIN and pos250 > HIGH_POS250_MIN:
            return "high"
    return "mid"


def compute_context(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    *,
    n_pos: int = 120,
    n_long: int = 250,
) -> ContextState:
    """从日线序列算语境。``closes`` 为**截至昨日**的收盘（禁止用今日）。"""
    cs = ContextState()
    closes = np.asarray(closes, dtype=np.float64)
    if closes.size < 20:
        return cs
    last = closes[-1]
    cs.pos120 = _pctl_in_range(last, highs, lows, n_pos)
    cs.pos250 = _pctl_in_range(last, highs, lows, n_long)
    cs.trend = _trend(closes)
    cs.phase = _phase(last, highs, lows, n_pos, closes)
    cs.position = position_label(cs.pos120, cs.pos250)
    return cs


def _pctl_in_range(last: float, highs: np.ndarray, lows: np.ndarray, n: int) -> float:
    h = np.asarray(highs, dtype=np.float64)[-n:]
    l = np.asarray(lows, dtype=np.float64)[-n:]
    m = np.isfinite(h) & np.isfinite(l)
    if not m.any() or not np.isfinite(last):
        return float("nan")
    hi, lo = float(np.max(h[m])), float(np.min(l[m]))
    if hi <= lo:
        return 0.5
    return float((last - lo) / (hi - lo))


def _trend(closes: np.ndarray, short: int = 20) -> str:
    c = np.asarray(closes, dtype=np.float64)
    if c.size < short + 1:
        return "range"
    x = np.arange(short, dtype=np.float64)
    y = c[-short:]
    if not np.all(np.isfinite(y)):
        return "range"
    slope = np.polyfit(x, y, 1)[0]
    ma20 = float(np.mean(y))
    if not np.isfinite(ma20) or ma20 <= 0:
        return "range"
    norm = slope / ma20 * short          # 20 日累计斜率（相对）
    if norm > 0.02:
        return "up"
    if norm < -0.02:
        return "down"
    return "range"


def _phase(last: float, highs: np.ndarray, lows: np.ndarray, n: int, closes: np.ndarray) -> str:
    h = np.asarray(highs, dtype=np.float64)[-n:]
    l = np.asarray(lows, dtype=np.float64)[-n:]
    m = np.isfinite(h) & np.isfinite(l)
    if not m.any():
        return "mid"
    hi, lo = float(np.max(h[m])), float(np.min(l[m]))
    if hi > lo:
        dist = min(abs(last - lo), abs(hi - last)) / (hi - lo)
        if dist < 0.05:
            return "late"
    c = np.asarray(closes, dtype=np.float64)
    if c.size > 6:
        gain = c[-1] / c[-6] - 1.0
        if np.isfinite(gain) and gain > 0.25:
            return "late"
    return "mid"


# ───────────────────────── 噪声门（SPEC §3.1 / 门控链第 7 条） ─────────────────────────
def high_vol_noise(z_pts: float, range_pct: float, atr_pct: float, *, z_min: float = 2.0,
                   range_mult: float = 2.0) -> bool:
    """量能与振幅同时越界 → 方向性证据降级（手册「量能标准化了但价格没标准化」）。"""
    if not (np.isfinite(z_pts) and np.isfinite(range_pct) and np.isfinite(atr_pct)):
        return False
    if atr_pct <= 0:
        return False
    return z_pts >= z_min and (range_pct / atr_pct) >= range_mult


__all__ = [
    "VolumeState", "PriceState", "ContextState", "IvVector",
    "price_state", "volume_state", "position_label", "compute_context",
    "high_vol_noise", "TOTAL_MINUTES",
]
