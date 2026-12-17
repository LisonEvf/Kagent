"""D14-03：把 ``analysis/`` 里写好但零引用的模块接进生产。

## 这个模块存在的唯一理由：**单位与缺失必须显式处理**

``kagent/analysis/sentiment_cycle.py`` 的契约是「百分数」：

    promotion_rate > 70     # %
    loss_effect    > 3      # %
    fail_rate      > 40     # %

而快照里的真实单位是**混合**的（2026-12-14 实测）：

    breadth["promotion_rate"] = 0.0      # %   ✅
    breadth["loss_effect"]    = 0.11     # %   ✅
    breadth["fail_rate"]      = 0.4783   # 0-1 ❌ 差 100 倍
    breadth["up_ratio"]       = 0.6248   # 0-1 ✅

若直接把快照塞进去：``fail_rate=0.4783`` 恒小于 25/40，
`hot`/`overheat`/`cooling` 三条判据全部失效，只剩兜底的 ``cooling``。
**结果不报错、有输出、永远说「退潮」**——典型的静默失效。

因此这里**不做「尽力而为」**：

1. 单位在接入层一次性归一（``_pct``），模块本身保持原契约不变；
2. 任一关键指标缺失 → 返回 ``available=False`` 并说明缺什么，
   **绝不落进 cooling 兜底**（「没样本」≠「退潮」，与 fail_rate 同一原则）。
"""

from __future__ import annotations

from kagent.analysis.sentiment_cycle import SentimentMetrics, compute_sentiment_cycle
from kagent.analysis.sector_rotation import RotationSignal


def _pct(value, *, already_percent: bool) -> float | None:
    """把 0-1 小数转成百分数；``already_percent`` 为真则原样使用。

    值为 ``None`` 时返回 ``None``——**不能当 0**，否则「没样本」会被读成
    「0% 炸板率」这种极强证据（D13-02 的教训）。
    """
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if already_percent else round(v * 100, 2)


def build_sentiment(snap: dict) -> dict:
    """从快照聚合情绪周期；证据不足时如实返回不可用。

    :return: ``{available, phase, score, description, metrics, missing}``
    """
    breadth = snap.get("breadth") or {}

    # 单位归一：前两个在快照里已是百分数，后两个是 0-1
    promotion_rate = _pct(breadth.get("promotion_rate"), already_percent=True)
    loss_effect = _pct(breadth.get("loss_effect"), already_percent=True)
    fail_rate = _pct(breadth.get("fail_rate"), already_percent=False)
    breadth_ratio = breadth.get("up_ratio")
    breadth_ratio = float(breadth_ratio) if breadth_ratio is not None else None
    streak_max = snap.get("streak_max")

    # 跌停封单强度：数据源不提供，**保持 None 而不是 0**。
    # sentime_cycle 的 _check_overheat 用 `limit_down_seal > 0`，
    # 这里给 0 会让该条件恒假；给 None 则整条判据不可用，由下面统一拦。
    limit_down_seal = None

    missing = [
        name for name, val in (
            ("promotion_rate", promotion_rate),
            ("loss_effect", loss_effect),
            ("fail_rate", fail_rate),
            ("up_ratio", breadth_ratio),
            ("streak_max", streak_max),
        ) if val is None
    ]
    if missing:
        # 关键：证据不足就**不判定**。落进 cooling 兜底是在编造结论。
        return {"available": False, "phase": None, "stage_level": None,
                "description": "情绪周期证据不足，未判定", "metrics": None,
                "missing": missing, "degraded": ["limit_down_seal"],
                "conditions": {}, "missing_conditions": []}

    metrics = SentimentMetrics(
        promotion_rate=promotion_rate,
        loss_effect=loss_effect,
        # W4：None 一路传下去；绝不再填 0 使 overheat 第一支路恒假。
        limit_down_seal=None,
        consecutive_limit_up=int(streak_max),
        breadth_ratio=breadth_ratio,
        fail_rate=fail_rate,
    )
    result = compute_sentiment_cycle(metrics)
    return {
        "available": True,
        "phase": result.phase,
        "stage_level": result.stage_level,
        "description": result.description,
        "metrics": result.metrics.model_dump(),
        "missing": [],
        "conditions": result.conditions,
        "missing_conditions": result.missing_conditions,
        "partial": True,
        # 跌停封单强度缺失时，overheat 判据少一条——必须让用户看得见
        "degraded": [] if limit_down_seal is not None else ["limit_down_seal"],
    }


def rotation_tracking(rotation: dict | None) -> RotationSignal | None:
    """从快照的 rotation 块还原轮动信号（供卡片/测试复用）。"""
    tracking = (rotation or {}).get("tracking")
    if not tracking:
        return None
    try:
        return RotationSignal(**tracking)
    except (TypeError, ValueError):
        return None
