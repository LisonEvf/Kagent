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


def _snap(*, idx_chg=None, up_ratio=None) -> dict:
    idx = {}
    if idx_chg is not None:
        idx["000001"] = {"chg": idx_chg}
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
    assert exp["expected"].get("STOP_LOSS") == 1


def test_stock_fetch_failure_counts_as_skipped():
    """个股取数失败 → skipped，**不能**当成「没有止损」。这正是静默漏报的形状。"""
    def boom(code):
        raise RuntimeError("取数失败")

    exp = ac.expected_from_snapshot(_snap(), [{"code": "600001", "cost": 10.0}],
                                    stock_fn=boom)
    assert exp["expected"].get("STOP_LOSS") is None
    assert exp["skipped_no_data"] >= 1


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


# ---------------------------------------------------------------- 边界


def test_evaluate_stays_pure():
    """``monitor.evaluate`` 必须保持纯函数：测量逻辑不得溜进它里面。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "kagent" / "live" / "monitor.py").read_text("utf-8")
    assert "alert_coverage" not in text, (
        "evaluate 是纯函数，覆盖率统计必须在调用方做")
