"""RSI 反馈闭环（Phase 0 验收：契约校验 + 只追加 + 结果回填幂等 + 全链路）。

全部离线：QuoteProvider 用 :class:`StaticQuoteProvider` 返回合成收益，
LLM 走模板降级（不传 llm_provider）。覆盖 DoD：

- 契约必填缺失 → ValidationError
- 反馈记录只追加、outcome 按 code 增量回填、状态不可回退
- OutcomeTracker 按 T+N 回填、方向由数据判定、幂等
- 端到端：写入 → 回填 → 验证 → 统计口径正确
"""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from kagent.rsi import (
    AnalysisRecord,
    FeedbackStore,
    InMemoryFeedbackStore,
    JSONFileFeedbackStore,
    FeedbackWriter,
    OutcomeTracker,
    TargetPrediction,
    TargetReturn,
    build_store,
    next_feedback_id,
    reset_counters,
)


# ─────────────── 合成行情源 ───────────────
class StaticQuoteProvider:
    """按 code 返回固定收益（测试用 QuoteProvider）。"""

    def __init__(self, returns: dict[str, float], benchmarks: dict[str, float] | None = None):
        self.returns = returns
        self.benchmarks = benchmarks or {}

    def get_target_return(self, code, from_date, to_date):
        return TargetReturn(
            return_pct=self.returns.get(code, 0.0),
            benchmark_return_pct=self.benchmarks.get(code),
        )


DATE = "2026-11-25"


def _make_writer(store: FeedbackStore) -> FeedbackWriter:
    reset_counters()
    return FeedbackWriter(store)


# ─────────────── 契约校验 ───────────────

def test_analysis_record_requires_core_fields():
    # 缺 core_logic 应失败
    with pytest.raises(ValidationError):
        AnalysisRecord(id="RSI-1", analysis_type="market_analysis")
    # 缺 analysis_type 应失败
    with pytest.raises(ValidationError):
        AnalysisRecord(id="RSI-1", core_logic="若 A 则 B，否则 C")
    # 字段齐全通过
    rec = AnalysisRecord(
        id="RSI-1", analysis_type="market_analysis",
        core_logic="若 A 则 B，否则 C",
    )
    assert rec.core_logic == "若 A 则 B，否则 C"


def test_confidence_bounds_enforced():
    # pydantic 默认卡 ge/le：>1.0 应失败
    with pytest.raises(ValidationError):
        AnalysisRecord(
            id="RSI-1", analysis_type="market_analysis",
            core_logic="若 A 则 B，否则 C", confidence=1.5,
        )
    rec = AnalysisRecord(
        id="RSI-1", analysis_type="market_analysis",
        core_logic="若 A 则 B，否则 C", confidence=0.8,
    )
    assert rec.confidence == 0.8


def test_target_no_duplicate_codes():
    from kagent.rsi.contracts import AnalysisOutcome
    with pytest.raises(ValidationError):
        AnalysisOutcome(targets=[
            TargetPrediction(code="600588"),
            TargetPrediction(code="600588"),
        ])


# ─────────────── 存储：只追加 + 增量回填 ───────────────

def test_create_get_list(store):
    w = _make_writer(store)
    rec = w.record(
        analysis_type="structure_hypothesis",
        core_logic="若机器人高开≥50% 则抱团延续，否则撤退",
        targets=[TargetPrediction(code="600588", name="用友", direction="up")],
        rsi_tags=["机器人", "抱团"],
        date=DATE,
    )
    assert rec.id == "RSI-20261125-001"
    assert rec.outcome.status == "pending"
    # list 过滤
    all_recs = store.list_records()
    assert len(all_recs) == 1
    by_tag = store.list_records(tag="抱团")
    assert len(by_tag) == 1
    by_type = store.list_records(analysis_type="trade_signal")
    assert len(by_type) == 0


def test_idempotent_create(store):
    w = _make_writer(store)
    w.record(analysis_type="market_analysis", core_logic="x", record_id="RSI-fixed")
    w.record(analysis_type="market_analysis", core_logic="y", record_id="RSI-fixed")
    # 同 id 幂等：只存一条
    assert len(store.list_records()) == 1
    assert store.get_record("RSI-fixed").core_logic == "x"


def test_incremental_target_backfill(store):
    w = _make_writer(store)
    rec = w.record(
        analysis_type="trade_signal",
        core_logic="若放量则延续",
        targets=[
            TargetPrediction(code="A", direction="up"),
            TargetPrediction(code="B", direction="down"),
        ],
    )
    # 先回填 A
    store.update_target(rec.id, TargetPrediction(
        code="A", direction="up", actual_return_pct=2.0,
        observed_direction="up", direction_correct=True, checked_at="t"))
    got = store.get_record(rec.id)
    assert got.outcome.targets[0].direction_correct is True
    # 再回填 B（增量，A 保留）
    store.update_target(rec.id, TargetPrediction(
        code="B", direction="down", actual_return_pct=-1.0,
        observed_direction="down", direction_correct=True, checked_at="t"))
    got2 = store.get_record(rec.id)
    assert len(got2.outcome.targets) == 2
    assert {t.code for t in got2.outcome.targets} == {"A", "B"}


def test_status_not_reversible(store):
    w = _make_writer(store)
    rec = w.record(analysis_type="market_analysis", core_logic="x")
    store.finalize_record(rec.id, status="verified")
    # 试图回退为 pending → 被锁死为 verified
    assert store.finalize_record(rec.id, status="pending") is True  # 返回 True（已存在）
    assert store.get_record(rec.id).outcome.status == "verified"


def test_update_missing_record_returns_false(store):
    assert store.update_target("RSI-nope", TargetPrediction(code="A")) is False
    assert store.set_logic_validation("RSI-nope", "x") is False
    assert store.finalize_record("RSI-nope") is False


# ─────────────── OutcomeTracker：回填与幂等 ───────────────

def test_tracker_classifies_direction_by_data():
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    rec = w.record(
        analysis_type="trade_signal",
        core_logic="若突破则涨",
        targets=[
            TargetPrediction(code="UP", direction="up"),
            TargetPrediction(code="DOWN", direction="down"),
            TargetPrediction(code="SW", direction="sideways"),
        ],
    )
    tracker = OutcomeTracker(
        store,
        StaticQuoteProvider({
            "UP": 1.0,       # 预测 up，实际 +1% → 正确
            "DOWN": -2.0,    # 预测 down，实际 -2% → 正确
            "SW": 0.1,       # 预测 sideways，实际 +0.1% → 正确（死区内）
        }),
    )
    n = tracker.run_checks()
    assert n == 1
    got = store.get_record(rec.id)
    assert got.outcome.status == "verified"
    assert got.outcome.direction_accuracy == 1.0
    assert got.direction_correct_count == 3
    # 组合收益 = 三目标均值
    assert got.outcome.aggregate_return_pct == pytest.approx((1.0 - 2.0 + 0.1) / 3)


def test_tracker_wrong_direction_detected():
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    rec = w.record(
        analysis_type="trade_signal",
        core_logic="看涨",
        targets=[TargetPrediction(code="X", direction="up")],
    )
    tracker = OutcomeTracker(store, StaticQuoteProvider({"X": -5.0}))
    tracker.run_checks()
    got = store.get_record(rec.id)
    assert got.outcome.targets[0].direction_correct is False
    assert got.outcome.direction_accuracy == 0.0
    # 逻辑解释应指向「相悖」
    assert "相悖" in got.outcome.logic_validation


def test_tracker_idempotent():
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    rec = w.record(
        analysis_type="trade_signal",
        core_logic="x",
        targets=[TargetPrediction(code="X", direction="up")],
    )
    tracker = OutcomeTracker(store, StaticQuoteProvider({"X": 3.0}))
    tracker.run_checks()
    first = store.get_record(rec.id).outcome.aggregate_return_pct
    # 再跑一次：已回填偏移不重复计算（收益不变，且不再触发 finalize 重复计数问题）
    tracker.run_checks()
    second = store.get_record(rec.id).outcome.aggregate_return_pct
    assert first == second


def test_tracker_expected_horizon_respected():
    """目标 expected_by_day 不应被超出其窗期的偏移强制验证。

    这里用一个 short-horizon 目标 + 仅 T+1 偏移，确认回填正常。
    """
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    rec = w.record(
        analysis_type="trade_signal",
        core_logic="x",
        expected_horizon_days=1,
        targets=[TargetPrediction(code="X", direction="up", expected_by_day=1)],
    )
    tracker = OutcomeTracker(store, StaticQuoteProvider({"X": 1.5}), offsets=(1,))
    tracker.run_checks()
    assert store.get_record(rec.id).outcome.status == "verified"


def test_tracker_no_targets_still_verifies_logic():
    """无目标的记录：仅回填逻辑解释，不报方向命中率。"""
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    rec = w.record(analysis_type="market_analysis", core_logic="若放量则延续")
    tracker = OutcomeTracker(store, StaticQuoteProvider({}))
    tracker.run_checks()
    got = store.get_record(rec.id)
    assert got.outcome.status == "verified"
    assert got.outcome.direction_accuracy is None
    assert got.outcome.logic_validation  # 模板生成了解释


# ─────────────── JSON 文件存储 ───────────────

def test_json_file_store_persist_and_reload(tmp_path):
    path = str(tmp_path / "feedback.json")
    w = _make_writer(JSONFileFeedbackStore(path))
    rec = w.record(
        analysis_type="sector_review",
        core_logic="若板块高开则强",
        targets=[TargetPrediction(code="P", direction="up")],
        rsi_tags=["半导体"],
    )
    # 新 store 从文件 reload，应读到同一条
    reloaded = JSONFileFeedbackStore(path)
    items = reloaded.list_records(tag="半导体")
    assert len(items) == 1
    assert items[0].core_logic == "若板块高开则强"


# ─────────────── 端到端：写入 → 回填 → 统计 ───────────────

def test_end_to_end_feedback_loop():
    store = InMemoryFeedbackStore()
    w = _make_writer(store)
    r1 = w.record(
        analysis_type="structure_hypothesis",
        core_logic="若机器人竞价高开≥50% 则抱团延续，否则撤退",
        targets=[TargetPrediction(code="LDR", direction="up")],
        confidence=0.8,
        rsi_tags=["机器人", "抱团"],
    )
    r2 = w.record(
        analysis_type="structure_hypothesis",
        core_logic="若算力资金回流则延续，否则分歧",
        targets=[TargetPrediction(code="CAL", direction="down")],
        confidence=0.6,
        rsi_tags=["算力", "分歧"],
    )
    # 收盘后回填：LDR 真涨、CAL 未跌（预测 down 但实际 +0.2% → 错）
    tracker = OutcomeTracker(store, StaticQuoteProvider({
        "LDR": 2.0, "CAL": 0.2,
    }))
    tracker.run_checks()
    # 两条都验证
    assert store.list_records(verified=True).__len__() == 2
    # r2 方向判定错误
    r2_got = store.get_record(r2.id)
    assert r2_got.outcome.targets[0].direction_correct is False
    # 统计口径：总方向命中 1/2
    all_recs = store.list_records()
    total = sum(r.direction_total for r in all_recs)
    correct = sum(r.direction_correct_count for r in all_recs)
    assert total == 2 and correct == 1


# ─────────────── store 工厂 ───────────────

def test_build_store_kind():
    assert isinstance(build_store("memory"), InMemoryFeedbackStore)
    with pytest.raises(ValueError):
        build_store("unknown")


def test_next_feedback_id_sequence():
    reset_counters()
    assert next_feedback_id("2026-11-25", 1) == "RSI-20261125-001"
    assert next_feedback_id("2026-11-25", 2) == "RSI-20261125-002"


@pytest.fixture
def store():
    return InMemoryFeedbackStore()
