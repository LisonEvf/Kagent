"""置信度校准（Area 3：度量层）。

框架第三问：置信度校准（Calibration）。对核心判定（结构判定、诱多/诱空）的置信度
做可靠性校准——按置信度分箱，比较"箱平均置信度"与"箱实际准确率"，量化并修正偏差。

核心指标：
- ``ECE``（Expected Calibration Error）：置信度与实际准确率的加权偏差。越低越校准。
- 分箱统计 ``BinStat``：每个箱的 ``avg_conf`` / ``accuracy`` / ``count``。
- 校准器 ``Calibrator``：由历史样本 ``(raw_conf, accuracy)`` 拟合的单调映射
  （等同框架"分位/Platt"的简化等倾回归 PAVA），样本不足时**保守降级**返回原始值。

铁律：校准器只修正"数值表达"，不改变判定结构；样本量 < MIN_SAMPLES 时不校准，
UI 标"校准不足"而非显示高精度。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 校准所需最小样本数（plan §3.3.2）
MIN_SAMPLES = 30


@dataclass
class BinStat:
    """单个置信度箱的统计。"""

    bin_lo: float
    bin_hi: float
    avg_conf: float
    accuracy: float
    count: int


@dataclass
class Calibrator:
    """等倾回归（PAVA）拟合的单调校准器。

    :ivar mapping: 排序后的 ``(raw_conf, calibrated)`` 采样点（单调非降）。
    :ivar n_samples: 拟合样本数。
    :ivar sufficient: 样本是否充足（>= MIN_SAMPLES）；不足时 ``calibrate`` 原样返回。
    """

    method: str = "isotonic"
    mapping: list[tuple[float, float]] = field(default_factory=list)
    n_samples: int = 0
    sufficient: bool = False


def bin_confidences(
    conf: list[float], acc: list[bool], bins: int = 10
) -> list[BinStat]:
    """把 (confidence, accuracy) 按等宽箱分箱（箱界 [0,1]）。

    :param conf: 置信度列表 ∈[0,1]。
    :param acc: 是否正确（ground-truth）的布尔列表，与 conf 等长。
    :param bins: 箱数（默认 10）。
    :returns: 每个箱的 :class:`BinStat`（空箱 count=0，accuracy=0）。
    """
    if len(conf) != len(acc):
        raise ValueError("conf 与 acc 等长")
    n = len(conf)
    stats: list[BinStat] = []
    for i in range(bins):
        lo = i / bins
        hi = (i + 1) / bins
        in_bin = [j for j in range(n) if (lo <= conf[j] < hi) or (i == bins - 1 and conf[j] == 1.0)]
        count = len(in_bin)
        avg_conf = sum(conf[j] for j in in_bin) / count if count else 0.0
        accuracy = sum(acc[j] for j in in_bin) / count if count else 0.0
        stats.append(BinStat(bin_lo=round(lo, 4), bin_hi=round(hi, 4),
                             avg_conf=round(avg_conf, 4), accuracy=round(accuracy, 4), count=count))
    return stats


def compute_ece(conf: list[float], acc: list[bool], bins: int = 10) -> float:
    """Expected Calibration Error（0~1，越低越校准）。

    ECE = Σ_bin (n_bin / N) · |箱平均置信度 − 箱实际准确率|。空箱不计入。
    """
    if not conf:
        return 0.0
    stats = bin_confidences(conf, acc, bins)
    n = len(conf)
    ece = 0.0
    for s in stats:
        if s.count > 0:
            ece += (s.count / n) * abs(s.avg_conf - s.accuracy)
    return round(ece, 6)


def _pava(y: list[float]) -> list[float]:
    """邻域合并算法（Pool Adjacent Violators），求 y 的等倾回归拟合（单调非降）。

    每个块记为 ``[sum, count]``；新值建单块，若前一块均值 > 当前块均值则合并，
    直至整体单调非降。

    :param y: 按 x 升序排列的目标值（准确率）。
    :returns: 单调非降的拟合序列（与原长一致）。
    """
    if not y:
        return []
    blocks: list[list[float]] = [[y[0], 1]]
    for value in y[1:]:
        blocks.append([value, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            cur = blocks.pop()          # 后一块（当前）
            prev = blocks.pop()         # 前一块
            blocks.append([prev[0] + cur[0], prev[1] + cur[1]])
    out: list[float] = []
    for s, c in blocks:
        out.extend([s / c] * c)
    return out


def fit_calibrator(samples: list[tuple[float, float]]) -> Calibrator:
    """由历史样本 ``(raw_conf, accuracy)`` 拟合单调校准器。

    按 raw_conf 升序排序后做 PAVA 等倾回归，得到单调非降映射。样本不足
    （< MIN_SAMPLES）时 ``sufficient=False``，``calibrate`` 会原样返回。
    """
    n = len(samples)
    sufficient = n >= MIN_SAMPLES
    mapping: list[tuple[float, float]] = []
    if n >= 2:
        ordered = sorted(samples, key=lambda s: s[0])
        xs = [s[0] for s in ordered]
        ys = _pava([s[1] for s in ordered])
        mapping = list(zip(xs, ys))
    return Calibrator(method="isotonic", mapping=mapping, n_samples=n, sufficient=sufficient)


def calibrate(c: Calibrator, raw: float) -> float:
    """把原始置信度映射为校准后值。

    - 样本不足（``c.sufficient=False``）或无拟合点 → 返回原始值（保守降级）。
    - 否则在拟合映射上做线性插值（边界外截断）。
    """
    if not c.sufficient or not c.mapping:
        return raw
    pts = c.mapping
    if raw <= pts[0][0]:
        return float(pts[0][1])
    if raw >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= raw <= x1:
            if x1 == x0:
                return float(y0)
            frac = (raw - x0) / (x1 - x0)
            return round(y0 + frac * (y1 - y0), 6)
    return float(pts[-1][1])


def calibration_status(n_samples: int) -> str:
    """UI 角标文本：样本充足/不足。"""
    if n_samples >= MIN_SAMPLES:
        return f"校准中 n={n_samples}"
    return f"校准不足(需≥{MIN_SAMPLES}样本)"


# ────────────── 持久化校准库 ──────────────

import json
import os
from datetime import datetime


class CalibrationStore:
    """按信号类型持久化校准器（样本 → 拟合 → 校准）。

    数据落 ``path``（默认语义记忆/数据目录下的 ``calibration.json``）。
    样本不足时 ``calibrate`` 保守返回原始置信度，UI 标"校准不足"。

    :param path: 持久化文件路径；``None`` 时不做磁盘读写（内存态）。
    """

    def __init__(self, path: str | None = None) -> None:
        self.path = path
        self._samples: dict[str, list[tuple[float, float]]] = {}
        self._calibrators: dict[str, Calibrator] = {}
        if path and os.path.exists(path):
            self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for name, samples in data.get("samples", {}).items():
                self._samples[name] = [tuple(s) for s in samples]
            for name, cal in data.get("calibrators", {}).items():
                self._calibrators[name] = Calibrator(
                    method=cal["method"],
                    mapping=[tuple(p) for p in cal["mapping"]],
                    n_samples=cal["n_samples"],
                    sufficient=cal["sufficient"],
                )
        except (json.JSONDecodeError, OSError, KeyError):
            pass  # 损坏/不可读 → 用空态

    def save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        data = {
            "saved_at": datetime.now().isoformat(),
            "samples": {k: [list(s) for s in v] for k, v in self._samples.items()},
            "calibrators": {
                k: {"method": v.method, "mapping": [list(p) for p in v.mapping],
                    "n_samples": v.n_samples, "sufficient": v.sufficient}
                for k, v in self._calibrators.items()
            },
        }
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def record(self, name: str, raw_conf: float, correct: bool) -> None:
        """记录一个样本并重新拟合该信号校准器。"""
        self._samples.setdefault(name, []).append((float(raw_conf), bool(correct)))
        self._calibrators[name] = fit_calibrator(self._samples[name])

    def calibrate(self, name: str, raw: float) -> float:
        """按信号名校准；样本不足/未拟合时返回原始值。"""
        cal = self._calibrators.get(name)
        if cal is None:
            return raw
        return calibrate(cal, raw)

    def n_samples(self, name: str) -> int:
        return len(self._samples.get(name, []))

    def status(self, name: str) -> str:
        return calibration_status(self.n_samples(name))

    def calibration_ece(self, name: str) -> dict | None:
        """某信号校准前后 ECE 量化（plan §3.3 DoD：before/after）。

        :returns: ``{"before": float, "after": float, "n": int}``；样本 < 2 返回 ``None``。

        - ``before``：用原始置信度算的 ECE。
        - ``after``：用校准器映射后的置信度算的 ECE；样本不足/未拟合时校准器
          保守降级返回原始值，故 ``after == before``（不假装有改善）。
        """
        samples = self._samples.get(name, [])
        if len(samples) < 2:
            return None
        raws = [rc for rc, _ in samples]
        accs = [bool(c) for _, c in samples]
        ece_before = compute_ece(raws, accs)
        cal = self._calibrators.get(name)
        if cal is None or not cal.sufficient or not cal.mapping:
            ece_after = ece_before  # 未校准：before==after（保守，不伪造改善）
        else:
            calibrated = [calibrate(cal, rc) for rc in raws]
            ece_after = compute_ece(calibrated, accs)
        return {"before": ece_before, "after": ece_after, "n": len(samples)}

    def snapshot(self) -> dict:
        """导出校准库快照（供治理看板/测试）。"""
        return {
            name: {"n": cal.n_samples, "sufficient": cal.sufficient,
                   "mapping": [list(p) for p in cal.mapping]}
            for name, cal in self._calibrators.items()
        }

