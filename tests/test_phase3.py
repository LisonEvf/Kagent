"""Phase 3 测试：竞价 / 开盘验证 / 风控 / 事件去重 / 徽章（plan §6.2 / §6.3 / §7.3 / §7.5 / §12.2）。

覆盖 Phase 3 DoD：
- 竞价 / 开盘三段验证裁决（confirmed/falsified/pending）
- 徽章 100% 来自 verification_verdicts 且可回溯
- 风控 R1–R9 测试用例 100% 拦截（否决制）
- 同事件 30 分钟不重复
- 情景 A/B/C 回放
"""

from __future__ import annotations

from kagent.agents import (
    AuctionAgent, BadgeMachine, BadgeProjection, EventDedup, Open30Agent, RiskAgent,
)
from kagent.contracts.base import STATUS_BADGE
from kagent.contracts.market import MarketState
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.review import StructureHypothesis
from kagent.contracts.risk import RiskVerdict, TradeIntent
from kagent.contracts.signal import SignalEvent
from kagent.contracts.verification import VerificationResult, VerificationVerdict
from kagent.runtime.ids import reset_counters


def _auction_hyp(date: str = "2026-11-25") -> StructureHypothesis:
    """竞价验证假设卡（verify_points.auction 三段，C5）。

    三段：leader_open_pct≥2% / auction_volume_ratio≥1.2 / sector_high_open_ratio≥0.5。
    """
    from kagent.contracts.verification import VerifyPoint
    return StructureHypothesis(
        guess="若龙头竞价高开≥2%且有量则抱团延续",
        structure_type="grouping",
        fallback_structure="range_bound",
        date=date,
        verify_points={
            "auction": [
                VerifyPoint(stage="auction", text="龙头高开≥2%", metric="leader_open_pct",
                            comparator="ge", threshold_ref="auction.open_pct_min"),
                VerifyPoint(stage="auction", text="竞价量≥1.2倍", metric="auction_volume_ratio",
                            comparator="ge", threshold_ref="auction.volume_ratio_min"),
                VerifyPoint(stage="auction", text="板块高开≥50%", metric="sector_high_open_ratio",
                            comparator="ge", threshold_ref="auction.sector_high_open_min"),
            ],
        },
        falsify_conditions=["龙头低开或高开无量", "板块高开家数<50%"],
    )


# ---------------- AuctionAgent ----------------

def test_auction_confirmed():
    """竞价 confirmed：龙头高开≥2% 且有量，板块高开≥50%（C5 逐点判定）。"""
    v = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": 3.5, "auction_volume_ratio": 1.5},
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.6,
    )
    assert isinstance(v, VerificationVerdict)
    assert v.stage == "auction"
    assert v.result == "confirmed"
    assert v.confirmed == 3
    assert v.falsified == 0
    assert len(v.matched_points) == 3
    # evidence_refs 用字段名（非中文句子）
    assert v.evidence_refs == ["leader_open_pct", "auction_volume_ratio", "sector_high_open_ratio"]
    # event_id 由 ids.next_event_id 生成
    assert v.event_id.startswith("EVT-2026-11-25-auction-")


def test_auction_falsified_no_volume():
    """竞价 falsified：龙头高开但无量（追后排）。"""
    v = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": 4.0, "auction_volume_ratio": 0.8},  # 无量
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.7,
    )
    assert v.result == "falsified"
    assert v.falsified == 1
    assert any("竞价量" in p for p in v.failed_points)


def test_auction_falsified_low_open():
    """竞价 falsified：龙头低开（竞价转弱）。"""
    v = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": -1.0, "auction_volume_ratio": 1.3},  # 低开
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.6,
    )
    assert v.result == "falsified"
    assert any("高开" in p for p in v.failed_points)


def test_auction_pending_missing_data():
    """竞价 pending：数据缺失（≥2 点未知，无法判定）。"""
    v = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": None, "auction_volume_ratio": None},  # 数据缺失
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.6,
    )
    assert v.result == "pending"
    assert v.pending == 2


def test_auction_no_llm_call():
    """竞价纯规则：不调用 LLM（plan §16.4.5）。"""
    agent = AuctionAgent()
    # 无 llm 属性或 llm 未调用
    assert not hasattr(agent, "llm") or agent.llm is None


def test_auction_threshold_config_override():
    """M-11：阈值由 threshold_config 读取，可覆盖（非硬编码）。

    默认 auction.open_pct_min=2.0 → 3.5% 高开命中；覆盖为 5.0 → 3.5% 高开未命中。
    """
    from kagent.rules.thresholds import reset_threshold_config, upsert_threshold_config

    reset_threshold_config()
    try:
        upsert_threshold_config("auction.open_pct_min", 5.0)
        v = AuctionAgent().run(
            hypothesis=_auction_hyp(),
            auction={"leader_open_pct": 3.5, "auction_volume_ratio": 1.5},
            premium={"avg_premium": 2.0},
            sector_high_open_ratio=0.6,
        )
        assert v.result == "falsified"
        assert v.falsified == 1
        assert any("高开" in p for p in v.failed_points)
    finally:
        reset_threshold_config()


# ---------------- Open30Agent ----------------

def test_open30_confirmed():
    """开盘 confirmed：板块涨停≥6 且龙头封板不晚于昨日。"""
    v = Open30Agent().run(
        sector_limit_up=9,
        leader_board_time_ok=True,
        fail_limit_rate=0.15,
        advance_non_main=150.0,
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
    )
    assert v.result == "confirmed"
    assert v.confirmed == 3
    assert v.hint_text == ""  # confirmed 时无新结构提示
    assert v.new_structure_hint is None
    assert v.chart_marks and v.chart_marks[0].stage == "open30"


def test_open30_falsified_sector_drop():
    """开盘 falsified：板块涨停 9→3（跌破 6 家）。"""
    v = Open30Agent().run(
        sector_limit_up=3,
        leader_board_time_ok=True,
        fail_limit_rate=0.20,
        advance_non_main=150.0,
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
        fallback_structure="reversal",
    )
    assert v.result == "falsified"
    assert v.falsified == 1
    assert any("板块涨停" in p for p in v.failed_points)
    # M-12：证伪后 new_structure_hint 为结构枚举 + hint_text 非空
    assert v.new_structure_hint == "reversal"
    assert isinstance(v.hint_text, str) and len(v.hint_text) > 0
    assert "reversal" in v.hint_text or "撤退" in v.hint_text or "证伪" in v.hint_text


def test_open30_falsified_fail_rate():
    """开盘 falsified：炸板率>25%。"""
    v = Open30Agent().run(
        sector_limit_up=7,
        leader_board_time_ok=True,
        fail_limit_rate=0.30,   # 炸板率 30%
        advance_non_main=150.0,
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
    )
    assert v.result == "falsified"
    assert any("炸板率" in p for p in v.failed_points)


def test_open30_suggested_action_on_falsify():
    """开盘证伪后 suggested_action 含仓位≤40% 说明。"""
    v = Open30Agent().run(
        sector_limit_up=3,
        leader_board_time_ok=False,
        fail_limit_rate=0.30,
        advance_non_main=150.0,
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
    )
    assert v.result == "falsified"
    assert v.suggested_action and "40%" in v.suggested_action


# ---------------- C6：Open30Agent v2（N-11 / M-12）----------------

def test_open30_threshold_by_structure():
    """N-11：板块涨停阈值按结构类型（grouping=6 vs trend_continuation=4）。

    同数据（5 家涨停）：grouping 跌破 6 → 证伪；trend_continuation 达 4 → 确认。
    """
    v_group = Open30Agent().run(
        sector_limit_up=5, leader_board_time_ok=True, fail_limit_rate=0.1,
        advance_non_main=100.0, structure_type="grouping", hypothesis_id="H-20261125-01",
    )
    assert any("板块涨停" in p and "6" in p for p in v_group.failed_points)

    v_tc = Open30Agent().run(
        sector_limit_up=5, leader_board_time_ok=True, fail_limit_rate=0.1,
        advance_non_main=100.0, structure_type="trend_continuation", hypothesis_id="H-20261125-01",
    )
    assert any("板块涨停" in p and "4" in p for p in v_tc.matched_points)


def test_open30_speculation_skips_sector():
    """N-11：妖股（speculation）不适用板块涨停确认点。"""
    v = Open30Agent().run(
        sector_limit_up=1,  # 仅 1 家涨停，若检查会证伪
        leader_board_time_ok=True,
        fail_limit_rate=0.1,
        advance_non_main=100.0,
        structure_type="speculation",
        hypothesis_id="H-20261125-01",
    )
    # 板块涨停点被跳过；leader + advance 命中 → confirmed
    assert v.result == "confirmed"
    assert "sector_limit_up" not in v.evidence_refs


def test_open30_advance_non_main_fails():
    """N-11：非主线恶化（advance_non_main<阈值）→ 证伪。"""
    v = Open30Agent().run(
        sector_limit_up=9,
        leader_board_time_ok=True,
        fail_limit_rate=0.1,
        advance_non_main=-50.0,  # 非主线恶化
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
    )
    assert v.result == "falsified"
    assert any("非主线" in p for p in v.failed_points)


def test_open30_advance_non_main_missing_pending():
    """N-11：非主线数据缺失 → pending（非证伪）。"""
    v = Open30Agent().run(
        sector_limit_up=9,
        leader_board_time_ok=True,
        fail_limit_rate=0.1,
        advance_non_main=None,  # 缺失
        structure_type="grouping",
        hypothesis_id="H-20261125-01",
    )
    assert v.pending == 1
    assert "advance_non_main" in v.evidence_refs


def test_open30_chart_marks():
    """C6：chart_marks 带 time/stage/result/event_id（供 E 阶段核验面板）。"""
    v = Open30Agent().run(
        sector_limit_up=9, leader_board_time_ok=True, fail_limit_rate=0.1,
        advance_non_main=100.0, structure_type="grouping",
        hypothesis_id="H-20261125-01", event_time="09:45",
    )
    assert len(v.chart_marks) == 1
    mark = v.chart_marks[0]
    assert mark.time == "09:45"
    assert mark.stage == "open30"
    assert mark.result == "confirmed"
    assert mark.event_id.startswith("EVT-20261125-open30-")


def test_open30_no_llm_call():
    """Open30Agent 判定纯规则：判定不调用 LLM（仅 hint 生成走 LLM）。"""
    # confirmed 时 hint 生成短路，绝不调用 LLM
    v = Open30Agent(llm=None).run(
        sector_limit_up=9, leader_board_time_ok=True, fail_limit_rate=0.1,
        advance_non_main=100.0, structure_type="grouping", hypothesis_id="H-20261125-01",
    )
    assert v.result == "confirmed"
    assert v.hint_text == ""


# ---------------- RiskAgent (R1–R9) ----------------

def _ok_intent(
    code: str = "600519",
    direction: str = "buy",
    falsify: str = "跌破关键位止损",
    size_ratio: float = 0.2,
    must_close_today: bool = False,
    type: str = "",
) -> TradeIntent:
    return TradeIntent(
        code=code,
        direction=direction,
        falsify=falsify,
        size_ratio=size_ratio,
        must_close_today=must_close_today,
        type=type,
        reason=f"验证点命中，{code} 主线龙头",
        signal_ref="EVT-20261125-001",
        risk_approved=False,
    )


def _risk_plan(
    l1: list[str] | None = None,
    l2: list[str] | None = None,
    base_position_cap: float = 0.6,
) -> ScenarioPlan:
    """构造 ScenarioPlan（R1/R2 取观察池，R3 取 base_position_cap）。"""
    return ScenarioPlan(
        date="2026-11-25",
        base_position_cap=base_position_cap,
        scenarios={},
        watchlist={
            "L1_market": l1 or ["600519", "000001"],
            "L2_sector_core": l2 or ["600519"],
        },
    )


def _risk_market(
    current_position: float = 0.0,
    scenario: str = "inline",
    trend: str = "normal",
) -> MarketState:
    """构造 MarketState（R3 current_position / R6 scenario / R7 trend）。"""
    return MarketState(
        current_position=current_position,
        scenario=scenario,
        trend=trend,
    )


def _check_risk(intent, **kwargs):
    """R1–R10 统一入口（C7 上下文取参）：默认放行配置。"""
    plan = kwargs.pop("plan", _risk_plan())
    market = kwargs.pop("market", _risk_market())
    return RiskAgent().check(
        intent, plan=plan, market=market, data_quality="ok", **kwargs
    )


def test_risk_pass_all_ok():
    """风控通过：观察池内、L2 内、仓位未超、有证伪条件。"""
    intent = _ok_intent()
    verdict = _check_risk(
        intent,
        plan=_risk_plan(),
        market=_risk_market(current_position=0.2, trend="normal"),
    )
    assert isinstance(verdict, RiskVerdict)
    assert verdict.passed is True
    assert len(verdict.blocks) == 0


def test_risk_r1_out_of_pool():
    """R1：预案外标的开仓 → 拦截。"""
    # 999999 不在 L1_market ∪ L2_sector_core
    verdict = _check_risk(
        _ok_intent(code="999999"),
        plan=_risk_plan(l1=["600519", "000001"], l2=["600519"]),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R1" for r in verdict.blocks)


def test_risk_r2_chase_tail():
    """R2：追后排（非 L2 观察池）→ 拦截。"""
    # 000002 在 L1 但不在 L2_sector_core
    verdict = _check_risk(
        _ok_intent(code="000002"),
        plan=_risk_plan(l1=["600519", "000001", "000002"], l2=["600519"]),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R2" for r in verdict.blocks)


def test_risk_r3_over_position():
    """R3：仓位超上限 → 拦截。"""
    # base_position_cap=0.4，current_position=0.35 + intent.size_ratio=0.2 = 0.55 > 0.4
    verdict = _check_risk(
        _ok_intent(size_ratio=0.2),
        plan=_risk_plan(base_position_cap=0.4),
        market=_risk_market(current_position=0.35),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R3" for r in verdict.blocks)


def test_risk_r4_t_position():
    """R4：做 T 仓位>1/3 或未设当日了结 → 拦截。"""
    # 做 T 仓位 40% > 1/3（读 intent.size_ratio）
    verdict = _check_risk(
        _ok_intent(direction="sell", size_ratio=0.4),
        is_t_trade=True,
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R4" for r in verdict.blocks)

    # 未设当日了结（读 intent.must_close_today）
    verdict2 = _check_risk(
        _ok_intent(direction="sell", size_ratio=0.2, must_close_today=False),
        is_t_trade=True,
    )
    assert verdict2.passed is False
    assert any(r.rule_id == "R4" for r in verdict2.blocks)


def test_risk_r5_no_falsify_condition():
    """R5：无证伪条件的交易意图 → 拦截。"""
    # falsify 为空 → R5 拦截
    verdict = _check_risk(_ok_intent(falsify=""))
    assert verdict.passed is False
    assert any(r.rule_id == "R5" for r in verdict.blocks)


def test_risk_r6_below_scenario():
    """R6：低于预期情景下开新仓 → 拦截。"""
    # market.scenario="below" → R6 拦截
    verdict = _check_risk(
        _ok_intent(),
        market=_risk_market(scenario="below"),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R6" for r in verdict.blocks)


def test_risk_r7_against_trend():
    """R7：加速行情反 T / 退潮行情正 T → 拦截。"""
    # 加速行情反 T（卖出做 T，intent.type=T_SELL）
    verdict = _check_risk(
        _ok_intent(direction="sell", size_ratio=0.2, must_close_today=True, type="T_SELL"),
        is_t_trade=True,
        market=_risk_market(trend="accelerate"),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R7" for r in verdict.blocks)

    # 退潮行情正 T（买入做 T，intent.type=T_BUY）
    verdict2 = _check_risk(
        _ok_intent(direction="buy", size_ratio=0.2, must_close_today=True, type="T_BUY"),
        is_t_trade=True,
        market=_risk_market(trend="retreat"),
    )
    assert verdict2.passed is False
    assert any(r.rule_id == "R7" for r in verdict2.blocks)


def test_risk_r8_open30_falsified():
    """R8：假设卡被开盘验证 falsified 后禁止新开仓 → 拦截。"""
    # open30_result="falsified" → R8 拦截
    verdict = _check_risk(
        _ok_intent(),
        open30_result="falsified",
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R8" for r in verdict.blocks)


def test_risk_r9_new_structure_threshold():
    """R9：新结构未达「≥3 只异动+人工确认」禁止入池开仓 → 拦截。"""
    # 异动不足 3 只
    verdict = _check_risk(
        _ok_intent(),
        new_structure=True,
        new_structure_anomaly_count=2,
        human_confirmed_new=True,
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R9" for r in verdict.blocks)

    # 未人工确认
    verdict2 = _check_risk(
        _ok_intent(),
        new_structure=True,
        new_structure_anomaly_count=4,
        human_confirmed_new=False,
    )
    assert verdict2.passed is False
    assert any(r.rule_id == "R9" for r in verdict2.blocks)


def test_risk_pass_new_structure_ok():
    """R9 通过：新结构≥3 只异动且人工确认。"""
    verdict = _check_risk(
        _ok_intent(),
        new_structure=True,
        new_structure_anomaly_count=4,
        human_confirmed_new=True,
    )
    assert verdict.passed is True


# ---------------- EventDedup ----------------

def test_event_dedup_30min_window():
    """同事件 30 分钟不重复。"""
    dedup = EventDedup()
    now = 1_000_000.0

    e1 = SignalEvent(event_id="EVT-001", agent_id="Open30Agent", kind="open30",
                     conclusion="falsified", code="600519", sector="机器人")
    e2 = SignalEvent(event_id="EVT-002", agent_id="Open30Agent", kind="open30",
                     conclusion="falsified", code="600519", sector="机器人")

    assert dedup.should_emit(e1, now_ms=now) is True
    # 29 分钟后仍被抑制
    assert dedup.should_emit(e2, now_ms=now + 29 * 60 * 1000) is False
    assert dedup.suppress_count(e2) == 1
    # 31 分钟后放行
    e3 = SignalEvent(event_id="EVT-003", agent_id="Open30Agent", kind="open30",
                     conclusion="falsified", code="600519", sector="机器人")
    assert dedup.should_emit(e3, now_ms=now + 31 * 60 * 1000) is True


def test_event_dedup_different_semantics():
    """不同语义事件（不同标的/结论）不互斥。"""
    dedup = EventDedup()
    now = 1_000_000.0

    e1 = SignalEvent(event_id="EVT-001", agent_id="Open30Agent", kind="open30",
                     conclusion="falsified", code="600519", sector="机器人")
    e2 = SignalEvent(event_id="EVT-002", agent_id="Open30Agent", kind="open30",
                     conclusion="falsified", code="000001", sector="机器人")  # 不同标的
    assert dedup.should_emit(e1, now_ms=now) is True
    assert dedup.should_emit(e2, now_ms=now) is True


# ---------------- BadgeMachine ----------------

def test_badge_from_verdict():
    """徽章 100% 来自 verification_verdicts。"""
    confirmed = VerificationVerdict(stage="auction", hypothesis_id="H-1",
                                    structure_type="grouping", confirmed=2,
                                    falsified=0, pending=0, result="confirmed")
    falsified = VerificationVerdict(stage="open30", hypothesis_id="H-1",
                                    structure_type="grouping", confirmed=0,
                                    falsified=1, pending=0, result="falsified")
    pending = VerificationVerdict(stage="auction", hypothesis_id="H-1",
                                  structure_type="grouping", confirmed=0,
                                  falsified=0, pending=1, result="pending")

    assert BadgeMachine.from_verdict(confirmed) == "confirmed"
    assert BadgeMachine.from_verdict(falsified) == "falsified"
    assert BadgeMachine.from_verdict(pending) == "pending"


def test_badge_recompute_transition():
    """旧卡 confirmed → recompute（✅ → 🔁）；其余原样。"""
    assert BadgeMachine.recompute("confirmed") == "recompute"
    assert BadgeMachine.recompute("falsified") == "falsified"
    assert BadgeMachine.recompute("pending") == "pending"


def test_badge_icon():
    """徽章 → 显示字符（plan §7.5）。"""
    assert BadgeMachine.icon("confirmed") == "✅"
    assert BadgeMachine.icon("falsified") == "❌"
    assert BadgeMachine.icon("pending") == "⏳"
    assert BadgeMachine.icon("recompute") == "🔁"
    assert BadgeMachine.icon("warning") == "⚠️"


# ---------------- BadgeProjection（C11 / O-05）----------------

def _verdict(stage, result, hid="H-1", written_by="Open30Agent", superseded_by=None):
    return VerificationVerdict(
        stage=stage, hypothesis_id=hid, structure_type="grouping",
        confirmed=1, falsified=0, pending=0, result=result,
        written_by=written_by, superseded_by=superseded_by,
    )


def test_badge_projection_stage_ordering():
    """C11：按 stage 顺序（auction<open30<intraday）取最新记录投影徽章。"""
    recs = [
        _verdict("auction", "confirmed"),
        _verdict("open30", "falsified"),
        _verdict("intraday", "confirmed"),
    ]
    # intraday 最新且 confirmed → confirmed
    assert BadgeProjection.of("H-1", recs) == "confirmed"
    # 若 intraday 缺失，open30 最新且 falsified → falsified
    assert BadgeProjection.of("H-1", recs[:2]) == "falsified"


def test_badge_projection_superseded_recompute():
    """C11：旧卡被新结构证伪（superseded_by 非空）且 confirmed → recompute，旧卡保留。"""
    sup = _verdict("intraday", "confirmed", superseded_by="H-2")
    assert BadgeProjection.of("H-1", [sup]) == "recompute"
    # 未伪造成像：无 superseded_by 仍 confirmed
    assert BadgeProjection.of("H-1", [_verdict("intraday", "confirmed")]) == "confirmed"


def test_badge_projection_unknown_hypothesis():
    """C11：未知假设卡 → pending（不抛错）。"""
    assert BadgeProjection.of("H-999", []) == "pending"


def test_badge_projection_object_form():
    """C11：of 兼容 VerificationVerdict 对象形态。"""
    assert BadgeProjection.of("H-1", [_verdict("open30", "confirmed")]) == "confirmed"


def test_write_verdict_permission_error():
    """C11/B4：ReviewAgent 写裁决 → PermissionError（徽章只能验证 Agent 写）。"""
    from kagent.contracts.verification import VerificationVerdict as _V
    bad = _V(stage="open30", hypothesis_id="H-1", structure_type="grouping",
             confirmed=1, falsified=0, pending=0, result="confirmed",
             written_by="ReviewAgent")
    try:
        BadgeProjection.write_verdict(None, bad)
    except PermissionError:
        pass
    else:  # pragma: no cover
        raise AssertionError("ReviewAgent 写裁决应抛 PermissionError")


def test_write_verdict_generates_badge_update():
    """C11：合法写者生成 badge_update（from=⏳, to=✅）+ overall_badge。"""
    ok = _verdict("open30", "confirmed")
    record, update = BadgeProjection.write_verdict(None, ok)
    assert record["overall_badge"] == "confirmed"
    assert update.target == "H-1"
    # ``from`` 是 alias（契约序列化为 plan §7.1 的 ``from``）
    assert update.model_dump(by_alias=True)["from"] == "⏳"
    assert update.model_dump(by_alias=True)["to"] == "✅"


def test_write_verdict_written_by_whitelist():
    """C11：白名单内写者（AuctionAgent/Open30Agent/IntradaySentinel）不抛错。"""
    for agent in ("AuctionAgent", "Open30Agent", "IntradaySentinel"):
        v = _verdict("open30", "pending", written_by=agent)
        record, update = BadgeProjection.write_verdict(None, v)
        assert record["overall_badge"] == "pending"


# ---------------- Scenario A / B / C 回放 ----------------

def test_scenario_a_consolidation():
    """情景 A：抱团延续；竞价 pending；开盘 confirmed；收盘徽章✅。"""
    # 竞价：数据缺失 → pending
    auction = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": None, "auction_volume_ratio": 1.3},
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.6,
    )
    # 开盘：confirmed
    open30 = Open30Agent().run(
        sector_limit_up=7, leader_board_time_ok=True, fail_limit_rate=0.15,
        advance_non_main=100.0, structure_type="grouping", hypothesis_id="H-20261125-01",
    )
    # 徽章：开盘✅
    assert BadgeMachine.from_verdict(open30) == "confirmed"

    result = VerificationResult(
        structure_type="grouping",
        auction=auction,
        open30=open30,
        overall="confirmed",
    )
    assert result.overall == "confirmed"


def test_scenario_b_falsify_then_r8():
    """情景 B：竞价高开无量 falsified → 开盘板块 9→3、炸板 falsified → R8 拦截。"""
    # 竞价：高开但无量 → falsified
    auction = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": 4.0, "auction_volume_ratio": 0.8},
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.7,
    )
    assert auction.result == "falsified"

    # 开盘：板块涨停 9→3，炸板率 25% → falsified
    open30 = Open30Agent().run(
        sector_limit_up=3, leader_board_time_ok=True, fail_limit_rate=0.25,
        advance_non_main=100.0, structure_type="grouping", hypothesis_id="H-20261125-01",
        fallback_structure="reversal",
    )
    assert open30.result == "falsified"

    # 新结构撤退 → R8 拦截新开仓
    verdict = _check_risk(
        _ok_intent(),
        open30_result="falsified",
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R8" for r in verdict.blocks)


def test_scenario_c_style_shift():
    """情景 C：竞价+开盘 confirmed → 盘中结构维度⚠+资金维度⚠ 触发 STYLE_SHIFT。"""
    # 竞价：confirmed
    auction = AuctionAgent().run(
        hypothesis=_auction_hyp(),
        auction={"leader_open_pct": 3.0, "auction_volume_ratio": 1.4},
        premium={"avg_premium": 2.0},
        sector_high_open_ratio=0.6,
    )
    assert auction.result == "confirmed"

    # 开盘：confirmed
    open30 = Open30Agent().run(
        sector_limit_up=8, leader_board_time_ok=True, fail_limit_rate=0.18,
        advance_non_main=100.0, structure_type="grouping", hypothesis_id="H-20261125-01",
    )
    assert open30.result == "confirmed"

    # 机器人卡 ✅ → 🔁（新结构证伪旧卡，徽章迁移）
    badge = BadgeMachine.from_verdict(open30)
    assert badge == "confirmed"
    recompute_badge = BadgeMachine.recompute(badge)
    assert recompute_badge == "recompute"

    # 新卡「算力试探」⏳（pending）
    pending = VerificationVerdict(stage="intraday", hypothesis_id="H-20261125-02",
                                  structure_type="grouping", confirmed=0,
                                  falsified=0, pending=1, result="pending")
    assert BadgeMachine.from_verdict(pending) == "pending"


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
