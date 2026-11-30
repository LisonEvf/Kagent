"""Area 10 §10.3.2：历史相似日回溯测试。"""
from __future__ import annotations

import pytest

from kagent.analysis.similar_days import DayFeatures, find_similar_days


def _make_features(**kw) -> DayFeatures:
    return DayFeatures(**kw)


# ---------- 空 history ----------

def test_empty_history():
    """history 为空时返回空列表。"""
    result = find_similar_days(_make_features(), history=[], top_k=5)
    assert result == []


# ---------- 完美匹配 ----------

def test_perfect_match():
    """查询与某条历史完全相同 → similarity ≈ 1。"""
    feat = _make_features(
        limit_up_count=50, fail_rate=20, advance_decline_ratio=2.0,
        sector_concentration=0.6, volume_ratio=1.5, structure_type="euphoria",
    )
    history = [("2024-01-10", feat, 1.2)]
    results = find_similar_days(feat, history, top_k=5)
    assert len(results) == 1
    assert results[0].similarity == pytest.approx(1.0, abs=1e-3)
    assert results[0].date == "2024-01-10"


# ---------- 完全不同 ----------

def test_completely_different():
    """特征差异极大时相似度较低。"""
    query = _make_features(
        limit_up_count=200, fail_rate=0, advance_decline_ratio=5.0,
        sector_concentration=1.0, volume_ratio=5.0, structure_type="euphoria",
    )
    opposite = _make_features(
        limit_up_count=0, fail_rate=100, advance_decline_ratio=0.0,
        sector_concentration=0.0, volume_ratio=0.0, structure_type="chaos",
    )
    history = [("2024-06-01", opposite, -2.0)]
    results = find_similar_days(query, history, top_k=5)
    assert len(results) == 1
    # 向量几乎正交，相似度应很低
    assert results[0].similarity < 0.3


# ---------- top_k 截断 ----------

def test_top_k_truncation():
    """top_k=2 时只返回前两条。"""
    query = _make_features(limit_up_count=50, structure_type="grouping")
    history = [
        ("2024-01-01", _make_features(limit_up_count=50, structure_type="grouping"), 0.5),
        ("2024-01-02", _make_features(limit_up_count=48, structure_type="grouping"), 0.3),
        ("2024-01-03", _make_features(limit_up_count=10, structure_type="chaos"), -1.0),
        ("2024-01-04", _make_features(limit_up_count=49, structure_type="grouping"), 0.4),
    ]
    results = find_similar_days(query, history, top_k=2)
    assert len(results) == 2
    # 结果应按相似度降序
    assert results[0].similarity >= results[1].similarity


# ---------- key_difference 非空 ----------

def test_key_difference_non_empty():
    """每条结果的 key_difference 应为非空字符串。"""
    query = _make_features(limit_up_count=50, fail_rate=20, structure_type="euphoria")
    history = [
        ("2024-03-01", _make_features(limit_up_count=30, fail_rate=20, structure_type="euphoria"), 0.8),
        ("2024-03-02", _make_features(limit_up_count=50, fail_rate=60, structure_type="reversal"), -0.5),
    ]
    results = find_similar_days(query, history, top_k=5)
    for r in results:
        assert r.key_difference, f"key_difference should not be empty for date={r.date}"


# ---------- query 全零 ----------

def test_query_all_zeros():
    """query 全零时所有相似度为 0。"""
    query = _make_features()  # 默认值中 advance_decline_ratio=1, volume_ratio=1，不是全零
    # 手动构造真正的全零向量
    query_zero = _make_features(advance_decline_ratio=0.0, volume_ratio=0.0)
    history = [
        ("2024-05-01", _make_features(limit_up_count=100, structure_type="euphoria"), 1.0),
    ]
    results = find_similar_days(query_zero, history, top_k=5)
    assert len(results) == 1
    assert results[0].similarity == 0.0
