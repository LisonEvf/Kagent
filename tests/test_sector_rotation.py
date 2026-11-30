"""Area 9 §9.3.3：板块轮动追踪器测试（≥5项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.sector_rotation import RotationSignal, track_sector_rotation


# ── helpers ──────────────────────────────────────────────────────

def _sector(name: str, change_pct: float) -> dict:
    return {"name": name, "change_pct": change_pct}


# ── tests ────────────────────────────────────────────────────────

class TestTrackSectorRotation:
    """板块轮动追踪器测试套件。"""

    def test_empty_input_returns_zero_signal(self) -> None:
        """空输入返回零值信号。"""
        result = track_sector_rotation([], [])
        assert result.today_leaders == []
        assert result.yesterday_leaders == []
        assert result.new_entries == []
        assert result.exits == []
        assert result.continuity == 0.0
        assert result.rotation_direction == "切换"

    def test_complete_overlap_continuity_one(self) -> None:
        """完全重叠时 continuity=1，方向为收敛。"""
        sectors = [
            _sector("半导体", 3.5),
            _sector("新能源", 2.8),
            _sector("医药", 2.1),
            _sector("消费", 1.5),
            _sector("金融", 1.0),
        ]
        result = track_sector_rotation(sectors, sectors)
        assert result.continuity == 1.0
        assert result.rotation_direction == "收敛"
        assert result.new_entries == []
        assert result.exits == []

    def test_no_overlap_continuity_zero(self) -> None:
        """完全不重叠时 continuity=0，方向为切换。"""
        today = [
            _sector("半导体", 3.5),
            _sector("新能源", 2.8),
            _sector("医药", 2.1),
            _sector("消费", 1.5),
            _sector("金融", 1.0),
        ]
        yesterday = [
            _sector("地产", 3.5),
            _sector("钢铁", 2.8),
            _sector("煤炭", 2.1),
            _sector("有色", 1.5),
            _sector("化工", 1.0),
        ]
        result = track_sector_rotation(today, yesterday)
        assert result.continuity == 0.0
        assert result.rotation_direction == "切换"
        assert len(result.new_entries) == 5
        assert len(result.exits) == 5

    def test_partial_overlap_diffusion(self) -> None:
        """部分重叠（continuity 在 0.2~0.6 之间）为扩散。"""
        today = [
            _sector("半导体", 3.5),
            _sector("新能源", 2.8),
            _sector("医药", 2.1),
            _sector("AI", 1.8),
            _sector("机器人", 1.5),
        ]
        yesterday = [
            _sector("半导体", 3.0),
            _sector("新能源", 2.5),
            _sector("消费", 2.0),
            _sector("金融", 1.5),
            _sector("地产", 1.0),
        ]
        result = track_sector_rotation(today, yesterday)
        # 重叠：半导体、新能源 → 2/5 = 0.4
        assert result.continuity == pytest.approx(0.4)
        assert result.rotation_direction == "扩散"
        assert set(result.new_entries) == {"医药", "AI", "机器人"}
        assert set(result.exits) == {"消费", "金融", "地产"}

    def test_new_entries_and_exits_correct(self) -> None:
        """验证 new_entries 和 exits 的正确性。"""
        today = [
            _sector("A", 5.0),
            _sector("B", 4.0),
            _sector("C", 3.0),
            _sector("D", 2.0),
            _sector("E", 1.0),
        ]
        yesterday = [
            _sector("A", 5.0),
            _sector("B", 4.0),
            _sector("F", 3.0),
            _sector("G", 2.0),
            _sector("H", 1.0),
        ]
        result = track_sector_rotation(today, yesterday)
        assert set(result.new_entries) == {"C", "D", "E"}
        assert set(result.exits) == {"F", "G", "H"}
        assert result.continuity == pytest.approx(0.4)

    def test_top_n_parameter(self) -> None:
        """自定义 top_n 参数生效。"""
        today = [
            _sector("A", 5.0),
            _sector("B", 4.0),
            _sector("C", 3.0),
        ]
        yesterday = [
            _sector("A", 5.0),
            _sector("B", 4.0),
            _sector("D", 3.0),
        ]
        result = track_sector_rotation(today, yesterday, top_n=2)
        assert result.today_leaders == ["A", "B"]
        assert result.yesterday_leaders == ["A", "B"]
        assert result.continuity == 1.0
        assert result.rotation_direction == "收敛"

    def test_only_today_has_data(self) -> None:
        """只有今日数据时，所有今日 leader 都是 new_entries。"""
        today = [
            _sector("半导体", 3.5),
            _sector("新能源", 2.8),
        ]
        result = track_sector_rotation(today, [])
        assert result.today_leaders == ["半导体", "新能源"]
        assert result.yesterday_leaders == []
        assert result.new_entries == ["半导体", "新能源"]
        assert result.exits == []
        assert result.continuity == 0.0
        assert result.rotation_direction == "切换"

    def test_ranking_order_by_change_pct(self) -> None:
        """leader 按 change_pct 降序排列。"""
        today = [
            _sector("低", 1.0),
            _sector("高", 5.0),
            _sector("中", 3.0),
        ]
        result = track_sector_rotation(today, [], top_n=3)
        assert result.today_leaders == ["高", "中", "低"]
