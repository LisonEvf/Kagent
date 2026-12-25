"""Area 1：真实数据影子运行（labeler 标签 + live_runner 驱动 + LiveReport 指标）。

覆盖：
- 无穿越：标签函数断言只消费 ≥ decision_point_ts 的 bar（§1.3.2 硬约束）。
- 标签正确性：结构 match/mismatch、诱多/诱空 real/false、做 T win/loss（控制序列）。
- 边界：无后续 bar / 结构方向不明 → unknown，不崩。
- Bars 构造：kline / 分时 fixture 条 → Bar。
- 真实运行：5 日无未捕获异常、每交易日有 ground-truth 标签、指标非空。
"""

from __future__ import annotations

import os

import pytest

from shadow_run.labeler import (
    Bar,
    _assert_no_lookahead,
    bars_from_intraday,
    bars_from_kline,
    label_intraday_trap,
    label_structure,
    label_t_trade,
)
from shadow_run.live_runner import run_live, run_live_report
from shadow_run.scenarios import TRADE_DATES


# ───────────── 无穿越（§1.3.2 硬约束）───────────────

def test_assert_no_lookahead_passes_for_future_bars():
    """后续 bar 均晚于决策点 → 不抛。"""
    bars = [Bar("2026-11-21", 1, 1, 1, 1), Bar("2026-11-22", 1, 1, 1, 1)]
    _assert_no_lookahead("2026-11-20", bars)  # 不应抛


def test_assert_no_lookahead_raises_for_past_bar():
    """出现早于决策点的 bar → AssertionError。"""
    bars = [Bar("2026-11-19", 1, 1, 1, 1), Bar("2026-11-21", 1, 1, 1, 1)]
    with pytest.raises(AssertionError, match="穿越"):
        _assert_no_lookahead("2026-11-20", bars)


def test_label_structure_no_lookahead_raises():
    """label_structure 消费过去 bar → 断言触发。"""
    bars = [Bar("2026-11-19", 13.0, 13.0, 13.0, 13.0)]
    with pytest.raises(AssertionError):
        label_structure("2026-11-20", "reversal", bars, reference_close=13.12)


def test_label_intraday_trap_no_lookahead_raises():
    bars = [Bar("2026-11-19", 13.0, 13.0, 13.0, 13.0)]
    with pytest.raises(AssertionError):
        label_intraday_trap("SZ000001", "2026-11-20", "bull", 13.0, bars)


def test_label_t_trade_no_lookahead_raises():
    bars = [Bar("2026-11-19", 13.0, 13.0, 13.0, 13.0)]
    with pytest.raises(AssertionError):
        label_t_trade("SZ000001", "2026-11-20", "long", bars)


# ───────────── 结构判定标签 ────────────────

def test_label_structure_match_when_direction_agrees():
    """reversal（看空）+ 次日下跌 → match。"""
    bars = [Bar("2026-11-21", 13.20, 13.20, 13.10, 13.10)]
    label = label_structure("2026-11-20", "reversal", bars, reference_close=13.20)
    assert label.label == "match"
    assert label.no_lookahead is True


def test_label_structure_mismatch_when_direction_disagrees():
    """reversal（看空）+ 次日上涨 → mismatch。"""
    bars = [Bar("2026-11-21", 13.00, 13.00, 13.10, 13.10)]
    label = label_structure("2026-11-20", "reversal", bars, reference_close=13.00)
    assert label.label == "mismatch"


def test_label_structure_euphoria_up():
    """euphoria（看多）+ 次日上涨 → match。"""
    bars = [Bar("2026-11-21", 10.00, 10.00, 10.10, 10.10)]
    label = label_structure("2026-11-20", "euphoria", bars, reference_close=10.00)
    assert label.label == "match"


def test_label_structure_unknown_when_direction_undefined():
    """speculation（方向不明）→ unknown。"""
    bars = [Bar("2026-11-21", 10.00, 10.00, 10.10, 10.10)]
    label = label_structure("2026-11-20", "speculation", bars, reference_close=10.00)
    assert label.label == "unknown"


def test_label_structure_no_bars_unknown():
    """无后续 bar → unknown。"""
    label = label_structure("2026-11-20", "reversal", [], reference_close=13.0)
    assert label.label == "unknown"


# ───────────── 诱多/诱空标签 ────────────────

def test_label_bull_trap_real_when_price_falls_back():
    """诱多：突破后收盘跌回关键位下方 → real。"""
    bars = [Bar("2026-11-21", 13.2, 13.2, 12.8, 12.8)]
    label = label_intraday_trap("SZ000001", "2026-11-20", "bull", 13.0, bars)
    assert label.label == "real"


def test_label_bull_trap_false_when_price_stays_above():
    """诱多：突破后收盘仍高于关键位 → false。"""
    bars = [Bar("2026-11-21", 13.2, 13.2, 13.1, 13.1)]
    label = label_intraday_trap("SZ000001", "2026-11-20", "bull", 13.0, bars)
    assert label.label == "false"


def test_label_bear_trap_real_when_price_recovers():
    """诱空：跌破后收盘升回关键位上方 → real。"""
    bars = [Bar("2026-11-21", 12.8, 12.8, 12.7, 13.1)]
    label = label_intraday_trap("SZ000001", "2026-11-20", "bear", 13.0, bars)
    assert label.label == "real"


# ───────────── 做 T 标签 ────────────────

def test_label_t_trade_long_win():
    """做多建议 + 后续上涨 → win。"""
    bars = [Bar("2026-11-21", 13.0, 13.0, 13.0, 13.0), Bar("2026-11-22", 13.05, 13.05, 13.05, 13.10)]
    label = label_t_trade("SZ000001", "2026-11-20", "long", bars)
    assert label.label == "win"


def test_label_t_trade_long_loss():
    """做多建议 + 后续下跌 → loss。"""
    bars = [Bar("2026-11-21", 13.0, 13.0, 13.0, 13.0), Bar("2026-11-22", 12.95, 12.95, 12.95, 12.90)]
    label = label_t_trade("SZ000001", "2026-11-20", "long", bars)
    assert label.label == "loss"


def test_label_t_trade_short_win():
    """做空建议 + 后续下跌 → win。"""
    bars = [Bar("2026-11-21", 13.0, 13.0, 13.0, 13.0), Bar("2026-11-22", 12.95, 12.95, 12.95, 12.90)]
    label = label_t_trade("SZ000001", "2026-11-20", "short", bars)
    assert label.label == "win"


# ───────────── Bars 构造 ────────────────

def test_bars_from_kline_sorted_ascending():
    """kline fixture 条 → Bar（按 datetime 升序）。"""
    raw = [
        {"datetime": "2026-11-20 15:00:00", "open": 13.1, "high": 13.3, "low": 13.0, "close": 13.12, "vol": 1000},
        {"datetime": "2026-11-23 15:00:00", "open": 13.1, "high": 13.5, "low": 12.8, "close": 13.15, "vol": 1100},
    ]
    bars = bars_from_kline(raw)
    assert [b.ts for b in bars] == ["2026-11-20", "2026-11-23"]
    assert bars[0].close == 13.12


def test_bars_from_intraday_joins_date_and_time():
    """分时 fixture 条 → Bar（date + time 拼接）。"""
    raw = [
        {"time": "09:31:00", "price": 13.10, "vol": 10},
        {"time": "09:32:00", "price": 13.12, "vol": 20},
    ]
    bars = bars_from_intraday(raw, "2026-11-20")
    assert bars[0].ts == "2026-11-20 09:31:00"
    assert bars[1].ts == "2026-11-20 09:32:00"


# ───────────── 真实运行（5 日）───────────────

@pytest.mark.slow
def test_run_live_no_uncaught_exceptions():
    """5 个交易日真实驱动 orchestrator，无未捕获异常。"""
    days = run_live(TRADE_DATES)
    assert [d.date for d in days] == TRADE_DATES
    assert all(d.ok for d in days)


@pytest.mark.slow
def test_run_live_produces_structure_labels():
    """每个有收盘基准的交易日产生结构标签（非剧本）。"""
    days = run_live(TRADE_DATES)
    labeled = [d for d in days if d.labels and d.labels.structure]
    assert len(labeled) >= 3  # 20/23/24 有收盘基准


@pytest.mark.slow
def test_run_live_report_metrics_nonempty():
    """LiveReport 四类命中率 + per-rule 统计非空。"""
    report = run_live_report(TRADE_DATES)
    summary = report.to_dict()["summary"]
    assert "structure_accuracy" in summary
    assert "falsify_hit_rate" in summary
    assert "false_positive_rate" in summary
    assert "false_negative_rate" in summary
    assert "t_trade_win_rate" in summary
    assert "per_rule_stats" in summary
    assert summary["per_rule_stats"]  # 至少一条


@pytest.mark.slow
def test_run_live_report_no_uncaught_exceptions():
    """LiveReport.no_uncaught_exceptions 为真。"""
    report = run_live_report(TRADE_DATES)
    assert report.no_uncaught_exceptions is True


@pytest.mark.slow
def test_run_live_report_structure_accuracy_range():
    """结构准确率 ∈ [0, 1]。"""
    report = run_live_report(TRADE_DATES)
    assert 0.0 <= report.structure_accuracy <= 1.0


@pytest.mark.slow
def test_run_live_report_confusion_consistent():
    """混淆矩阵行和 = 有标签日数。"""
    report = run_live_report(TRADE_DATES)
    c = report._falsify_confusion()
    labeled = sum(
        1 for d in report.days
        if d.labels and d.labels.structure
        and d.labels.structure.label in ("match", "mismatch")
    )
    assert c["tp"] + c["fp"] + c["fn"] + c["tn"] == labeled


# ───────────── 边界日不崩 ────────────────

def test_run_live_single_day_no_crash():
    """单日运行不崩（含无收盘基准日）。"""
    days = run_live(["2026-11-21"])  # 周末无收盘基准
    assert len(days) == 1
    assert days[0].ok


def test_run_live_empty_dates_returns_empty():
    """空日期列表 → 空结果。"""
    days = run_live([])
    assert days == []


# ───────────── 穿越防护回归（pre-date bar 被过滤）───────────────

def test_label_functions_raise_when_predate_bars_leak_in():
    """回归：把含决策日之前 bar 的完整序列直接喂标签器 → 断言触发。

    保护 live_runner 不再把全量 proxy_bars（含历史）直接传入标签函数。
    """
    bars = [Bar("2026-09-28", 10, 10, 10, 10), Bar("2026-11-21", 13, 13, 13, 13.1)]
    with pytest.raises(AssertionError):
        label_t_trade("SZ000001", "2026-11-20", "long", bars)


def test_after_filter_excludes_predate_bars_for_labels():
    """回归：runner 的 after 过滤排除决策日之前 bar，标签器不再穿越。"""
    from shadow_run.labeler import _parse_ts, label_intraday_trap, label_t_trade

    proxy = [
        Bar("2026-09-28", 10, 10, 10, 10),
        Bar("2026-11-19", 13, 13, 13, 13),
        Bar("2026-11-20", 13.0, 13.0, 13.0, 13.0),
        Bar("2026-11-21", 13.05, 13.05, 13.05, 13.1),
    ]
    date = "2026-11-20"
    after = [b for b in proxy if _parse_ts(b.ts) >= _parse_ts(date)]
    # 过滤后最早为决策日 → 标签器不穿越
    trap = label_intraday_trap("SZ000001", date, "bull", 13.0, after)
    t = label_t_trade("SZ000001", date, "long", after)
    assert trap.no_lookahead is True
    assert t.no_lookahead is True


def test_live_day_with_simulated_trap_no_lookahead_error():
    """回归：run_live_day 在有 simulated trap 时不抛穿越异常。"""
    from kagent.data.adapter import DataAdapter
    from shadow_run.live_runner import run_live_day

    adapter = DataAdapter(fixture_dir=os.path.join(os.path.dirname(__file__), "..", "data", "fixtures"))
    try:
        raw = adapter._read_fixture_stock("SZ000001")
        from shadow_run.labeler import bars_from_kline
        proxy = bars_from_kline(raw.get("kline", []))
        res = run_live_day(adapter, "2026-11-20", holdings=None, proxy_bars=proxy)
        # 即便无 trap 触发，也必须无穿越错误；且 after 过滤已排除历史 bar
        assert res.ok
        if res.labels:
            for t in res.labels.traps:
                assert t.no_lookahead is True
            for tt in res.labels.t_trades:
                assert tt.no_lookahead is True
    finally:
        adapter.close()


# ───────────── ShadowReport 聚合属性（plan §1.3.3）───────────────

@pytest.mark.slow
def test_shadowreport_live_has_all_metrics():
    """ShadowReport(mode='live') 附带 plan §1.3.3 四类命中率 + per-rule。"""
    from shadow_run.runner import run_shadow

    report = run_shadow(TRADE_DATES, mode="live")
    summary = report.to_dict()["summary"]
    for key in (
        "structure_accuracy",
        "falsify_hit_rate",
        "false_positive_rate",
        "false_negative_rate",
        "t_trade_win_rate",
        "per_rule_stats",
    ):
        assert key in summary, f"缺失指标 {key}"
    assert summary["per_rule_stats"]  # 至少一条 per-rule


@pytest.mark.slow
def test_shadowreport_live_no_uncaught_exceptions():
    """ShadowReport(mode='live') 无未捕获异常。"""
    from shadow_run.runner import run_shadow

    report = run_shadow(TRADE_DATES, mode="live")
    assert report.no_uncaught_exceptions is True


@pytest.mark.slow
def test_shadowreport_metrics_consistent_with_report():
    """ShadowReport 指标与逐日结果口径一致。"""
    from shadow_run.runner import run_shadow

    report = run_shadow(TRADE_DATES, mode="live")
    c = report._falsify_confusion()
    labeled = sum(
        1 for d in report.days
        if d.labels and d.labels.structure
        and d.labels.structure.label in ("match", "mismatch")
    )
    assert c["tp"] + c["fp"] + c["fn"] + c["tn"] == labeled
    assert 0.0 <= report.structure_accuracy <= 1.0
