"""基线快照：把「分析后的结构」落盘，替代长期保留原始分钟明细。

## 为什么需要这个

回补原始分时的代价（2026-12-10 实测）：

| 项目 | 数值 |
|---|---|
| 单日原始明细 | 133 万行 / 12 MB |
| 20 日 | 2670 万行 / 247 MB |
| **预计算基线** | **89 万个 float / 7.1 MB** |
| **压缩比** | **35×** |

而且这些原始明细**只被用来算一件事**：每个标的在每个区间的累计量 → 同时点基线。
算完就可以丢。

## 设计

``BaselineSnapshot`` 存的是**已经算好的结构**：

- 每个 ``(symbol, iv_code)`` 的 20 天区间累计量序列 → μ / σ / n_valid / pctl 分布
- 语境的 pos120/pos250/trend/phase（已经由 ``var/context/{hday}.npz`` 单独缓存）

之后扫描器只需读这份快照，**不需要原始分钟明细**。

## 代价（必须说清楚）

快照**无法回溯**：

- 想换区间切分（比如把 M1 拆成两段）→ 必须回补
- 想重算 percentile 的 120 日窗口 → 必须回补
- 想验证「某个中间结果对不对」→ 只有快照，看不到原始数据

所以这是**用可追溯性换存储与速度**。默认**不开启**，
由 ``IV_SNAPSHOT_ONLY=1`` 或显式调用启用。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import numpy as np

SNAPSHOT_VERSION = 1


def snapshot_dir() -> Path:
    env = os.environ.get("IV_SNAPSHOT_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "var" / "iv_snapshot"


def snapshot_path(hday: str) -> Path:
    return snapshot_dir() / f"{hday}.npz"


@dataclass
class SnapshotInfo:
    hday: str
    n_symbols: int
    iv_codes: list[str]
    built_at: str
    source_hdays: list[str]

    def to_dict(self) -> dict:
        return {
            "version": SNAPSHOT_VERSION,
            "hday": self.hday,
            "n_symbols": self.n_symbols,
            "iv_codes": self.iv_codes,
            "built_at": self.built_at,
            "source_hdays": self.source_hdays,
        }


@dataclass
class SnapshotBaseline:
    """基线的最小结构。

    刻意**不 import** ``scanner_core.baseline.Baseline``：快照层要能在
    Kagent 里独立跑（哪怕 scanner 没装）。字段名与 scanner 保持一致，
    双方靠**鸭子类型**对接——``usable`` / ``z()`` 的语义也必须一致。
    """

    iv_code: str
    mu: float
    sigma: float
    n_valid: int
    source: str = "snapshot"
    unit_warn: bool = False

    def __post_init__(self) -> None:
        # 与 scanner baseline.DEFAULT_MIN_VALID 保持同步
        if self.n_valid < 5:
            self.source = self.source

    @property
    def usable(self) -> bool:
        return self.n_valid >= 5 and self.sigma > 0

    def z(self, today_volume: float) -> float:
        if not self.usable or not np.isfinite(today_volume):
            return float("nan")
        return (today_volume - self.mu) / self.sigma



def build_snapshot(
    hday: str,
    *,
    intraday_dir: Path | None = None,
    lookback: int = 20,
) -> dict:
    """从原始分钟明细算出基线结构并落盘。

    只保留扫描真正需要的东西：**每个标的在每个区间的逐日累计量**。
    用 ``vol_matrix`` 存：形状 ``(n_days, n_symbols, n_iv)``，外加 ``symbols`` 与 ``iv_codes``。
    这样 μ/σ/n_valid/pctl 都可以在读取时**即时从矩阵算**，既省空间又不丢灵活性。
    """
    # build 需要 scanner 的区间切分；读快照不需要（所以只在这里 import）
    from scanner_core.bars import build_day_bars, interval_slices
    from scanner_core.config import load_interval_table

    src = intraday_dir or _default_intraday_dir()
    files = sorted(src.glob("*.parquet"))
    files = [f for f in files if f.stem < hday][-lookback:]
    if not files:
        raise FileNotFoundError(f"{src} 下没有 {hday} 之前的日文件")

    ivs = load_interval_table()
    slices = interval_slices(ivs)
    codes = [iv.code for iv in ivs if iv.code in slices]

    days: list[str] = []
    mats: list[np.ndarray] = []
    syms_ref: list[str] | None = None
    for f in files:
        try:
            import pyarrow.parquet as pq

            rows = pq.read_table(
                f, columns=["symbol_key", "time", "price", "vol", "avg"]
            ).to_pylist()
            bars = build_day_bars(rows)
        except Exception:  # noqa: BLE001
            continue
        if bars.n == 0:
            continue
        if syms_ref is None:
            syms_ref = list(bars.symbols)
        # 对齐到同一标的表（缺的填 0）
        idx = {s: i for i, s in enumerate(bars.symbols)}
        aligned = np.zeros((len(syms_ref), len(codes)), dtype=np.float64)
        for j, code in enumerate(codes):
            keep = slices[code][0]
            if len(keep) == 0:
                continue
            sums = bars.vol[:, keep].sum(axis=1)
            for i, sym in enumerate(syms_ref):
                k = idx.get(sym)
                if k is not None:
                    aligned[i, j] = sums[k]
        days.append(f.stem)
        mats.append(aligned)

    if not mats or syms_ref is None:
        raise ValueError("没有可用数据构建快照")

    stack = np.stack(mats, axis=0)                      # (D, N, K)
    out_dir = snapshot_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    p = snapshot_path(hday)
    info = SnapshotInfo(
        hday=hday,
        n_symbols=len(syms_ref),
        iv_codes=codes,
        built_at=datetime.now().isoformat(timespec="seconds"),
        source_hdays=days,
    )
    np.savez_compressed(
        p,
        symbols=np.array(syms_ref, dtype=object),
        iv_codes=np.array(codes, dtype=object),
        vol_matrix=stack,
        meta=np.array(json.dumps(info.to_dict(), ensure_ascii=False)),
    )
    return {"path": str(p), "size_mb": round(p.stat().st_size / 1e6, 2), **info.to_dict()}


def load_snapshot(hday: str) -> dict | None:
    """读基线快照；不存在返回 None（调用方回退到原始明细）。"""
    p = snapshot_path(hday)
    if not p.exists():
        return None
    try:
        z = np.load(p, allow_pickle=True)
        return {
            "symbols": [str(x) for x in z["symbols"]],
            "iv_codes": [str(x) for x in z["iv_codes"]],
            "vol_matrix": z["vol_matrix"],
            "meta": json.loads(str(z["meta"])),
        }
    except Exception:  # noqa: BLE001
        return None


def baselines_from_snapshot(snap: dict, iv_code: str, *, min_valid: int = 5) -> dict:
    """从快照即时算出同时点基线 ``{sym: Baseline}``。

    与 ``baseline.build_baseline`` 同口径：停牌（0）剔除、n_valid<5 不可用。
    """
    codes = list(snap["iv_codes"])
    if iv_code not in codes:
        return {}
    j = codes.index(iv_code)
    mat = np.asarray(snap["vol_matrix"])[:, :, j]        # (D, N)
    out: dict[str, Baseline] = {}
    for i, sym in enumerate(snap["symbols"]):
        col = mat[:, i]
        col = col[np.isfinite(col) & (col > 0)]
        n = int(col.size)
        if n == 0:
            continue
        mu = float(col.mean())
        sd = float(col.std(ddof=1)) if n >= 2 else 0.0
        out[sym] = SnapshotBaseline(
            iv_code=iv_code, mu=mu, sigma=sd, n_valid=n
        )
    return out


def _default_intraday_dir() -> Path:
    env = os.environ.get("IV_INTRADAY_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "opentdx" / "db" / "data" / "intraday"


def should_prune_raw() -> bool:
    """是否允许在快照建成后删除原始明细（默认否）。"""
    return os.environ.get("IV_SNAPSHOT_ONLY", "0") == "1"


__all__ = [
    "SnapshotInfo", "snapshot_dir", "snapshot_path", "build_snapshot",
    "load_snapshot", "baselines_from_snapshot", "should_prune_raw",
    "SNAPSHOT_VERSION", "date",
]