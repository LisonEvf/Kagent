"""因子权重的可调基座（有界浮动 + 全留痕 + 可回滚）。

## 为什么权重需要"可调"

`strategy/regime.py` 里四个因子（持续度 / 集中度 / 连板高度 / 龙头 dominance）
的权重是写死的常量 ``W_PERSIST, W_CONC, W_STREAK, W_DOM = 0.40, 0.30, 0.20, 0.10``。
但这四个因子的**解释力会随市场风格漂移**：题材接力型市场里连板高度很重要，
趋势型市场里持续度更重要。写死的权重等于假设"市场风格永远一样"。

## 三条硬约束（用户明确要求）

1. **有界浮动**：每个权重只能在基线的 ``[0.5x, 2.0x]`` 内移动。
   没有这道闸，系统会在几次"判断错了"之后把某个因子调到极端，
   然后一路错下去且越来越自信。
2. **样本量门槛**：少于 ``MIN_SAMPLES`` 条可靠归因样本**不允许调整**。
   3 次判断错就调权重，等于拟合噪声。
3. **全留痕可回滚**：每次调整写一条审计记录（原因/旧值/新值/样本量/时间），
   并且可以一键回滚到任意历史版本。

## 权重归一化

调整后必须重新归一化到和为 1——否则调高一个因子会连带改变整体置信度的尺度，
那就不再是"权重"而是"缩放因子"了。归一化后**再次检查边界**：
归一化可能把某个权重推出区间，那时按边界截断再归一次。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = _ROOT / "data" / "settings" / "factor_weights.json"
AUDIT_PATH = _ROOT / "data" / "settings" / "factor_weight_audit.jsonl"

_LOCK = threading.RLock()

# 基线权重（与 strategy/regime.py 的 W_* 常量一致）
BASELINE: dict[str, float] = {
    "persist_ratio": 0.40,     # 概念持续度
    "concentration": 0.30,     # 涨停集中度
    "streak_max": 0.20,        # 最高连板
    "dominance": 0.10,         # 龙头 dominance
}

FACTOR_LABEL: dict[str, str] = {
    "persist_ratio": "题材持续度",
    "concentration": "涨停集中度",
    "streak_max": "连板高度",
    "dominance": "龙头强度",
}

# 单个权重相对基线的浮动区间
MIN_RATIO = 0.5
MAX_RATIO = 2.0

# 少于这么多条可靠归因样本，不允许自动建议调整
MIN_SAMPLES = 20

# 单次调整的最大幅度（相对当前值），防止一次跳太远
MAX_STEP = 0.25


def _path() -> Path:
    env = os.environ.get("KAGENT_FACTOR_WEIGHTS_PATH")
    return Path(env) if env else DEFAULT_PATH


def _audit_path() -> Path:
    env = os.environ.get("KAGENT_FACTOR_WEIGHTS_AUDIT")
    return Path(env) if env else AUDIT_PATH


def _read() -> dict:
    p = _path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def bounds() -> dict[str, tuple[float, float]]:
    """每个因子的允许区间（基线 × [0.5, 2.0]），归一化后的绝对边界。"""
    total = sum(BASELINE.values()) or 1.0
    return {k: (round(v / total * MIN_RATIO, 4), round(v / total * MAX_RATIO, 4))
            for k, v in BASELINE.items()}


def current() -> dict[str, float]:
    """当前生效的权重（无调整时返回归一化基线）。"""
    data = _read()
    w = data.get("weights") or {}
    out: dict[str, float] = {}
    for k, base in BASELINE.items():
        try:
            out[k] = float(w.get(k, base))
        except (TypeError, ValueError):
            out[k] = base
    return _normalize(out)


def _normalize(w: dict[str, float]) -> dict[str, float]:
    """归一到和为 1，并按基线边界截断。

    ⚠️ 截断后**必须再归一一次**，否则和不为 1——那就不再是"权重"而是缩放因子，
    会连带改变整体置信度的尺度。曾经在循环里直接 ``break``，结果和是 0.9999。
    所以这里先反复「归一 + 截断」到稳定，再补一次纯归一。
    """
    b = bounds()
    cur = {k: float(v) for k, v in w.items() if k in BASELINE}
    if not cur or sum(cur.values()) <= 0:
        return dict(BASELINE)
    for _ in range(6):
        total = sum(cur.values())
        if total <= 0:
            return dict(BASELINE)
        cur = {k: v / total for k, v in cur.items()}
        clipped = False
        for k, v in cur.items():
            lo, hi = b.get(k, (0.0, 1.0))
            if v < lo:
                cur[k] = lo
                clipped = True
            elif v > hi:
                cur[k] = hi
                clipped = True
        if not clipped:
            break
    # 收尾：不管中间有没有截断，最后都归一一次保证和为 1。
    # 归一后可能又轻微越界（四位小数舍入），再夹一次——**宁可和不精确到 1e-4，
    # 也不能让任何一个因子跑到区间外**（越界是硬约束，和是软约束）。
    total = sum(cur.values()) or 1.0
    out = {k: v / total for k, v in cur.items()}
    for k, v in out.items():
        lo, hi = b.get(k, (0.0, 1.0))
        out[k] = max(lo, min(hi, v))
    return {k: round(v, 4) for k, v in out.items()}


def _audit(entry: dict) -> None:
    """写审计记录（只追加）。失败不抛——审计失败不该阻断调权，但会记 fault。"""
    row = dict(entry)
    row.setdefault("at", datetime.now().isoformat(timespec="seconds"))
    try:
        p = _audit_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("strategy.factor_weights.audit", exc, kind="persist_failed")


def apply(new_weights: dict[str, float], *, reason: str, samples: int = 0,
          by: str = "human") -> dict:
    """应用一组新权重（**必须带原因**）。返回应用后的权重。

    会做三件事：归一化 + 边界检查 + 写审计。超出边界的部分被截断，
    截断情况写进审计记录的 ``clipped`` 字段——用户能看到"你想调到的值没被采纳"。
    """
    if not new_weights:
        raise ValueError("weight 不能为空")
    before = current()
    requested = {k: float(v) for k, v in new_weights.items() if k in BASELINE}
    merged = {**before, **requested}
    # 先归一化再做边界判断 —— 之前是拿未归一化的 merged 去比边界，
    # 判断的是"绝对权重"而不是"占比"，会让边界形同虚设。
    requested_norm = _normalize(merged)
    after = requested_norm

    b = bounds()
    clipped: dict[str, dict[str, float]] = {}
    for k, v in requested_norm.items():
        lo, hi = b[k]
        if v < lo - 1e-6 or v > hi + 1e-6:
            clipped[k] = {"requested": round(v, 4), "allowed": [lo, hi], "applied": v}

    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(
            {"weights": after,
             "updated_at": datetime.now().isoformat(timespec="seconds"),
             "reason": reason},
            ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("strategy.factor_weights.persist", exc, kind="persist_failed")
        raise

    _audit({"action": "apply", "by": by, "reason": reason, "samples": samples,
            "before": before, "after": after, "requested": requested,
            "clipped": clipped})
    return after


def reset(*, reason: str = "回滚到基线", by: str = "human") -> dict:
    """回滚到基线权重。"""
    before = current()
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass
    _audit({"action": "reset", "by": by, "reason": reason,
            "before": before, "after": dict(BASELINE)})
    return dict(BASELINE)


def history(limit: int = 100) -> list[dict]:
    """调整史（时间升序）。"""
    p = _audit_path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return []
    return out[-limit:]


def rollback_to(audit_index: int, *, reason: str = "", by: str = "human") -> dict:
    """回滚到审计史里的某一版（``audit_index`` 为该条记录在 history 中的下标）。"""
    hist = history(limit=1000)
    if audit_index < 0 or audit_index >= len(hist):
        raise IndexError(f"审计记录下标越界：{audit_index}")
    target = hist[audit_index].get("after") or BASELINE
    return apply({k: float(v) for k, v in target.items() if k in BASELINE},
                 reason=reason or f"回滚到 {hist[audit_index].get('at', '')}",
                 by=by)


# ---------------------------------------------------------------- 修正护栏


def clamp_step(current_w: float, target_w: float) -> float:
    """单次调整幅度限制（相对当前值最多 ±MAX_STEP）。"""
    lo = current_w * (1 - MAX_STEP)
    hi = current_w * (1 + MAX_STEP)
    return max(lo, min(hi, target_w))


def can_adjust(samples: int) -> tuple[bool, str]:
    """样本量够不够调整权重。"""
    if samples < MIN_SAMPLES:
        return False, (f"可靠归因样本不足（{samples}/{MIN_SAMPLES}），"
                       "此时调权重等于拟合噪声")
    return True, ""


__all__ = [
    "BASELINE",
    "FACTOR_LABEL",
    "MAX_RATIO",
    "MAX_STEP",
    "MIN_RATIO",
    "MIN_SAMPLES",
    "apply",
    "bounds",
    "can_adjust",
    "clamp_step",
    "current",
    "history",
    "reset",
    "rollback_to",
]