"""Area 7 §7.3.1：置信度三档翻译器。

把工程审计指标（0.73 小数 + 样本数）翻译为交易员可操作的三档标签。

铁律：本模块纯规则，不调用 LLM。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# ───────────── 常量 ─────────────

CONFIDENCE_HIGH_THRESHOLD = 0.7
CONFIDENCE_LOW_THRESHOLD = 0.4
MIN_SAMPLES_FOR_HIGH = 30  # 与 calibration.MIN_SAMPLES 对齐


@dataclass(frozen=True)
class ConfidenceLabel:
    """置信度翻译结果。

    Attributes:
        level: 三档标签（HIGH / MEDIUM / LOW）。
        detail: 自然语言详情（含历史命中率角标）。
    """

    level: Literal["HIGH", "MEDIUM", "LOW"]
    detail: str


def translate_confidence(
    raw: float,
    calibrated: float | None = None,
    n_samples: int = 0,
    hit_count: int | None = None,
) -> ConfidenceLabel:
    """将原始/校准后置信度翻译为三档标签。

    Args:
        raw: 原始置信度（0-1）。
        calibrated: 校准后置信度；None 表示未校准。
        n_samples: 校准样本数。
        hit_count: 近 N 次命中数；None 时不显示命中率角标。

    Returns:
        ConfidenceLabel(level, detail)。

    规则：
    - HIGH: calibrated ≥ 0.7 且 n_samples ≥ 30
    - LOW: calibrated < 0.4（无论样本数）
    - MEDIUM: 其余情况（含校准不足）
    """
    # 使用校准值（如有），否则用原始值
    value = calibrated if calibrated is not None else raw

    # 判定档位
    if value >= CONFIDENCE_HIGH_THRESHOLD and n_samples >= MIN_SAMPLES_FOR_HIGH:
        level: Literal["HIGH", "MEDIUM", "LOW"] = "HIGH"
    elif value < CONFIDENCE_LOW_THRESHOLD:
        level = "LOW"
    else:
        level = "MEDIUM"

    # 构造详情文本
    detail = _build_detail(level, value, n_samples, hit_count, calibrated is not None)
    return ConfidenceLabel(level=level, detail=detail)


def _build_detail(
    level: str,
    value: float,
    n_samples: int,
    hit_count: int | None,
    is_calibrated: bool,
) -> str:
    """构造自然语言详情。"""
    parts: list[str] = []

    if level == "HIGH":
        parts.append("高确信")
        if hit_count is not None and n_samples > 0:
            parts.append(f"·近{n_samples}次命中{hit_count}")
        elif is_calibrated:
            parts.append(f"·已校准(n={n_samples})")
    elif level == "MEDIUM":
        if n_samples < MIN_SAMPLES_FOR_HIGH and is_calibrated:
            parts.append("中等·校准中，需额外确认")
        else:
            parts.append("中等·需额外确认")
    else:  # LOW
        parts.append("低·仅观察")

    return "".join(parts)
