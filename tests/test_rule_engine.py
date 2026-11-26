"""C2 RuleEngine v2 测试：结构判定 + 置信度 / 缺输入。

覆盖 plan C2 验收：
- 每种结构至少 1 正 1 反用例（断言 verdict 命中/未命中）；
- ``confidence`` 落在 [0,1]；
- 缺输入（涨停池/板块统计为空）时置信度下降。
"""

from __future__ import annotations

import pytest

from kagent.contracts.market import MarketSnapshot, SectorStats
from kagent.rules.engine import RuleEngine


def _snap(**kw) -> MarketSnapshot:
    base = dict(
        as_of="2026-11-25 15:00",
        limit_up=0, limit_down=0, fail_limit=0,
        advance_count=0, decline_count=0,
        large_cap_change=0.0, small_cap_change=0.0, large_small_diff=0.0,
        limit_up_st=0, limit_up_ex_st=0,
        sector_stats=[], top_sectors=[],
    )
    base.update(kw)
    return MarketSnapshot(**base)


# 各结构“命中”样本（正例）
POS = {
    "reversal": lambda: _snap(limit_up=30, limit_down=3, fail_limit=30, advance_count=4000),
    "euphoria": lambda: _snap(limit_up=90, limit_down=3, fail_limit=10,
                              advance_count=4000, large_small_diff=0.2),
    "trend_continuation": lambda: _snap(limit_up=62, limit_down=4, fail_limit=6,
                                        advance_count=3600, decline_count=1200,
                                        large_cap_change=0.5, small_cap_change=0.8,
                                        large_small_diff=0.3),
    "grouping": lambda: _snap(limit_up=30, limit_down=3, fail_limit=2,
                              advance_count=4000, top_sector_limit_up=10),
    "speculation": lambda: _snap(limit_up=30, limit_down=3, fail_limit=2,
                                 advance_count=4000, top_sector_limit_up=3),
    "chaos": lambda: _snap(limit_up=20, limit_down=2, fail_limit=6, advance_count=4000),
    "range_bound": lambda: _snap(limit_up=10, limit_down=3, fail_limit=1, advance_count=2000),
}


def _eval(snap, max_boards=0, top_sector_limit_up=0):
    return RuleEngine().evaluate_structure(snap, max_boards=max_boards, top_sector_limit_up=top_sector_limit_up)


ALL_STRUCTURES = ["reversal", "euphoria", "trend_continuation", "grouping",
                  "speculation", "chaos", "range_bound"]


@pytest.mark.parametrize("structure", ALL_STRUCTURES)
def test_positive_case_hits_structure(structure):
    """正例：该结构为唯一命中（优先级最高）。"""
    result = _eval(*(_pos_args(structure)))
    assert result.structure_type == structure, f"{structure} 正例未命中"


def _pos_args(structure):
    """构造正例样本及所需的 max_boards / top_sector_limit_up。"""
    snap = POS[structure]()
    if structure == "euphoria":
        return snap, 6, 0
    if structure == "grouping":
        return snap, 0, 10
    if structure == "speculation":
        return snap, 4, 3
    return snap, 0, 0


@pytest.mark.parametrize("structure", ALL_STRUCTURES)
def test_negative_case_avoids_structure(structure):
    """反例：样本明显属于另一结构，断言 verdict 不是该结构。

    主线结构（普涨/抱团/妖股）用“反转日”作反例；防御/低量结构（撤退/情绪高潮/
    混沌/震荡）用“强势普涨日”作反例——两者 verdict 互不相同。
    """
    puzhang = _snap(limit_up=62, limit_down=4, fail_limit=6, advance_count=3600,
                    decline_count=1200, large_cap_change=0.5, small_cap_change=0.8,
                    large_small_diff=0.3)          # → trend_continuation
    reversal = _snap(limit_up=30, limit_down=3, fail_limit=30, advance_count=4000)  # → reversal
    neg = puzhang if structure in ("reversal", "euphoria", "chaos", "range_bound") else reversal
    result = _eval(neg)
    assert result.structure_type != structure, f"{structure} 反例被误命中"


@pytest.mark.parametrize("structure", ALL_STRUCTURES)
def test_confidence_in_unit_interval(structure):
    """置信度落在 [0,1]。"""
    snap, max_boards, top_sec = _pos_args(structure)
    result = _eval(snap, max_boards, top_sec)
    assert 0.0 <= result.confidence <= 1.0, f"{structure} confidence={result.confidence} 越界"


def test_confidence_drops_when_sector_data_missing():
    """缺板块统计 → 置信度下降（同一普涨日，有/无 sector_stats）。"""
    puzhang_full = _snap(limit_up=62, limit_down=4, fail_limit=6,
                         advance_count=3600, decline_count=1200,
                         large_cap_change=0.5, small_cap_change=0.8, large_small_diff=0.3,
                         sector_stats=[SectorStats(board_symbol="881319", board_name="半导体")])
    puzhang_empty = _snap(limit_up=62, limit_down=4, fail_limit=6,
                          advance_count=3600, decline_count=1200,
                          large_cap_change=0.5, small_cap_change=0.8, large_small_diff=0.3,
                          sector_stats=[])

    full = _eval(puzhang_full)
    empty = _eval(puzhang_empty)

    assert full.structure_type == "trend_continuation"
    assert empty.structure_type == "trend_continuation"  # 普涨不依赖板块数据，仍命中
    assert "sector_concentration" in empty.missing_inputs
    assert full.missing_inputs == []
    assert full.confidence > empty.confidence  # 缺输入时置信度下降
    assert 0.0 <= empty.confidence <= 1.0


def test_confidence_drops_when_limit_pool_missing():
    """无涨停池数据 → 置信度下降。"""
    with_pool = _snap(limit_up=10, limit_down=3, fail_limit=1, advance_count=2000,
                      sector_stats=[SectorStats(board_symbol="881319", board_name="半导体")])
    without_pool = _snap(limit_up=0, limit_down=0, fail_limit=0, advance_count=2000,
                         limit_up_st=0, limit_up_ex_st=0,
                         sector_stats=[SectorStats(board_symbol="881319", board_name="半导体")])

    full = _eval(with_pool)
    empty = _eval(without_pool)

    assert "limit_up_pool" in empty.missing_inputs
    assert full.confidence > empty.confidence
    assert 0.0 <= empty.confidence <= 1.0


def test_reasoning_chain_non_empty():
    """每种结构至少一条推理链（C2.2 一个 hit = 一步）。"""
    for structure in ALL_STRUCTURES:
        snap, max_boards, top_sec = _pos_args(structure)
        result = _eval(snap, max_boards, top_sec)
        assert result.reasoning_chain, f"{structure} 推理链为空"
        assert result.rule_hits, f"{structure} 命中为空"


def test_missing_inputs_default_empty_when_data_present():
    """数据齐全时 missing_inputs 为空（不误报）。"""
    snap = _snap(limit_up=62, limit_down=4, fail_limit=6, advance_count=3600,
                 large_cap_change=0.5, small_cap_change=0.8, large_small_diff=0.3,
                 sector_stats=[SectorStats(board_symbol="881319", board_name="半导体")])
    result = _eval(snap)
    assert result.missing_inputs == []
