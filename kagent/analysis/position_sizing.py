"""Area 8 §8.3.4：量化仓位计算器。

基于凯利公式变体 + 波动率调整，输出量化仓位比例。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class PositionSizingInput(BaseModel):
    """仓位计算输入参数。"""

    win_rate: float = Field(default=0.5, description="近期胜率")
    avg_win_loss_ratio: float = Field(default=1.5, description="平均盈亏比")
    volatility: float = Field(default=0.03, description="标的波动率（日收益率标准差）")
    max_position: float = Field(default=0.8, description="账户最大仓位上限")
    current_position: float = Field(default=0.0, description="当前仓位")
    scenario: str = Field(default="inline", description="above/inline/below")


class PositionSizingResult(BaseModel):
    """仓位计算结果。"""

    size_ratio: float = Field(description="建议仓位比例")
    kelly_fraction: float = Field(description="原始凯利分数")
    vol_adjust: float = Field(description="波动率调整系数")
    reason: str = Field(description="计算依据说明")


# ── 情景仓位上限映射 ────────────────────────────────────────
_SCENARIO_CAPS: dict[str, float] = {
    "below": 0.3,
    "inline": 0.6,
    "above": 1.0,  # above 不设额外上限，由 max_position 约束
}

_TARGET_VOL = 0.02  # 目标日波动率 2%


def calculate_position_size(inp: PositionSizingInput) -> PositionSizingResult:
    """凯利公式变体 + 波动率调整仓位计算。

    步骤：
    1. kelly = win_rate - (1-win_rate)/avg_win_loss_ratio
    2. kelly = max(kelly, 0)  # 负凯利→0
    3. target_vol = 0.02  # 目标日波动率2%
    4. vol_adjust = min(target_vol / volatility, 2.0) if volatility > 0 else 1.0
    5. raw_size = kelly * vol_adjust
    6. 情景上限：below ≤ 0.3, inline ≤ 0.6, above ≤ max_position
    7. size = min(raw_size, scenario_cap, max_position - current_position)
    8. size = max(size, 0)
    """
    # ── Step 1-2: 凯利分数 ──────────────────────────────────
    if inp.avg_win_loss_ratio > 0:
        kelly = inp.win_rate - (1.0 - inp.win_rate) / inp.avg_win_loss_ratio
    else:
        kelly = 0.0
    kelly = max(kelly, 0.0)

    # ── Step 3-4: 波动率调整 ────────────────────────────────
    if inp.volatility > 0:
        vol_adjust = min(_TARGET_VOL / inp.volatility, 2.0)
    else:
        vol_adjust = 1.0

    # ── Step 5: 原始仓位 ────────────────────────────────────
    raw_size = kelly * vol_adjust

    # ── Step 6: 情景上限 ────────────────────────────────────
    scenario_cap = _SCENARIO_CAPS.get(inp.scenario, _SCENARIO_CAPS["inline"])
    # above 情景使用 max_position 作为 cap
    if inp.scenario == "above":
        scenario_cap = inp.max_position

    # ── Step 7-8: 最终仓位 ──────────────────────────────────
    remaining = inp.max_position - inp.current_position
    size = min(raw_size, scenario_cap, remaining)
    size = max(size, 0.0)

    # ── 生成原因说明 ────────────────────────────────────────
    reason = _build_reason(inp, kelly, vol_adjust, raw_size, scenario_cap, size)

    return PositionSizingResult(
        size_ratio=round(size, 6),
        kelly_fraction=round(kelly, 6),
        vol_adjust=round(vol_adjust, 4),
        reason=reason,
    )


def _build_reason(
    inp: PositionSizingInput,
    kelly: float,
    vol_adjust: float,
    raw_size: float,
    scenario_cap: float,
    final_size: float,
) -> str:
    """生成可读的计算依据说明。"""
    parts: list[str] = []

    # 凯利部分
    parts.append(
        f"凯利分数={kelly:.4f}"
        f"(胜率{inp.win_rate:.0%},盈亏比{inp.avg_win_loss_ratio:.1f})"
    )

    # 波动率调整
    parts.append(f"波动率调整={vol_adjust:.2f}(σ={inp.volatility:.2%})")

    # 约束因素
    constraints: list[str] = []
    if final_size <= 0:
        if kelly <= 0:
            constraints.append("凯利≤0(期望为负)")
        if inp.current_position >= inp.max_position:
            constraints.append("已满载")
        if raw_size > 0 and final_size < raw_size:
            constraints.append(f"情景{inp.scenario}上限{scenario_cap:.0%}")
    else:
        limiting: list[str] = []
        eps = 1e-9
        if abs(final_size - raw_size) < eps:
            limiting.append("凯利×波调")
        if abs(final_size - scenario_cap) < eps:
            limiting.append(f"情景{inp.scenario}上限{scenario_cap:.0%}")
        remaining = inp.max_position - inp.current_position
        if abs(final_size - remaining) < eps:
            limiting.append(f"剩余仓位{remaining:.0%}")
        if limiting:
            constraints.append("受限于" + "/".join(limiting))

    if constraints:
        parts.append("；".join(constraints))

    return "；".join(parts)
