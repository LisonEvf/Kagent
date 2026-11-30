"""Area 8 §8.3.1：板块梯队排序引擎测试（≥8项）。"""
from __future__ import annotations

import pytest

from kagent.analysis.echelon import EchelonRank, rank_sector_echelon


# ── helpers ──────────────────────────────────────────────────────

def _member(
    code: str,
    *,
    name: str = "",
    change_pct: float = 0.0,
    limit_up: bool = False,
    board_count: int = 0,
    first_limit_time: str = "",
    seal_amount: float = 0.0,
    float_shares: float = 0.0,
) -> dict:
    return {
        "code": code,
        "name": name,
        "change_pct": change_pct,
        "limit_up": limit_up,
        "board_count": board_count,
        "first_limit_time": first_limit_time,
        "seal_amount": seal_amount,
        "float_shares": float_shares,
    }


# ── tests ────────────────────────────────────────────────────────

class TestEchelonEmpty:
    """T1: 空 members 返回空列表。"""

    def test_empty_members(self):
        result = rank_sector_echelon("半导体", [])
        assert result == []


class TestEchelonSingleLeader:
    """T2: 单只涨停股 → leader。"""

    def test_single_limit_up_is_leader(self):
        members = [_member("SH600001", name="龙头A", limit_up=True,
                           board_count=3, first_limit_time="09:31",
                           seal_amount=5000, float_shares=100000)]
        result = rank_sector_echelon("芯片", members)
        assert len(result) == 1
        assert result[0].echelon == "leader"
        assert result[0].code == "SH600001"
        assert result[0].board_count == 3


class TestEchelonNoLimitUp:
    """T3: 无涨停股，只有涨幅>5%的 follower。"""

    def test_no_limit_up_only_followers(self):
        members = [
            _member("SZ000001", change_pct=7.5),
            _member("SZ000002", change_pct=6.0),
            _member("SZ000003", change_pct=3.0),  # ≤5%，不入选
        ]
        result = rank_sector_echelon("新能源", members)
        assert all(r.echelon == "follower" for r in result)
        assert len(result) == 2  # 只有2只涨幅>5%
        # 按涨幅降序
        codes = [r.code for r in result]
        assert codes == ["SZ000001", "SZ000002"]


class TestEchelonMultiSameBoardCount:
    """T4: 多只同连板 → 最早封板+最强封单的为 leader。"""

    def test_same_board_count_pick_earliest_seal(self):
        members = [
            _member("A", limit_up=True, board_count=3,
                    first_limit_time="09:35", seal_amount=3000, float_shares=100000),
            _member("B", limit_up=True, board_count=3,
                    first_limit_time="09:31", seal_amount=2000, float_shares=100000),
            _member("C", limit_up=True, board_count=3,
                    first_limit_time="09:31", seal_amount=5000, float_shares=100000),
        ]
        result = rank_sector_echelon("AI", members)
        # B和C同为09:31，C封单更强 → C是leader
        assert result[0].echelon == "leader"
        assert result[0].code == "C"


class TestEchelonVanguardByBoardCount:
    """T5: vanguard 判定 — 连板 ≥ leader-1。"""

    def test_vanguard_by_board_count(self):
        # 需要≥4只剩余涨停股，使 S 不在首封前3中
        members = [
            _member("L", limit_up=True, board_count=5,
                    first_limit_time="09:30", seal_amount=8000, float_shares=100000),
            _member("V", limit_up=True, board_count=4,  # 5-1=4 → vanguard
                    first_limit_time="09:45", seal_amount=3000, float_shares=100000),
            _member("E1", limit_up=True, board_count=1,  # 首封早 → vanguard(top3)
                    first_limit_time="09:32", seal_amount=500, float_shares=100000),
            _member("E2", limit_up=True, board_count=1,  # 首封早 → vanguard(top3)
                    first_limit_time="09:33", seal_amount=500, float_shares=100000),
            _member("E3", limit_up=True, board_count=1,  # 首封早 → vanguard(top3)
                    first_limit_time="09:34", seal_amount=500, float_shares=100000),
            _member("S", limit_up=True, board_count=2,  # <4 且首封晚 → second_tier
                    first_limit_time="14:00", seal_amount=1000, float_shares=100000),
        ]
        result = rank_sector_echelon("机器人", members)
        echelons = {r.code: r.echelon for r in result}
        assert echelons["L"] == "leader"
        assert echelons["V"] == "vanguard"
        assert echelons["S"] == "second_tier"


class TestEchelonVanguardByEarlySeal:
    """T6: vanguard 判定 — 同日首封前3。"""

    def test_vanguard_by_early_seal_time(self):
        members = [
            _member("L", limit_up=True, board_count=5,
                    first_limit_time="09:30", seal_amount=9000, float_shares=100000),
            # 以下连板都远低于 leader（5-1=4），但首封时间早
            _member("E1", limit_up=True, board_count=1,
                    first_limit_time="09:32", seal_amount=500, float_shares=100000),
            _member("E2", limit_up=True, board_count=1,
                    first_limit_time="09:33", seal_amount=500, float_shares=100000),
            _member("E3", limit_up=True, board_count=1,
                    first_limit_time="09:34", seal_amount=500, float_shares=100000),
            _member("Late", limit_up=True, board_count=1,
                    first_limit_time="14:00", seal_amount=500, float_shares=100000),
        ]
        result = rank_sector_echelon("消费", members)
        echelons = {r.code: r.echelon for r in result}
        assert echelons["L"] == "leader"
        assert echelons["E1"] == "vanguard"
        assert echelons["E2"] == "vanguard"
        assert echelons["E3"] == "vanguard"
        assert echelons["Late"] == "second_tier"


class TestEchelonFollowerMixed:
    """T7: 混合场景 — 涨停+follower 共存，排序正确。"""

    def test_mixed_echelon_ordering(self):
        members = [
            _member("L", limit_up=True, board_count=4,
                    first_limit_time="09:30", seal_amount=8000, float_shares=100000),
            _member("V", limit_up=True, board_count=3,
                    first_limit_time="09:40", seal_amount=4000, float_shares=100000),
            _member("F1", change_pct=8.0),
            _member("F2", change_pct=6.5),
        ]
        result = rank_sector_echelon("医药", members)
        echelons = [r.echelon for r in result]
        # leader → vanguard → follower(s)
        assert echelons[0] == "leader"
        assert echelons[1] == "vanguard"
        assert set(echelons[2:]) == {"follower"}
        # follower 按涨幅降序
        follower_codes = [r.code for r in result if r.echelon == "follower"]
        assert follower_codes == ["F1", "F2"]


class TestEchelonSealStrengthCalculation:
    """T8: 封单强度计算正确且钳制到 [0,1]。"""

    def test_seal_strength_normal(self):
        members = [_member("X", limit_up=True, board_count=1,
                           first_limit_time="09:31",
                           seal_amount=50000, float_shares=100000)]
        result = rank_sector_echelon("测试", members)
        assert abs(result[0].seal_strength - 0.5) < 1e-9

    def test_seal_strength_clamped_to_one(self):
        members = [_member("Y", limit_up=True, board_count=1,
                           first_limit_time="09:31",
                           seal_amount=200000, float_shares=100000)]
        result = rank_sector_echelon("测试", members)
        assert result[0].seal_strength == 1.0

    def test_seal_strength_zero_shares(self):
        members = [_member("Z", limit_up=True, board_count=1,
                           first_limit_time="09:31",
                           seal_amount=5000, float_shares=0)]
        result = rank_sector_echelon("测试", members)
        assert result[0].seal_strength == 0.0


class TestEchelonSectorField:
    """T9: sector 字段正确填充。"""

    def test_sector_propagated(self):
        members = [_member("A", limit_up=True, board_count=2,
                           first_limit_time="09:31",
                           seal_amount=1000, float_shares=50000)]
        result = rank_sector_echelon("光伏", members)
        assert result[0].sector == "光伏"


class TestEchelonAllBelowFivePct:
    """T10: 无涨停 + 所有涨幅≤5% → 空结果。"""

    def test_all_below_threshold(self):
        members = [
            _member("A", change_pct=4.9),
            _member("B", change_pct=2.0),
        ]
        result = rank_sector_echelon("冷门", members)
        assert result == []
