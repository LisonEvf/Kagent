"""告警覆盖率测量（P2-4）。

## 要解决的问题

「漏报」是主动式 Agent 最致命的失败模式，却是**静默**的：
``monitor.evaluate()`` 里有 11 处 ``continue``，每一处都会把本该发出的告警丢掉，
既不报错也不留痕。复盘里那条「5 条静默漏报路径」，是**人工读代码数出来的**。

这里把它变成系统自己报的数字：``本该报 / 实际报 / 漏在哪一类``。
"""

from __future__ import annotations

import pytest

from kagent.live import alert_coverage as ac


@pytest.fixture(autouse=True)
def _fresh():
    ac.reset()
    yield
    ac.reset()


# ---------------------------------------------------------------- 计数与结论


def test_clean_round_reports_normal_coverage():
    ac.record_round(alerts=[], should=10, did=10)
    s = ac.snapshot()
    assert s["coverage"] == 1.0
    assert s["missing"] == 0
    assert s["verdict"] == "覆盖正常"


def test_missing_alerts_lower_coverage():
    ac.record_round(alerts=[], should=10, did=6)
    s = ac.snapshot()
    assert s["coverage"] == pytest.approx(0.6)
    assert s["missing"] == 4
    assert "严重漏报" in s["verdict"], "覆盖 60% 必须被判为严重"


def test_partial_miss_verdict():
    ac.record_round(alerts=[], should=10, did=8)
    assert "部分漏报" in ac.snapshot()["verdict"]


def test_no_expected_alerts_is_not_a_failure():
    """没有应当告警的事件 → 不能说"漏报"，也不能说"覆盖正常"。"""
    s = ac.snapshot()
    assert s["verdict"] == "未评估"
    ac.record_round(alerts=[], should=0, did=0)
    s = ac.snapshot()
    assert s["verdict"] == "无应当告警的事件（安静）"
    assert s["coverage"] is None, "分母为 0 时覆盖率必须是 None，不是 1.0"


def test_rounds_accumulate():
    ac.record_round(alerts=[], should=5, did=5)
    ac.record_round(alerts=[], should=5, did=0)
    s = ac.snapshot()
    assert s["rounds"] == 2
    assert s["should_alert"] == 10
    assert s["did_alert"] == 5
    assert s["coverage"] == pytest.approx(0.5)


def test_skipped_no_data_is_tracked_separately():
    """数据缺失导致的漏报单列 —— 这是最该被盯的一类。"""
    ac.record_round(alerts=[], should=3, did=3, skipped_no_data=7)
    assert ac.snapshot()["skipped_no_data"] == 7


def test_by_kind_accumulates():
    ac.record_round(alerts=[], should=2, did=2, by_kind={"INDEX_DROP.missing": 1})
    ac.record_round(alerts=[], should=2, did=2, by_kind={"INDEX_DROP.missing": 2})
    assert ac.snapshot()["by_kind"]["INDEX_DROP.missing"] == 3


# ---------------------------------------------------------------- 事后复算


def _snap(*, idx_chg=None, up_ratio=None, idx_shape="dict", valid=True) -> dict:
    """构造快照。

    ``idx_shape="list"`` 是**真实快照**的形状（D15-14：之前 fixture 只用 dict，
    于是线上 indexes 是 list 时对账每轮抛 AttributeError、coverage 恒为 0，
    测试却全绿）。
    """
    if idx_shape == "list":
        idx = [{"code": "000001", "chg": idx_chg}] if idx_chg is not None else []
    else:
        idx = {}
        if idx_chg is not None:
            idx["000001"] = {"chg": idx_chg}
    if valid:
        b = {"n": 5000, "up": 2500, "down": 2500, "flat": 0}
    else:
        b = {}
    if up_ratio is not None:
        b["up_ratio"] = up_ratio
    return {"indexes": idx, "breadth": b}


def test_expected_detects_index_breakdown():
    exp = ac.expected_from_snapshot(_snap(idx_chg=-3.0), [])
    assert exp["expected"].get("INDEX_DROP") == 1


def test_expected_ignores_shallow_drop():
    exp = ac.expected_from_snapshot(_snap(idx_chg=-0.5), [])
    assert exp["expected"].get("INDEX_DROP") is None


def test_missing_index_data_counts_as_skipped():
    """取不到指数 → 必须计入 ``skipped_no_data``，不能当作「没有破位」。"""
    exp = ac.expected_from_snapshot(_snap(), [])
    assert exp["skipped_no_data"] >= 6, "6 个指数都取不到，必须全部计入"


def test_expected_detects_stop_loss():
    snap = _snap()
    holdings = [{"code": "600001", "cost": 10.0}]
    exp = ac.expected_from_snapshot(snap, holdings, stock_fn=lambda c: {"quote": {"close": 9.0}})
    assert exp["expected"].get("HOLDING_STOP") == 1


def test_stock_fetch_failure_counts_as_skipped():
    """个股取数失败 → skipped，**不能**当成「没有止损」。这正是静默漏报的形状。"""
    def boom(code):
        raise RuntimeError("取数失败")

    exp = ac.expected_from_snapshot(_snap(), [{"code": "600001", "cost": 10.0}],
                                    stock_fn=boom)
    assert exp["expected"].get("HOLDING_STOP") is None
    assert exp["skipped_no_data"] >= 1


# ---------------------------------------------------------------- D15-14 回归


def test_expected_handles_real_list_indexes():
    """真实快照的 indexes 是 list[dict]，不是 dict。"""
    exp = ac.expected_from_snapshot(_snap(idx_chg=-3.0, idx_shape="list"), [])
    assert exp["expected"].get("INDEX_DROP") == 1


def test_expected_breadth_kind_matches_monitor():
    """monitor 发的是 BREADTH_COLLAPSE；不能再拿 BREADTH_WEAK 去对账。"""
    exp = ac.expected_from_snapshot(_snap(up_ratio=0.2), [])
    assert exp["expected"].get("BREADTH_COLLAPSE") == 1
    assert ac.expected_from_snapshot(_snap(up_ratio=0.31), [])["expected"].get(
        "BREADTH_COLLAPSE") is None


def test_expected_index_not_counted_when_cross_section_invalid():
    """横截面为空时 monitor 不评指数 → 对账也不能算「本该报」。"""
    exp = ac.expected_from_snapshot(_snap(idx_chg=-3.0, idx_shape="list", valid=False), [])
    assert exp["expected"].get("INDEX_DROP") is None
    assert exp["skipped_no_data"] >= 6


def test_t1_trap_counts_as_holding_stop():
    """当日建仓跌破止损时 monitor 发 T1_TRAP —— 不能算成漏报。"""
    snap = _snap(valid=False)  # 只让持仓部分参与，避免其它 kind 干扰
    holdings = [{"code": "600001", "cost": 10.0}]
    out = ac.reconcile(snap, holdings,
                       alerts=[{"kind": "T1_TRAP", "code": "600001"}],
                       stock_fn=lambda c: {"quote": {"close": 9.0}})
    assert out["by_kind_detail"]["HOLDING_STOP"]["should"] == 1
    assert out["by_kind_detail"]["HOLDING_STOP"]["missing"] == 0


def test_reconcile_on_real_snapshot_shape_runs():
    """6 个指数都是 list 行、宽度有效 —— 不抛异常且有数。"""
    snap = _snap(valid=True)
    snap["indexes"] = [
        {"code": c, "chg": -3.0 if c == "000001" else 0.2}
        for c in ac.INDEX_CODES
    ]
    out = ac.reconcile(snap, [], alerts=[])
    assert out["rounds"] == 1
    assert out["by_kind_detail"]["INDEX_DROP"]["should"] == 1


# ---------------------------------------------------------------- 对账


def test_reconcile_flags_missing_index_alert():
    """指数跌 3% 但 evaluate 没产出 → 必须记成 INDEX_DROP 漏报。"""
    out = ac.reconcile(_snap(idx_chg=-3.0), [], alerts=[])
    assert out["by_kind_detail"]["INDEX_DROP"]["should"] == 1
    assert out["by_kind_detail"]["INDEX_DROP"]["missing"] == 1
    assert out["by_kind"].get("INDEX_DROP.missing") == 1


def test_reconcile_clean_when_alert_present():
    alerts = [{"kind": "INDEX_DROP", "code": "", "title": "上证"}]
    out = ac.reconcile(_snap(idx_chg=-3.0), [], alerts=alerts)
    assert out["by_kind_detail"]["INDEX_DROP"]["missing"] == 0
    assert out["missing"] == 0


def test_reconcile_does_not_panic_on_empty_snap():
    out = ac.reconcile({}, [], alerts=[])
    assert "coverage" in out


def test_reconcile_records_dedup_suppressed():
    out = ac.reconcile(_snap(idx_chg=-3.0), [], alerts=[{"kind": "INDEX_DROP"}],
                       suppressed=2)
    assert out["suppressed_dedup"] == 2
    assert out["missing"] == 0


def test_gap_streak_three_rounds_then_reset():
    for _ in range(3):
        out = ac.record_round(alerts=[], should=1, did=0)
    assert out["gap_streak"] == 3
    out = ac.record_round(alerts=[], should=1, did=1)
    assert out["gap_streak"] == 0


# ---------------------------------------------------------------- 边界


def test_evaluate_stays_pure():
    """``monitor.evaluate`` 必须保持纯函数：测量逻辑不得溜进它里面。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "kagent" / "live" / "monitor.py").read_text("utf-8")
    assert "alert_coverage" not in text, (
        "evaluate 是纯函数，覆盖率统计必须在调用方做")
