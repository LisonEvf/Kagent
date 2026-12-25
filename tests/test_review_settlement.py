"""复盘结算：用**次日实际走势**检验前一日复盘是否正确。

## 这组测试在保护什么

初版复盘用"档案字段缺不缺"判断历史可信度并打「降级可用」标签。用户指出这是错的：

> 「不可信是因为复盘总结没处理好，降级没有意义，要对比历史复盘和其之后的市场，
> 才知道是复盘错了还是市场变了。」

这条纠正了一个方向性错误：**档案字段再全也可能是一次错误的复盘；
字段有缺，复盘本身照样可能精准。唯一能证明复盘对错的，是它之后市场怎么走。**

所以这里钉死三件事：

1. ``hit`` / ``miss`` / ``changed`` 三者必须分开 —— 把 ``miss`` 当 ``changed``
   会让系统永远不改进（每次错都归咎于市场），把 ``changed`` 当 ``miss``
   会在正常变化时过度自我否定；
2. 准确率**只算 hit/(hit+miss)**，``changed`` 不计入分母（那不是复盘的锅）；
3. 断档必须能补算 —— 收盘时没运行，事后也要补上。
"""

from __future__ import annotations

import pytest

from kagent.live import review_settlement as rs


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_SETTLEMENT_PATH", str(tmp_path / "settle.jsonl"))
    yield


def actual(**kw):
    base = {"as_of": "2026-12-08", "structure": "情绪高潮", "limit_up": 100,
            "up_ratio": 0.90, "amount_yi": 15000}
    base.update(kw)
    return base


def expected(**kw):
    base = {"structure": "情绪高潮", "limit_up": 100, "up_ratio": 0.90,
            "amount_yi": 15000}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 单维度判定


def test_limit_up_within_tolerance_is_hit():
    r = rs.judge_limit_up(100, 120)          # +20% < 40%
    assert r.verdict == "hit"


def test_limit_up_small_deviation_is_miss():
    """偏离但没到换挡量级 → 复盘判断偏了（不是市场变了）。"""
    r = rs.judge_limit_up(100, 145)          # +45%，介于 40% 和 60% 之间
    assert r.verdict == "miss"
    assert "复盘偏差" in r.note


def test_limit_up_big_jump_is_market_changed():
    r = rs.judge_limit_up(100, 180)          # +80% ≥ 60%
    assert r.verdict == "changed"
    assert "大幅偏离" in r.note
    assert "外部驱动未核验" in r.note


def test_limit_up_collapse_is_changed():
    r = rs.judge_limit_up(100, 30)
    assert r.verdict == "changed"


def test_up_ratio_uses_percentage_points():
    assert rs.judge_up_ratio(0.90, 0.95).verdict == "hit"      # +5pct
    assert rs.judge_up_ratio(0.90, 0.70).verdict == "miss"     # -20pct
    assert rs.judge_up_ratio(0.90, 0.55).verdict == "changed"  # -35pct


def test_amount_volume_spike_is_changed():
    assert rs.judge_amount(15000, 16000).verdict == "hit"
    assert rs.judge_amount(15000, 19500).verdict == "miss"
    assert rs.judge_amount(15000, 26000).verdict == "changed"


def test_structure_match_and_mismatch():
    assert rs.judge_structure("情绪高潮", "情绪高潮").verdict == "hit"
    r = rs.judge_structure("混沌", "情绪高潮")
    assert r.verdict == "miss"
    assert "复盘错了" in r.note


def test_missing_data_is_unknown_not_miss():
    """缺数据必须是 unknown —— 不能当成"复盘错了"。"""
    assert rs.judge_limit_up(None, 100).verdict == "unknown"
    assert rs.judge_structure("", "情绪高潮").verdict == "unknown"
    assert rs.judge_amount(None, 15000).verdict == "unknown"


# ---------------------------------------------------------------- 整日结算


def test_all_extend_is_hit():
    s = rs.settle_day("2026-12-07", expected(), actual())
    assert s.verdict == "hit"
    assert "复盘成立" in s.summary


def test_market_changed_is_not_excused_by_magnitude_alone():
    """仅凭幅度大不能免责：changed 保留为待核因，而非“复盘没错”。"""
    s = rs.settle_day("2026-12-07", expected(limit_up=45, up_ratio=0.38),
                      actual(limit_up=91, up_ratio=0.92))
    assert s.verdict == "changed"
    assert s.verdict != "miss"
    assert "外部驱动未核验" in s.summary
    assert "复盘没错" in s.summary      # 明确写“不能据此说复盘没错”


def test_judgement_error_is_miss():
    """结构判错且无换挡级变化 → 复盘错了。"""
    s = rs.settle_day("2026-12-07", expected(structure="混沌"),
                      actual(structure="情绪高潮"))
    assert s.verdict == "miss"
    assert "复盘错了" in s.summary


def test_partly_settlement():
    s = rs.settle_day("2026-12-07", expected(structure="混沌", limit_up=45, up_ratio=0.38),
                      actual(limit_up=91, up_ratio=0.92))
    assert s.verdict == "partly"
    assert "部分偏差" in s.summary


def test_settlement_is_persisted():
    rs.settle_day("2026-12-07", expected(), actual())
    assert "2026-12-07" in rs.settled_days()
    assert rs.latest_settlements()["2026-12-07"]["verdict"] == "hit"


def test_resettle_keeps_latest():
    """同一天重算 → 以最后一条为准（只追加语义）。"""
    rs.settle_day("2026-12-07", expected(), actual())
    rs.settle_day("2026-12-07", expected(structure="混沌"), actual())
    assert rs.latest_settlements()["2026-12-07"]["verdict"] == "miss"


# ---------------------------------------------------------------- 统计


def test_accuracy_counts_changed_in_denominator():
    """严格命中率包含 changed：未核外因的大幅偏离不能从分母消失。"""
    rs.settle_day("2026-12-01", expected(), actual())
    rs.settle_day("2026-12-02", expected(structure="混沌"), actual())
    rs.settle_day("2026-12-03", expected(limit_up=10, up_ratio=0.2),
                  actual(limit_up=120, up_ratio=0.95))
    st = rs.stats()
    assert st["hit"] == 1
    assert st["miss"] == 1
    assert st["changed"] == 1
    assert st["resolved"] == 3
    assert st["accuracy"] == pytest.approx(1 / 3, abs=1e-4)


def test_accuracy_counts_partly_in_denominator():
    """partly 是已判定的部分偏差，不能踢出分母（旧口径 2/7=28.6% → 2/10=20%）。"""
    rs.settle_day("2026-12-01", expected(), actual())
    rs.settle_day("2026-12-02", expected(structure="混沌", limit_up=45, up_ratio=0.38),
                  actual(limit_up=91, up_ratio=0.92))  # partly
    rs.settle_day("2026-12-03", expected(structure="混沌"), actual())             # miss
    rs.settle_day("2026-12-04", expected(limit_up=10, up_ratio=0.2),
                  actual(limit_up=120, up_ratio=0.95))                           # changed
    st = rs.stats()
    assert st["hit"] == 1 and st["partly"] == 1 and st["miss"] == 1
    assert st["changed"] == 1
    assert st["resolved"] == 4
    assert st["accuracy"] == pytest.approx(1 / 4, abs=1e-4)
    assert "changed" in st["accuracy_basis"]


def test_accuracy_none_without_samples():
    assert rs.stats()["accuracy"] is None


def test_by_dim_breakdown():
    rs.settle_day("2026-12-07", expected(), actual())
    st = rs.stats()
    assert st["by_dim"]["structure"]["hit"] == 1
    assert st["by_dim"]["limit_up"]["hit"] == 1


# ---------------------------------------------------------------- 补算


def test_pending_days_finds_unsettled():
    reviews = ["2026-12-01", "2026-12-02"]
    actuals = ["2026-12-02", "2026-12-03"]
    pending = rs.pending_days(reviews, actuals, today="2026-12-09")
    assert pending == ["2026-12-01", "2026-12-02"]


def test_pending_days_skips_settled():
    rs.settle_day("2026-12-01", expected(), actual(as_of="2026-12-02"))
    pending = rs.pending_days(["2026-12-01"], ["2026-12-02"], today="2026-12-09")
    assert pending == []


def test_pending_requires_next_day_actual():
    """次日还没有实际数据 → 不能结算（否则用不存在的走势判对错）。"""
    pending = rs.pending_days(["2026-12-08"], ["2026-12-08"], today="2026-12-09")
    assert pending == []


def test_backfill_settles_missed_days():
    """**过期补上**：收盘时没运行，事后一次性补算。"""
    reviews = [
        {"as_of": "2026-12-01", "structure": "情绪高潮", "limit_up": 100,
         "up_ratio": 0.9, "amount_yi": 15000},
        {"as_of": "2026-12-02", "structure": "混沌", "limit_up": 50,
         "up_ratio": 0.5, "amount_yi": 12000},
    ]
    actuals = {
        "2026-12-02": actual(as_of="2026-12-02"),
        "2026-12-03": actual(as_of="2026-12-03", structure="混沌", limit_up=50,
                             up_ratio=0.5, amount_yi=12000),
    }
    out = rs.backfill(lambda d: actuals.get(d), reviews)
    assert len(out) == 2
    assert {o["as_of"] for o in out} == {"2026-12-01", "2026-12-02"}


def test_backfill_is_idempotent():
    reviews = [{"as_of": "2026-12-01", "structure": "情绪高潮", "limit_up": 100,
                "up_ratio": 0.9, "amount_yi": 15000}]
    actuals = {"2026-12-02": actual(as_of="2026-12-02")}
    first = rs.backfill(lambda d: actuals.get(d), reviews)
    second = rs.backfill(lambda d: actuals.get(d), reviews)
    assert len(first) == 1
    assert second == [], "已结算的日子不能再算一次"


def test_next_calendar_day():
    assert rs._next_calendar_day("2026-12-08") == "2026-12-09"
    assert rs._next_calendar_day("2026-12-31") == "2027-01-01"
    assert rs._next_calendar_day("bad") == ""


def test_next_trading_day_skips_weekend():
    """D15-24：周五复盘 → 下周一实际（原先用日历次日，周末永远取不到数据）。"""
    assert rs._next_trading_day("2026-12-04") == "2026-12-07"
    assert rs._next_trading_day("2026-12-11") == "2026-12-14"
    assert rs._next_trading_day("2026-12-15") == "2026-12-16"


def test_actual_for_rejects_intraday_snapshot():
    """D15-25：盘中/盘前快照不是「次日实际」——只有 savd_at >=15:00 的才认。"""
    from kagent.live import review_source as rsrc

    snap = {"saved_at": "2026-12-08T11:26:00",
            "breadth": {"up_ratio": 0.9, "limit_up": 91},
            "liquidity": {"amount_yi": 9405.6},
            "structure": {"type": "x"}}
    snaps = {"2026-12-08": snap}
    assert rsrc._actual_for("2026-12-08", snapshots=snaps) is None
    snap["saved_at"] = "2026-12-08T15:10:00"
    assert rsrc._actual_for("2026-12-08", snapshots=snaps) is not None
