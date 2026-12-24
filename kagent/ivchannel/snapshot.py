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
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np

from kagent import paths
from kagent.scanner_core.baseline import DEFAULT_MIN_VALID, Baseline

SNAPSHOT_VERSION = 1


def snapshot_dir() -> Path:
    """快照目录（``IV_SNAPSHOT_DIR`` 或 ``<repo>/var/iv_snapshot``）。"""
    return paths.snapshot_dir()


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
class SnapshotBaseline(Baseline):
    """基线的最小结构（快照读出来的那份，与 :class:`Baseline` 鸭子类型兼容）。

    以前这里手写了一份 ``usable`` / ``z()``，和 ``scanner_core.baseline.Baseline``
    是两套实现——``DEFAULT_MIN_VALID`` 一改，快照路径与原始明细路径就会用不同的
    可用性判定，而且没人能发现。现在直接继承真身，语义只有一份。

    ``iv_idx`` 默认 -1：快照矩阵只按 ``iv_code`` 取列，不带下标（扫描器也不会用它）。
    ``kw_only`` 是必须的：``Baseline`` 已经有带默认值的 ``source`` / ``unit_warn``，
    而 ``iv_idx`` 带默认值、字段顺序必须排在它们之后。
    """

    iv_code: str
    mu: float
    sigma: float
    n_valid: int
    iv_idx: int = field(default=-1, kw_only=True)
    source: str = "snapshot"
    unit_warn: bool = False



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
    # build 需要区间切分；读快照不需要（所以只在这里 import）
    from kagent.scanner_core.bars import build_day_bars, interval_slices
    from kagent.scanner_core.config import load_interval_table

    from kagent.data import intraday_store

    src = intraday_dir or _default_intraday_dir()
    if intraday_dir is None and not intraday_store.legacy_mode():
        # 2026-12-24：生产默认从 canonical DataService 取历史分钟（canonical 未覆盖
        # 的尾部日期在 store 内回退旧 parquet）。
        day_files: list[tuple[str, object]] = [
            (d, None) for d in intraday_store.available_days(before=hday)[-lookback:]
        ]
        if not day_files:
            raise FileNotFoundError(f"canonical/legacy 都没有 {hday} 之前的分钟数据")
    else:
        files = sorted(src.glob("*.parquet"))
        files = [f for f in files if f.stem < hday][-lookback:]
        if not files:
            raise FileNotFoundError(f"{src} 下没有 {hday} 之前的日文件")
        day_files = [(f.stem, f) for f in files]

    ivs = load_interval_table()
    slices = interval_slices(ivs)
    codes = [iv.code for iv in ivs if iv.code in slices]

    days: list[str] = []
    mats: list[np.ndarray] = []
    syms_ref: list[str] | None = None
    for day, f in day_files:
        try:
            if f is None:
                rows = intraday_store.load_day_rows(day) or []
            else:
                import pyarrow.parquet as pq

                rows = pq.read_table(
                    f, columns=["symbol_key", "time", "price", "vol", "avg"]
                ).to_pylist()
            bars = build_day_bars(rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.ivchannel.snapshot:142', exc, kind="degraded")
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
        days.append(day)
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


def baselines_from_snapshot(
    snap: dict, iv_code: str, *, min_valid: int = DEFAULT_MIN_VALID
) -> dict:
    """从快照即时算出同时点基线 ``{sym: Baseline}``。

    与 ``baseline.build_baseline`` 同口径：停牌（0）剔除、``n_valid`` 不足则
    ``usable=False``（D3：不知道就不说）。``min_valid`` 只用于**记录**——
    判定本身走 :class:`Baseline` 的 ``DEFAULT_MIN_VALID``，避免两处口径不一致。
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
            iv_code=iv_code, mu=mu, sigma=sd, n_valid=n,
        )
    return out


def _default_intraday_dir() -> Path:
    """分时日文件目录，与回补/扫描同源（:func:`kagent.paths.intraday_dir`）。"""
    return paths.intraday_dir()


def should_prune_raw() -> bool:
    """是否允许在快照建成后删除原始明细（默认否）。"""
    return os.environ.get("IV_SNAPSHOT_ONLY", "0") == "1"


__all__ = [
    "SnapshotInfo", "snapshot_dir", "snapshot_path", "build_snapshot",
    "load_snapshot", "baselines_from_snapshot", "should_prune_raw",
    "SNAPSHOT_VERSION", "date",
]
