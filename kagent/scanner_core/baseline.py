"""同时点基线构建（M1 / DEC-16 / DEC-17 / DEC-18 / DEC-55）。

同时点基线回答一个问题：**「今天这个区间，相对它自己在这个时段的历史常态，
多出来了多少量」**。

## 三条核心纪律

1. **D1 同时点**：分母必须是**同一区间**的历史分布，不是全天均量按分钟缩放。
   开盘段量密度是盘中的 2.3×（EVT-21），用全天均量会永远判"放量"。
2. **D3 不知道就不说**：``n_valid < min_valid`` 时**不输出方向**，
   而不是拿 n=1 的"均值"当基线（DEC-17）。
3. **σ 用方差合成**（DEC-16）：:

       σ_iv = sqrt(Σ_{m∈iv} σ_m²)

   不是 ``mean(σ_m)``。否则 60 分钟的 M1/M2/A2 会被标准化不足，系统性"假放量"。

## 来源分档（DEC-55）

基线样本优先用**盘前历史**，其次**今日盘中自累积**。两者不同源，**不得混算**：

- ``prebuild``：来自历史日文件；
- ``self_accumulate``：来自今日已走完的区间（只能逐区间累加，一日只贡献 1 个观测）。

本模块**不混算**：``Baseline.source`` 标明来源，调用方按来源分档使用。

## 已知数据事实（2026-12-09 实测）

数仓 ``avg``（实时采集）与历史接口 ``avg``（事后重建）在同一天同一分钟
**不一致**（11.483 vs 11.491，``vol`` 相同）。因此历史日与今日数据若来源不同，
``Baseline.unit_warn=True``，调用方应当降级而不是混合使用。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .bars import DayBars, interval_slices
from .config import Interval

DEFAULT_MIN_VALID = 5


@dataclass
class Baseline:
    """一个区间的同时点基线。"""

    iv_code: str
    iv_idx: int
    mu: float                # 历史同时点累计量的均值（手）
    sigma: float             # 标准差（方差合成）
    n_valid: int             # 有效历史日数（停牌/无成交已剔除）
    source: str              # prebuild | self_accumulate
    unit_warn: bool = False  # 历史日与今日数据来源不一致

    @property
    def usable(self) -> bool:
        """n_valid 是否达到出方向的最低要求。"""
        return self.n_valid >= DEFAULT_MIN_VALID and self.sigma > 0

    def z(self, today_volume: float) -> float:
        """同时点量能 z 分。基线不可用时返回 NaN（**不返回 0 冒充中性**）。"""
        if not self.usable or not np.isfinite(today_volume):
            return float("nan")
        return (today_volume - self.mu) / self.sigma


def build_baseline(
    series_by_day: dict[str, DayBars],
    iv: Interval,
    *,
    keep_idx: np.ndarray | None = None,
    source: str = "prebuild",
    min_valid: int = DEFAULT_MIN_VALID,
    unit_warn: bool = False,
) -> dict[str, Baseline]:
    """为**一个区间**构建全市场同时点基线。

    ``series_by_day``: ``{hday: DayBars}``，每份都必须是同一份标的表（或至少含
    今日的标的）。停牌/无成交日从样本中剔除，**不当作 0**（DEC-18）。

    返回 ``{sym: Baseline}``。
    """
    if keep_idx is None:
        keep_idx = _keep_index(iv)
    if not series_by_day:
        return {}

    # 矩阵化：一次性对 (N, m) 沿分钟轴求和，而不是逐标的 nansum。
    # 逐标的版本在 20 天 × 5569 只下会调 20×5569 次 numpy 归约（实测占 2.4s / 6.5s）。
    vol_by_sym: dict[str, list[float]] = {}
    if len(keep_idx) == 0:
        return {}
    for hday, bars in series_by_day.items():
        if bars.n == 0:
            continue
        sums = bars.vol[:, keep_idx].sum(axis=1)      # (N,) 一次算完
        ok = np.isfinite(sums) & (sums > 0)           # 停牌 / 全天无成交：剔除，不当 0
        for sym, v, good in zip(bars.symbols, sums, ok):
            if good:
                vol_by_sym.setdefault(sym, []).append(float(v))

    out: dict[str, Baseline] = {}
    for sym, vals in vol_by_sym.items():
        arr = np.asarray(vals, dtype=np.float64)
        n = int(len(arr))
        mu = float(arr.mean()) if n else float("nan")
        sd = float(arr.std(ddof=1)) if n >= 2 else 0.0
        out[sym] = Baseline(
            iv_code=iv.code,
            iv_idx=iv.idx,
            mu=mu,
            sigma=sd,
            n_valid=n,
            source=source,
            unit_warn=unit_warn,
        )
    return out


def sigma_from_minute_sigmas(minute_sigmas: np.ndarray) -> float:
    """DEC-16：``σ_iv = sqrt(Σ σ_m²)``。"""
    a = np.asarray(minute_sigmas, dtype=np.float64)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return float("nan")
    return float(np.sqrt((a ** 2).sum()))


def build_minute_baseline(
    series_by_day: dict[str, np.ndarray],
    keep_idx: np.ndarray,
) -> tuple[float, float, int]:
    """逐分钟建立基线后按方差合成，得到区间级 ``(mu, sigma, n_valid)``。

    ``series_by_day``: ``{hday: (N_sym, 240) 分钟量矩阵}``（同一标的顺序）。

    这是 **DEC-16 的严格实现**：先算每分钟的历史 μ_m / σ_m，再对区间求和。
    与「直接把区间累计量当样本」相比，前者对缺失分钟更稳（某天某分钟缺，
    只影响那一分钟，不整段作废）。
    """
    if not series_by_day:
        return float("nan"), float("nan"), 0
    mats = []
    for m in series_by_day.values():
        a = np.asarray(m, dtype=np.float64)
        if a.ndim == 2 and a.shape[1] == 240:
            mats.append(a)
    if not mats:
        return float("nan"), float("nan"), 0
    stack = np.stack(mats, axis=0)              # (D, N, 240)
    sub = stack[:, :, keep_idx]                 # (D, N, m)
    valid = sub > 0
    n_valid = valid.sum(axis=(0, 2))            # (N,) 有效日数
    mu_m = np.where(valid, sub, np.nan)
    mu = np.nanmean(np.nansum(mu_m, axis=2), axis=0)
    # 每分钟的标准差 → 方差合成
    with np.errstate(invalid="ignore"):
        sd_m = np.nanstd(mu_m, axis=0, ddof=1)  # (N, m)
    sigma = np.sqrt(np.nansum(np.where(np.isfinite(sd_m), sd_m, 0.0) ** 2, axis=1))
    return float(np.nanmean(mu)), float(np.nanmean(sigma)), int(np.nanmax(n_valid))


def _keep_index(iv: Interval) -> np.ndarray:
    table = [iv]
    sl = interval_slices(table)
    return sl[iv.code][0]


def build_today_self_accumulation(
    bars: DayBars,
    completed: list[Interval],
) -> dict[str, Baseline]:
    """今日自累积基线：只用**已走完**的区间（DEC-55）。

    注意：一日只贡献 **1 个观测**，样本会一直很薄（n = 已完成区间数）。
    所以 ``source`` 必须标为 ``self_accumulate``，调用方不得与历史混算。
    """
    if not completed:
        return {}
    sl = interval_slices(completed)
    accum: dict[str, list[float]] = {}
    for iv in completed:
        keep, _ = sl[iv.code]
        if len(keep) == 0:
            continue
        for si, sym in enumerate(bars.symbols):
            v = float(np.nansum(bars.vol[si, keep]))
            if np.isfinite(v) and v > 0:
                accum.setdefault(sym, []).append(v)
    out: dict[str, Baseline] = {}
    for sym, vals in accum.items():
        arr = np.asarray(vals, dtype=np.float64)
        out[sym] = Baseline(
            iv_code="TODAY",
            iv_idx=-1,
            mu=float(arr.mean()),
            sigma=float(arr.std(ddof=1)) if len(arr) >= 2 else 0.0,
            n_valid=int(len(arr)),
            source="self_accumulate",
        )
    return out


def pctl_rank(value: float, history: np.ndarray) -> float:
    """``value`` 在 ``history`` 中的分位（0..1）。NaN 输入返回 NaN。"""
    h = np.asarray(history, dtype=np.float64)
    h = h[np.isfinite(h)]
    if not np.isfinite(value) or h.size == 0:
        return float("nan")
    return float((h <= value).sum() / h.size)


__all__ = [
    "Baseline", "build_baseline", "build_minute_baseline", "sigma_from_minute_sigmas",
    "build_today_self_accumulation", "pctl_rank", "DEFAULT_MIN_VALID",
]
