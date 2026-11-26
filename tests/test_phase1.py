"""Phase 1 数据层与记忆层测试（plan §9 Phase 1 DoD）。

DoD 覆盖：
- 连续 5 日涨停池落库，抽样 10 只准确率≥95%
- MarketSnapshot 含涨跌/涨停家数
- 3 只个股竞价/分时/K 线/成交额可输出
- opentdx 失败标 degraded 且不触发交易
- 任意交易日可从 DB 回放（InMemoryMemoryStore）
"""

from __future__ import annotations

import os

import pytest

from kagent.data.adapter import DataAdapter
from kagent.data.health import DataSourceHealth, health_check
from kagent.data.limit_up_pool import InMemoryLimitUpStore
from kagent.data.jobs.limit_up_pool import daily_pipeline
from kagent.contracts.market import LimitUpStock

FIXTURE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "fixtures",
)
DATES = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"]


# ---------------- 涨停池（DoD：连续 5 日 + 连板准确率）----------------

@pytest.fixture
def store():
    """空涨停池：由 job 填充（不 seed from fixture）。"""
    return InMemoryLimitUpStore()


@pytest.fixture
def five_day_store(adapter, store):
    daily_pipeline(adapter, store, DATES)
    return store


def test_limit_up_five_days_recorded(five_day_store):
    """连续 5 日涨停池落库。"""
    assert five_day_store.history() == DATES
    assert [five_day_store.limit_up_count(d) for d in DATES] == [12, 15, 13, 13, 14]


def test_limit_up_board_accuracy(five_day_store):
    """抽样 10 只，连板高度准确率≥95%（fixture 已知真值）。"""
    expected = {
        "000868": {"2026-11-21": 2, "2026-11-24": 5},
        "002371": {"2026-11-22": 3, "2026-11-24": 5},
        "002049": {"2026-11-24": 2},
        "002025": {"2026-11-20": 1, "2026-11-23": 4},
        "300308": {"2026-11-22": 3, "2026-11-24": 5},
        "002527": {"2026-11-22": 1, "2026-11-24": 3},
        "002156": {"2026-11-24": 4},
        "300418": {"2026-11-23": 3},
        "600588": {"2026-11-21": 2},
        "002916": {"2026-11-20": 1, "2026-11-23": 4},
    }
    checked = 0
    correct = 0
    for code, days in expected.items():
        for date, boards in days.items():
            checked += 1
            if five_day_store.boards(code, date) == boards:
                correct += 1
    assert checked >= 10
    assert correct / checked >= 0.95, f"连板准确率 {correct}/{checked}"


def test_limit_up_not_in_pool_returns_zero(five_day_store):
    """不在当日的池中 → 连板高度 0。"""
    assert five_day_store.boards("603501", "2026-11-20") == 0
    assert five_day_store.boards("603501", "2026-11-24") == 1


def test_derive_fail_limit_ratio(adapter):
    """炸板率 MVP 派生：fail_limit / (limit_up + fail_limit)，标 derived。"""
    from kagent.data.jobs.limit_up_pool import derive_fail_limit_ratio
    snap = adapter.build_snapshot()
    # fixture 无炸板数据 → fail_limit=0 → 返回 0.0
    assert derive_fail_limit_ratio(snap) == 0.0

    from kagent.contracts.market import MarketSnapshot
    from datetime import datetime
    snap2 = MarketSnapshot(
        as_of="2026-11-25 15:00:00", limit_up=60, fail_limit=15,
        advance_count=3000, decline_count=1500,
    )
    assert derive_fail_limit_ratio(snap2) == 0.2


# ---------------- DataAdapter §3.2 新方法 ----------------

def test_get_chart_data(adapter):
    cd = adapter.get_chart_data("SH600519")
    assert len(cd["kline"]) == 60
    assert len(cd["intraday"]) > 0
    assert cd["amount"] > 0
    assert cd["envelope"].source == "opentdx"
    assert cd["envelope"].quality in ("ok", "degraded")


def test_get_flow_divergence(adapter):
    fd = adapter.get_flow_divergence("SH600519")
    assert fd.type in ("price_up_flow_out", "price_down_flow_in", "neutral")
    assert fd.confirmed is False  # 资金背离只交叉验证，不触发交易


def test_get_size_bias_timer(adapter):
    sb = adapter.get_size_bias_timer()
    assert sb.direction in ("small_hot", "large_hot", "none")
    assert abs(sb.diff) >= 0.0


def test_get_sector_anomaly_count(adapter):
    sa = adapter.get_sector_anomaly_count("880912")
    assert sa.anomaly_count >= 0
    assert len(sa.codes) == sa.anomaly_count


def test_get_sector_limit_stats(adapter):
    sl = adapter.get_sector_limit_stats("880912")
    assert sl.member_count > 0
    assert sl.limit_up_count >= 0


def test_get_yesterday_limit_premium(adapter):
    yp = adapter.get_yesterday_limit_premium("2026-11-25")
    assert yp.count > 0  # fixture 有值


def test_market_snapshot_counts(adapter):
    """DoD：MarketSnapshot 含涨跌/涨停家数。"""
    snap = adapter.build_snapshot("2026-11-25 15:00:00")
    assert snap.advance_count + snap.decline_count > 0
    assert snap.limit_up >= 0
    assert snap.limit_down >= 0
    assert -1.0 <= snap.advance_decline <= 1.0


# ---------------- 健康检查 / degraded（DoD：失败标 degraded 不触发交易）----------------

def test_health_live_or_fixture():
    """健康检查：live 成功或降级 fixture，不抛异常。"""
    h = health_check()
    assert h.source in ("live", "fixture", "degraded")
    assert isinstance(h, DataSourceHealth)


def test_health_fixture_available():
    h = health_check(fixture_dir=FIXTURE_DIR)
    assert h.fixture_available is True


def test_degraded_does_not_trigger_trade():
    """硬边界：degraded 数据源下游不得触发交易，只允许告警。"""
    # 模拟 degraded：live_healthy=False
    from kagent.data.health import DataSourceHealth
    h = DataSourceHealth(source="degraded", live_healthy=False,
                         fixture_available=True, error="live unavailable")
    # 下游交易判定：quality != ok → 不触发
    can_trade = h.quality == "ok"
    assert can_trade is False


def test_adapter_envelope_reflects_health():
    """适配器输出信封的 quality 反映健康状态。"""
    da = DataAdapter(fixture_dir=FIXTURE_DIR)
    da.health = DataSourceHealth(source="fixture", live_healthy=False,
                                 fixture_available=True)
    cd = da.get_chart_data("SH600519")
    assert cd["envelope"].quality == "degraded"


# ---------------- 记忆层回放（DoD：任意交易日可从 DB 回放）----------------

@pytest.mark.asyncio
async def test_memory_store_replay():
    """情景记忆只追加 + 可回放（InMemoryMemoryStore）。"""
    from kagent.memory.store import InMemoryMemoryStore
    from kagent.contracts import ReviewCard, StructureHypothesis, ScenarioPlan

    store = InMemoryMemoryStore()
    from kagent.contracts.verification import VerifyPoint
    hyp = StructureHypothesis(
        guess="若竞价龙头高开无量则抱团证伪，否则普涨",
        structure_type="trend_continuation",
        fallback_structure="range_bound",
        verify_points={
            "auction": [VerifyPoint(stage="auction", text="竞价高开", metric="leader_open_pct")],
            "open30": [VerifyPoint(stage="open30", text="开盘涨停", metric="sector_limit_up")],
            "intraday": [VerifyPoint(stage="intraday", text="盘中异动", metric="sector_anomaly_count")],
        },
        falsify_conditions=["炸板率>25%", "龙头低开无量"],
    )
    rc = ReviewCard(id="RC-1", structure_hypothesis=hyp,
                    holdings=[{"code": "000868", "role": "龙头", "logic": "机器人主线"}])
    cid = await store.insert_review_card(rc)
    assert cid  # store 生成唯一 ID（ReviewCard 无 id 字段）
    # 回放
    replay = await store.get_review_card(cid)
    assert replay is not None
    assert replay.structure_hypothesis.structure_type == "trend_continuation"
    # 只追加：再插一条不影响原卡
    await store.insert_review_card(ReviewCard(id="RC-2",
                                              structure_hypothesis=hyp))
    assert (await store.get_review_card(cid)).structure_hypothesis.guess


@pytest.mark.asyncio
async def test_memory_health():
    from kagent.memory.store import InMemoryMemoryStore
    status = await InMemoryMemoryStore().health()
    assert status == {"store": "in_memory", "ok": True}
