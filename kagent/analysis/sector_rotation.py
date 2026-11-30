"""Area 9 §9.3.3：板块轮动追踪器。

比较今日 vs 昨日板块排名变化，量化轮动节奏。
纯规则，不调用 LLM。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class RotationSignal(BaseModel):
    today_leaders: list[str] = Field(default_factory=list)      # 今日领涨板块(top5)
    yesterday_leaders: list[str] = Field(default_factory=list)  # 昨日领涨板块(top5)
    new_entries: list[str] = Field(default_factory=list)        # 新进入领涨
    exits: list[str] = Field(default_factory=list)              # 退出领涨
    continuity: float = 0.0             # 领涨连续性（0-1，重叠比例）
    rotation_direction: str = "切换"    # "扩散"/"收敛"/"切换"


def track_sector_rotation(
    today_stats: list[dict],
    yesterday_stats: list[dict],
    top_n: int = 5,
) -> RotationSignal:
    """比较今日与昨日板块排名变化，量化轮动节奏。

    输入：板块统计列表，每项含 name(str) + change_pct(float)。

    逻辑：
    1. 按 change_pct 降序取 top_n 作为 leaders
    2. new_entries = today_leaders - yesterday_leaders
    3. exits = yesterday_leaders - today_leaders
    4. continuity = len(today ∩ yesterday) / top_n
    5. rotation_direction:
       - continuity ≥ 0.6 → "收敛"（主线确认）
       - continuity ≤ 0.2 → "切换"（大幅轮换）
       - 其余 → "扩散"（温和轮动）
    6. 空输入返回零值信号
    """
    # 空输入防护
    if not today_stats and not yesterday_stats:
        return RotationSignal()

    def _top_leaders(stats: list[dict], n: int) -> list[str]:
        """按 change_pct 降序取前 n 个板块名称。"""
        sorted_stats = sorted(stats, key=lambda x: x.get("change_pct", 0.0), reverse=True)
        return [s["name"] for s in sorted_stats[:n] if "name" in s]

    today_leaders = _top_leaders(today_stats, top_n)
    yesterday_leaders = _top_leaders(yesterday_stats, top_n)

    today_set = set(today_leaders)
    yesterday_set = set(yesterday_leaders)

    new_entries = [name for name in today_leaders if name not in yesterday_set]
    exits = [name for name in yesterday_leaders if name not in today_set]

    overlap = len(today_set & yesterday_set)
    # continuity 基于 top_n 计算，但如果实际 leaders 不足 top_n，用实际数量
    denominator = min(top_n, max(len(today_leaders), len(yesterday_leaders))) if (today_leaders or yesterday_leaders) else 1
    continuity = overlap / denominator if denominator > 0 else 0.0

    # 确定轮动方向
    if continuity >= 0.6:
        rotation_direction = "收敛"
    elif continuity <= 0.2:
        rotation_direction = "切换"
    else:
        rotation_direction = "扩散"

    return RotationSignal(
        today_leaders=today_leaders,
        yesterday_leaders=yesterday_leaders,
        new_entries=new_entries,
        exits=exits,
        continuity=continuity,
        rotation_direction=rotation_direction,
    )
