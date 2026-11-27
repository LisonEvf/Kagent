"""Phase 6 测试：盘中监控 / 做 T / 收盘日志 / 影子运行（plan §5.2 / §9 Phase 6 / §15.7）。

覆盖 Phase 6 DoD：
- 风格变换仅双维度触发（单维度不触发）
- 做 T 100% 经风控（R4 / R7 否决制）
- 5 日影子运行无未捕获异常
- 偏差记录完整率 100%
- JournalAgent 不生成阈值建议（铁律 §16.4.6）
"""

from __future__ import annotations

from kagent.agents import IntradaySentinel, JournalAgent, RiskAgent, TTradingAgent
from kagent.agents.orchestrator import node_close, node_intraday, node_t_window
from kagent.contracts.intraday import (
    ACCELERATE, BEAR_TRAP, BULL_TRAP, FLOW_ALERT, RETREAT, STYLE_SHIFT, STRUCTURE_ALERT,
)
from kagent.contracts.journal import DeviationRecord, JournalEntry, ThresholdProposal
from kagent.contracts.market import FlowDivergence, KeyLevels, MarketState, SectorAnomaly
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.risk import TradeIntent
from kagent.contracts.t_trading import TTradeSuggestion


# ─────────────── 辅助构造 ───────────────

def _series(avg_price: float, last_dev: float, vol_ratio: float = 0.6, n: int = 60) -> list[dict]:
    """分时序列：前 n-1 根量平稳，末根偏离 ``last_dev``、量能衰减 ``vol_ratio``。"""
    pts: list[dict] = []
    for i in range(n):
        if i < n - 1:
            price = round(avg_price * (1 + (0.01 if i % 2 else -0.005)), 2)
            vol = 1000.0
        else:
            price = round(avg_price * (1 + last_dev), 2)
            vol = round(1000.0 * vol_ratio, 1)
        pts.append({"time": f"10:{i:02d}", "price": price, "avg": avg_price, "vol": vol})
    return pts


HOLDINGS = [
    {"code": "600588", "name": "用友网络", "avg_price": 40.0, "position_pct": 0.3},
    {"code": "002371", "name": "北方华创", "avg_price": 200.0, "position_pct": 0.25},
]


# ─────────────── IntradaySentinel（纯规则）──────────────

def test_style_shift_dual_dimension():
    """双维度命中 → STYLE_SHIFT（结构 ≥3 异动 + 资金背离 ≥30 分钟）。"""
    alerts = IntradaySentinel().run(
        date="2026-11-22",
        sector_anomalies=[SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4)],
        size_bias_minutes=35,
        divergences=[FlowDivergence(code="板块半导体", name="半导体",
                                    type="price_up_flow_out", confirmed=True)],
    )
    assert alerts.style_shift is True
    assert any(a.kind == STYLE_SHIFT for a in alerts.alerts)


def test_single_struct_dim_no_style_shift():
    """单维度（仅结构 ≥3）→ 不触发 STYLE_SHIFT（§9 DoD：仅双维度触发）。"""
    alerts = IntradaySentinel().run(
        sector_anomalies=[SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=3)],
        size_bias_minutes=5,
    )
    assert alerts.style_shift is False
    kinds = {a.kind for a in alerts.alerts}
    assert STRUCTURE_ALERT in kinds
    assert STYLE_SHIFT not in kinds


def test_single_flow_dim_no_style_shift():
    """单维度（仅资金背离 ≥30 分钟）→ FLOW_ALERT，不触发 STYLE_SHIFT。"""
    alerts = IntradaySentinel().run(
        size_bias_minutes=40,
        divergences=[FlowDivergence(code="板块半导体", name="半导体",
                                    type="price_up_flow_out", confirmed=True)],
    )
    assert alerts.style_shift is False
    assert FLOW_ALERT in {a.kind for a in alerts.alerts}


def test_style_shift_requires_both_dims():
    """结构 ≥3 但背离 <30 分钟 → 仅结构单⚠（资金维度未命中）。"""
    alerts = IntradaySentinel().run(
        sector_anomalies=[SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=5)],
        size_bias_minutes=10,
    )
    assert alerts.style_shift is False
    assert STRUCTURE_ALERT in {a.kind for a in alerts.alerts}


def test_bull_trap():
    """诱多：突破参考位后长上影 + 量能萎缩（仅检测持仓标的）。"""
    pts = _series(40.0, last_dev=0.035, vol_ratio=0.6)
    last = pts[-1]
    last["high"] = round(last["price"] * 1.03, 2)   # 长上影
    last["low"] = last["price"]
    flat = [{**p, "code": "600588"} for p in pts]
    alerts = IntradaySentinel().run(
        intraday=flat, breakout_ref=40.2,
        holdings=[{"code": "600588", "name": "用友网络"}],
    )
    assert BULL_TRAP in {a.kind for a in alerts.alerts}


def test_bear_trap():
    """诱空：跌破关键位后收回 + 放量。"""
    pts = _series(200.0, last_dev=-0.04, vol_ratio=1.3)
    last = pts[-1]
    last["high"] = last["price"]
    last["low"] = round(last["price"] * 0.97, 2)     # 跌破后收回
    flat = [{**p, "code": "002371"} for p in pts]
    alerts = IntradaySentinel().run(
        intraday=flat, breakout_ref=190.0,
        holdings=[{"code": "002371", "name": "北方华创"}],
    )
    assert BEAR_TRAP in {a.kind for a in alerts.alerts}


def test_trap_only_for_holdings():
    """诱多仅检测持仓标的：非持仓标的的突破不触发。"""
    pts = _series(40.0, last_dev=0.035, vol_ratio=0.6)
    last = pts[-1]
    last["high"] = round(last["price"] * 1.03, 2)
    flat = [{**p, "code": "999999"} for p in pts]  # 非持仓
    alerts = IntradaySentinel().run(
        intraday=flat, breakout_ref=40.2,
        holdings=[{"code": "600588", "name": "用友网络"}],
    )
    assert BULL_TRAP not in {a.kind for a in alerts.alerts}


def test_accelerate_description():
    """加速 / 退潮为描述性告警（不自行计算）。"""
    acc = IntradaySentinel().run(market_trend="accelerate")
    assert ACCELERATE in {a.kind for a in acc.alerts}
    ret = IntradaySentinel().run(market_trend="retreat")
    assert RETREAT in {a.kind for a in ret.alerts}


def test_evidence_references_input_fields():
    """铁律 §15.7：每条 evidence 引用一个输入字段。"""
    alerts = IntradaySentinel().run(
        sector_anomalies=[SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4)],
        size_bias_minutes=35,
        divergences=[FlowDivergence(code="板块半导体", name="半导体",
                                    type="price_up_flow_out", confirmed=True)],
    )
    style = next(a for a in alerts.alerts if a.kind == STYLE_SHIFT)
    assert any("sector_anomaly[881319]=4" in e for e in style.evidence)
    assert any("size_bias_minutes=35" in e for e in style.evidence)
    assert any("divergence[" in e for e in style.evidence)


def test_sentinel_no_llm():
    """纯规则：IntradaySentinel 不调用 LLM（§16.3）。"""
    agent = IntradaySentinel()
    assert not hasattr(agent, "llm") or agent.llm is None


# ─────────────── C8 Sentinel v2（审计 B5 / N-15 / O-26 / O-27 / N-14）──────────────

def _anomaly(symbol: str, name: str, count: int) -> SectorAnomaly:
    return SectorAnomaly(board_symbol=symbol, board_name=name, anomaly_count=count)


def test_b5_divergence_does_not_trigger():
    """B5：只给资金背离（+ 结构维度）→ style_shift=False（资金流不进触发）。"""
    alerts = IntradaySentinel().run(
        sector_anomalies=[_anomaly("881319", "半导体", 4)],
        size_bias_minutes=0,
        divergences=[FlowDivergence(code="板块半导体", name="半导体",
                                    type="price_up_flow_out", confirmed=True)],
    )
    assert alerts.style_shift is False
    # 结构维度单⚠ 仍生成（结构维度不受资金背离影响）
    kinds = [a.kind for a in alerts.alerts]
    assert STRUCTURE_ALERT in kinds
    assert STYLE_SHIFT not in kinds


def test_b5_size_bias_triggers_with_struct():
    """B5：size_bias≥30（纯行情）+ 结构维度 → style_shift=True。"""
    alerts = IntradaySentinel().run(
        sector_anomalies=[_anomaly("881319", "半导体", 4)],
        size_bias_minutes=35,
        divergences=[FlowDivergence(code="板块半导体", name="半导体",
                                    type="price_up_flow_out", confirmed=True)],
    )
    assert alerts.style_shift is True


def test_style_shift_confidence_computed_not_hardcoded():
    """N-15：STYLE_SHIFT 置信度按维度强度计算（强信号 ≥ 弱信号，非硬编码 1.0）。"""
    weak = IntradaySentinel().run(
        sector_anomalies=[_anomaly("881319", "半导体", 4)], size_bias_minutes=30,
    )
    strong = IntradaySentinel().run(
        sector_anomalies=[_anomaly("881319", "半导体", 4)], size_bias_minutes=60,
    )
    cw = next(a for a in weak.alerts if a.kind == STYLE_SHIFT).confidence
    cs = next(a for a in strong.alerts if a.kind == STYLE_SHIFT).confidence
    assert 0.0 < cw <= 1.0 and 0.0 < cs <= 1.0
    assert cs >= cw  # 强度越高，置信度越高


def test_detect_trend_accelerate():
    """O-26：实盘字段检测加速（封板早于昨日 + 30min 涨停≥5 + 量能≥昨日30%）。"""
    inputs = {
        "board_lock_time_earlier_than_yesterday": True,
        "limit_up_30m_delta": 3,
        "limit_up_now": 6,
        "amount_today_30m": 3000.0,
        "amount_yesterday_total": 8000.0,   # 3000/8000 = 37.5% ≥ 30%
    }
    alerts = IntradaySentinel().run(market_trend_inputs=inputs)
    assert ACCELERATE in {a.kind for a in alerts.alerts}
    assert alerts.market_trend == "accelerate"


def test_detect_trend_retreat():
    """O-26：实盘字段检测退潮（涨停环比降 + 炸板率升 + 高位股跌停）。"""
    inputs = {
        "limit_up_now": 40,
        "limit_up_yesterday": 60,           # 涨停环比降
        "fail_rate": 0.30,                  # 炸板率升 > 0.25
        "high_position_limit_down": 3,      # 高位股批量跌停
    }
    alerts = IntradaySentinel().run(market_trend_inputs=inputs)
    assert RETREAT in {a.kind for a in alerts.alerts}
    assert alerts.market_trend == "retreat"


def test_trap_for_watchlist_stock():
    """O-27：观察池标的（非持仓）也能触发诱多（范围 = 观察池 ∪ 持仓）。"""
    pts = _series(40.0, last_dev=0.035, vol_ratio=0.6)
    last = pts[-1]
    last["high"] = round(last["price"] * 1.03, 2)   # 长上影
    last["low"] = last["price"]
    flat = [{**p, "code": "600777"} for p in pts]    # 观察池内、非持仓
    alerts = IntradaySentinel().run(
        intraday=flat, breakout_ref=40.2,
        watchlist=["600777"], holdings=[{"code": "600588", "name": "用友网络"}],
    )
    assert BULL_TRAP in {a.kind for a in alerts.alerts}


def test_trap_per_stock_key_level():
    """N-14：按标的关键位（prev_high）判定，而非所有标的共用一个标量。"""
    pts_a = _series(40.0, last_dev=0.035, vol_ratio=0.6)
    la = pts_a[-1]; la["high"] = round(la["price"] * 1.03, 2); la["low"] = la["price"]
    pts_b = _series(200.0, last_dev=0.035, vol_ratio=0.6)
    lb = pts_b[-1]; lb["high"] = round(lb["price"] * 1.03, 2); lb["low"] = lb["price"]
    flat = [{**p, "code": "600588"} for p in pts_a] + [{**p, "code": "002371"} for p in pts_b]
    alerts = IntradaySentinel().run(
        intraday=flat,
        key_levels={
            "600588": KeyLevels(code="600588", prev_high=40.2),
            "002371": KeyLevels(code="002371", prev_high=206.5),
        },
        holdings=[{"code": "600588", "name": "用友网络"},
                  {"code": "002371", "name": "北方华创"}],
    )
    kinds = [a.kind for a in alerts.alerts]
    assert kinds.count(BULL_TRAP) == 2  # 两标的各按自身关键位触发诱多


def test_trap_second_condition_fake_breakout():
    """O-27：诱多第二条件（突破关键位但板块涨停不增 + 炸板率升）→ 假突破诱多。"""
    # 价格量能形态不满足第一条件（无量能萎缩），靠板块数据触发第二条件
    pts = _series(40.0, last_dev=0.02, vol_ratio=1.0)  # 量能不萎缩
    for p in pts:
        p["high"] = p["price"]
        p["low"] = p["price"]
    flat = [{**p, "code": "600588"} for p in pts]
    alerts = IntradaySentinel().run(
        intraday=flat, breakout_ref=39.5,
        holdings=[{"code": "600588", "name": "用友网络"}],
        limit_stats={"limit_up_delta": 0, "fail_rate": 0.30},  # 板块不确认
    )
    assert BULL_TRAP in {a.kind for a in alerts.alerts}
    fake = next(a for a in alerts.alerts if a.kind == BULL_TRAP)
    assert any("sector_limit_up_delta" in e for e in fake.evidence)


def test_accelerate_from_inputs_overrides_param():
    """O-26：有 market_trend_inputs 时以检测结果为准（覆盖外部传入 normal）。"""
    inputs = {"limit_up_now": 30, "limit_up_yesterday": 55,
              "fail_rate": 0.28, "high_position_limit_down": 2}
    alerts = IntradaySentinel().run(market_trend="normal", market_trend_inputs=inputs)
    assert alerts.market_trend == "retreat"


# ─────────────── TTradingAgent（纯规则，经风控）──────────────

def test_positive_t_at_low():
    """低点缩量企稳 → 正 T（buy）；仓位 ≤1/3、当日了结。"""
    intraday = {"600588": _series(40.0, last_dev=-0.04)}
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    assert isinstance(suggestion, TTradeSuggestion)
    assert suggestion.direction == "buy"
    assert suggestion.t_type == "positive"
    assert suggestion.position <= 1 / 3
    assert suggestion.settled_today is True
    assert suggestion.falsify  # 必设证伪


def test_reverse_t_at_high():
    """高点放量滞涨 → 反 T（sell）。"""
    intraday = {"600588": _series(40.0, last_dev=0.04)}
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    assert suggestion.direction == "sell"
    assert suggestion.t_type == "reverse"


def test_deviation_out_of_range():
    """偏离不在 3%–5% → 无建议。"""
    intraday = {"600588": _series(40.0, last_dev=0.10)}  # 10% 偏离
    suggestion, reason = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    assert suggestion is None
    assert "3%–5%" in reason


def test_volume_not_shrunk():
    """量能未衰减 → 无建议。"""
    intraday = {"600588": _series(40.0, last_dev=-0.04, vol_ratio=1.0)}  # 量能扩张
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    assert suggestion is None


def test_accelerate_no_reverse_t():
    """铁律：加速行情不做反 T。"""
    intraday = {"600588": _series(40.0, last_dev=0.04)}  # 高点 → 反T
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday,
                                        market_trend="accelerate")
    assert suggestion is None  # 偏离在 3%–5% 且量能已衰减，唯一阻因是加速铁律


def test_retreat_no_positive_t():
    """铁律：退潮行情不做正 T。"""
    intraday = {"600588": _series(40.0, last_dev=-0.04)}  # 低点 → 正T
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday,
                                        market_trend="retreat")
    assert suggestion is None  # 偏离在 3%–5% 且量能已衰减，唯一阻因是退潮铁律


def test_non_holding_no_t():
    """非持仓股不做 T。"""
    intraday = {"600000": _series(10.0, last_dev=0.04)}  # 不在持仓
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    assert suggestion is None


def test_to_trade_intent_risk_not_approved():
    """to_trade_intent 默认 risk_approved=False（须 R4 通过后才置 True）。"""
    intraday = {"600588": _series(40.0, last_dev=-0.04)}
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    intent = TTradingAgent.to_trade_intent(suggestion, "EVT-TEST")
    assert intent.risk_approved is False
    assert intent.signal_ref == "EVT-TEST"


def test_t_agent_no_llm():
    """纯规则：TTradingAgent 不调用 LLM（§16.3）。"""
    agent = TTradingAgent()
    assert not hasattr(agent, "llm") or agent.llm is None


# ─────────────── C9 TTradingAgent v2（O-28/N-12/N-13）──────────────

def test_scene2_leader_boarded_lag():
    """场景 2：龙头封板后中军缩量回踩（dev 在 −3%~0）→ 正 T。"""
    intraday = {"600588": _series(40.0, last_dev=-0.02)}  # 回踩 2%（场景 1 未达 3%）
    suggestion, _ = TTradingAgent().run(
        holdings=HOLDINGS, intraday=intraday, is_leader_boarded=True)
    assert suggestion is not None
    assert suggestion.direction == "buy"
    assert suggestion.t_type == "positive"
    assert suggestion.position <= 1 / 3


def test_scene3_key_level_third_test():
    """场景 3：关键位第三次测试（支撑回踩）+ 缩量 → 正 T（O-29）。"""
    intraday = {"600588": _series(40.0, last_dev=-0.06)}  # 偏离 6%（超场景 1/2 范围）
    key_levels = {"600588": KeyLevels(code="600588", open=40.0, tests_count=3)}
    suggestion, _ = TTradingAgent().run(
        holdings=HOLDINGS, intraday=intraday, key_levels=key_levels)
    assert suggestion is not None
    assert suggestion.direction == "buy"
    assert suggestion.t_type == "positive"


def test_scene3_key_level_pressure_reverse():
    """场景 3：关键位第三次测试（前高压力）+ 缩量 → 反 T。"""
    from kagent.agents.t_trading import TTradingAgent as _A
    from kagent.contracts.market import KeyLevels as _KL
    kl = _KL(code="600588", prev_high=38.0, tests_count=3)
    points = _series(40.0, last_dev=-0.06)  # 价 37.6 >= 前高 38？否 → 改前高为 37
    kl2 = _KL(code="600588", prev_high=37.0, tests_count=3)
    suggestion, _, _ = _A()._detect_key_level_test(
        {"code": "600588", "name": "用友", "avg_price": 40.0, "position_pct": 0.3},
        points, kl2, "normal")
    assert suggestion is not None
    assert suggestion.direction == "sell"
    assert suggestion.t_type == "reverse"


def test_confidence_selects_best_candidate():
    """N-12：选置信度最高者（偏离中值近 + 量能萎缩），非 position 最大者。"""
    holdings2 = [
        {"code": "600588", "name": "A", "avg_price": 40.0, "position_pct": 0.33},  # 偏离 3.5%（近边缘）
        {"code": "002371", "name": "B", "avg_price": 200.0, "position_pct": 0.30},  # 偏离 4%（中值）
    ]
    intraday = {
        "600588": _series(40.0, last_dev=-0.035),
        "002371": _series(200.0, last_dev=-0.04),
    }
    suggestion, _ = TTradingAgent().run(holdings=holdings2, intraday=intraday)
    assert suggestion is not None
    # 600588 近边缘（置信度低）但 position 大；002371 近中值（置信度高）
    assert TTradingAgent._confidence(-0.04, 0.6) > TTradingAgent._confidence(-0.035, 0.6)
    assert suggestion.code == "002371"


def test_position_pct_missing_no_suggestion():
    """N-13：position_pct 缺失 → 不生成建议（不默认 1/3）。"""
    intraday = {"999999": _series(10.0, last_dev=-0.04)}
    holdings_missing = [{"code": "999999", "name": "无仓位", "avg_price": 10.0}]
    suggestion, _ = TTradingAgent().run(holdings=holdings_missing, intraday=intraday)
    assert suggestion is None


def test_to_trade_intent_fields_complete():
    """C9：to_trade_intent 填全 §7.9 字段（target/event_id/type/size_ratio/must_close/falsify）。"""
    intraday = {"600588": _series(40.0, last_dev=-0.04)}
    suggestion, _ = TTradingAgent().run(holdings=HOLDINGS, intraday=intraday)
    intent = TTradingAgent.to_trade_intent(suggestion, "EVT-TEST")
    assert intent.type == "T_BUY"
    assert intent.target == {"code": "600588", "name": "用友网络"}
    assert intent.size_ratio == suggestion.position
    assert intent.must_close_today is True
    assert intent.falsify
    assert intent.event_id == "EVT-TEST"
    assert intent.signal_ref == "EVT-TEST"
    assert intent.risk_approved is False


# ─────────────── RiskAgent（R4 / R7，否决制）──────────────

def _t_intent(
    direction: str = "sell",
    size_ratio: float = 0.2,
    must_close_today: bool = True,
    type: str = "T_SELL",
) -> TradeIntent:
    return TradeIntent(
        code="600588", direction=direction, reason="做 T 测试",
        signal_ref="EVT-TEST", risk_approved=False,
        size_ratio=size_ratio, must_close_today=must_close_today, type=type,
        falsify="跌破关键位止损",
    )


def _risk_plan() -> ScenarioPlan:
    return ScenarioPlan(scenarios={})


def _risk_market(trend: str = "normal") -> MarketState:
    return MarketState(current_position=0.0, scenario="inline", trend=trend)


def test_risk_r4_over_position():
    """R4：做 T 仓位>1/3 → 拦截。"""
    verdict = RiskAgent().check(
        _t_intent(size_ratio=0.4), is_t_trade=True,
        data_quality="ok",
        plan=_risk_plan(), market=_risk_market(),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R4" for r in verdict.blocks)


def test_risk_r4_not_settled():
    """R4：未设当日了结 → 拦截。"""
    verdict = RiskAgent().check(
        _t_intent(must_close_today=False), is_t_trade=True,
        data_quality="ok",
        plan=_risk_plan(), market=_risk_market(),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R4" for r in verdict.blocks)


def test_risk_r4_pass():
    """R4 通过：仓位≤1/3 且当日了结。"""
    verdict = RiskAgent().check(
        _t_intent(size_ratio=0.3, must_close_today=True), is_t_trade=True,
        data_quality="ok",
        plan=_risk_plan(), market=_risk_market(),
    )
    assert verdict.passed is True


def test_risk_r7_accelerate_reverse():
    """R7：加速行情反 T → 拦截。"""
    verdict = RiskAgent().check(
        _t_intent("sell", type="T_SELL"), is_t_trade=True,
        data_quality="ok",
        plan=_risk_plan(), market=_risk_market(trend="accelerate"),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R7" for r in verdict.blocks)


def test_risk_r7_retreat_positive():
    """R7：退潮行情正 T → 拦截。"""
    verdict = RiskAgent().check(
        _t_intent("buy", type="T_BUY"), is_t_trade=True,
        data_quality="ok",
        plan=_risk_plan(), market=_risk_market(trend="retreat"),
    )
    assert verdict.passed is False
    assert any(r.rule_id == "R7" for r in verdict.blocks)


# ─────────────── JournalAgent（偏差 / 准确率，不生成阈值建议）──────────────

def test_journal_deviation_match():
    """偏差记录：符合预期（inline vs inline）。"""
    entry, records = JournalAgent().run(plan_scenario="inline", actual_scenario="inline")
    assert isinstance(entry, JournalEntry)
    assert isinstance(records[0], DeviationRecord)
    assert records[0].deviation == "符合预期"
    assert entry.verify_hit_rate is None  # 未统计


def test_journal_deviation_mismatch():
    """偏差记录：预案 vs 实际不符（inline vs above）。"""
    entry, records = JournalAgent().run(plan_scenario="inline", actual_scenario="above",
                                        execution_note="盘中风格切换",
                                        verify_hit_num=1, verify_total=3)
    assert "inline" in records[0].deviation and "above" in records[0].deviation
    assert entry.verify_hit_rate == round(1 / 3, 4)


def test_journal_no_threshold_suggestion():
    """铁律 §16.4.6：JournalAgent 不生成阈值建议。"""
    entry, _ = JournalAgent().run(plan_scenario="inline", actual_scenario="inline")
    assert "阈值" not in entry.summary
    assert "阈值" not in entry.deviation_narrative


def test_journal_cited_events():
    """引用 event_id（§16.4.6）。"""
    events = [
        {"event_id": "EVT-001", "agent": "IntradaySentinel", "type": "intraday", "conclusion": "style_shift"},
        {"event_id": "EVT-002", "agent": "TTradingAgent", "type": "t", "conclusion": "reverse"},
    ]
    entry, _ = JournalAgent().run(events=events, plan_scenario="inline", actual_scenario="inline")
    assert "EVT-001" in entry.cited_event_ids


# ─────────────── C10 JournalAgent v2（N-16/N-17/O-06）──────────────

def test_journal_actual_unknown_is_undefined():
    """N-16：实际档未知（actual_scenario=None）→ deviation="未定（数据缺失）"+ degraded。"""
    entry, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario=None, date="2026-11-26")
    assert records[0].deviation == "未定（数据缺失）"
    assert records[0].actual_scenario is None
    assert records[0].degraded is True
    assert entry.deviation_narrative  # 叙述非空


def test_journal_no_events_narrative_has_no_signal():
    """N-16：无事件日 → narrative 明确"当日无信号事件"（不得写"无"）。"""
    entry, _ = JournalAgent().run(plan_scenario="inline", actual_scenario="inline", date="2026-11-26")
    assert "当日无信号事件" in entry.deviation_narrative
    assert "引用事件 当日无信号事件" in entry.deviation_narrative


def test_journal_narrative_contains_event_id():
    """N-17：有事件 → narrative 含 ≥1 个 event_id。"""
    events = [{"event_id": "EVT-900", "agent": "IntradaySentinel",
               "type": "intraday", "conclusion": "style_shift"}]
    entry, _ = JournalAgent().run(
        events=events, plan_scenario="inline", actual_scenario="above",
        execution_note="盘中风格切换", date="2026-11-26")
    assert "EVT-900" in entry.deviation_narrative


def test_journal_summary_and_narrative_separated():
    """N-17：summary 与 deviation_narrative 分别取（不得返回同一段文本）。"""
    entry, _ = JournalAgent().run(
        plan_scenario="above", actual_scenario="below", date="2026-11-26")
    # 规则降级路径：summary 讲预案命中，deviation_narrative 讲偏差，二者不同
    assert entry.summary != entry.deviation_narrative


def test_journal_hypothesis_accuracy_stats():
    """N-16：hypothesis_accuracy 由规则统计（structure_correct + verify_point_hit_rate）。"""
    entry, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario="inline",
        verify_hit_num=2, verify_total=4,
        structure_actual="trend_continuation", structure_guess="trend_continuation",
        date="2026-11-26",
    )
    hyp = records[0].hypothesis_accuracy
    assert hyp["verify_point_hit_rate"] == round(2 / 4, 4)
    assert hyp["structure_correct"] is True


def test_journal_hypothesis_structure_mismatch():
    """结构判定不符 → structure_correct=False。"""
    _, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario="inline",
        structure_actual="chaos", structure_guess="trend_continuation",
        date="2026-11-26",
    )
    assert records[0].hypothesis_accuracy["structure_correct"] is False


def test_journal_threshold_proposal_from_stats():
    """O-06：炸板率连续 N 日偏离 → 阈值提案由规则统计生成（非 LLM）。"""
    _, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario="inline",
        fail_rate_history=[0.30, 0.32, 0.35], fail_rate_threshold=0.25, date="2026-11-26",
    )
    proposal_text = records[0].threshold_suggestion
    assert proposal_text and "炸板率" in proposal_text
    assert "阈值" in proposal_text


def test_journal_threshold_proposal_pending_not_effective():
    """O-06：阈值提案进 pending（approved_by=None）但人工采纳前不生效。"""
    entry, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario="inline",
        fail_rate_history=[0.30, 0.32, 0.35], fail_rate_threshold=0.25, date="2026-11-26",
    )
    # 提案未采纳：summary 不宣称阈值已调整，记录仅带建议文本
    assert "阈值" not in entry.summary
    assert records[0].threshold_suggestion  # 待确认建议已落记录
    # 规则不写生效阈值（无 upsert）：阈值提案需人工采纳后才生效


def test_journal_threshold_not_generated_when_insufficient():
    """O-06：不足 N 日（<3）→ 不生成阈值提案。"""
    _, records = JournalAgent().run(
        plan_scenario="inline", actual_scenario="inline",
        fail_rate_history=[0.30, 0.32], fail_rate_threshold=0.25, date="2026-11-26",
    )
    assert records[0].threshold_suggestion == ""


def test_journal_threshold_proposal_is_contract():
    """O-06：提案为 ThresholdProposal 契约（approved_by=None）。"""
    from kagent.agents.journal import JournalAgent as _J
    proposal = _J._generate_threshold_proposal([0.30, 0.32, 0.35], 0.25, "2026-11-26")
    assert isinstance(proposal, ThresholdProposal)
    assert proposal.approved_by is None
    assert proposal.direction == "raise"


# ─────────────── Orchestrator 节点集成 ───────────────

def test_node_intraday_style_shift_risk_halt():
    """node_intraday：双维度 STYLE_SHIFT → risk_halt=True。"""
    state = {
        "trade_date": "2026-11-22",
        "sector_anomalies": [SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=4)],
        "divergences": [FlowDivergence(code="板块半导体", name="半导体",
                                       type="price_up_flow_out", confirmed=True)],
        "size_bias_minutes": 35,
        "holdings": [{"code": "600588", "name": "用友网络"}],
        "market_trend": "normal",
    }
    out = node_intraday(state)
    assert out.get("risk_halt") is True
    assert out.get("phase") == "INTRADAY"


def test_node_intraday_struct_alert_no_halt():
    """node_intraday：单维度结构⚠ → 不冻结。"""
    state = {
        "trade_date": "2026-11-23",
        "sector_anomalies": [SectorAnomaly(board_symbol="881319", board_name="半导体", anomaly_count=3)],
        "size_bias_minutes": 5,
        "holdings": [{"code": "600588", "name": "用友网络"}],
        "market_trend": "normal",
    }
    out = node_intraday(state)
    assert not out.get("risk_halt")  # 单维度结构⚠ 不冻结（未设 risk_halt 键）


def test_node_t_window_risk_approved():
    """node_t_window：R4 通过 → trade_intent.risk_approved=True。"""
    state = {
        "trade_date": "2026-11-20",
        "holdings": HOLDINGS,
        "intraday": {"600588": _series(40.0, last_dev=-0.04)},
        "market_trend": "normal",
        "is_leader_boarded": True,
    }
    out = node_t_window(state)
    intent = out.get("trade_intent")
    assert intent is not None
    assert intent["risk_approved"] is True  # R4 通过


def test_node_t_window_no_holdings():
    """node_t_window：无持仓 → 跳过（无 trade_intent）。"""
    out = node_t_window({"trade_date": "2026-11-20", "holdings": [], "intraday": {}})
    assert "trade_intent" not in out


def test_node_close_journal_and_deviation():
    """node_close：生成 journal_entry + deviation_records。"""
    state = {
        "trade_date": "2026-11-20",
        "signal_events": [],
        "plan_scenario": "inline",
        "actual_scenario": "inline",
        "execution_note": "",
        "verify_hit_num": 2,
        "verify_total": 2,
    }
    out = node_close(state)
    assert out.get("phase") == "CLOSE"
    assert out["journal_entry"]["verify_hit_rate"] == 1.0
    assert out["deviation_records"][0]["deviation"] == "符合预期"


# ─────────────── 影子运行 5 日（端到端 DoD）──────────────

def test_shadow_run_5_days_dod():
    """§9 DoD：5 日影子运行无未捕获异常、偏差完整率 100%。"""
    from shadow_run.runner import run_shadow

    report = run_shadow()
    summary = report.to_dict()["summary"]
    assert summary["total_days"] == 5
    assert summary["no_uncaught_exceptions"] is True
    assert summary["deviation_complete_rate"] == 1.0


def test_shadow_style_shift_only_dual_dimension():
    """§9 DoD：风格变换仅双维度触发（仅 Day3 2026-11-22）。"""
    from shadow_run.runner import run_shadow

    report = run_shadow()
    assert report.style_shift_days == ["2026-11-22"]
    assert report.risk_halt_days == ["2026-11-22"]


def test_shadow_all_t_trades_through_risk():
    """§9 DoD：做 T 100% 经风控（每笔 trade_intent 的 risk_approved 经 R4 裁决）。"""
    from shadow_run.runner import run_shadow

    report = run_shadow()
    for day in report.days:
        if day.trade_intent is not None:
            # 经风控通过后才置 True；若被 R4/R7 拦截则 risk_halt=True 且无 trade_intent
            assert day.trade_intent["risk_approved"] is True
    assert report.to_dict()["summary"]["all_t_trade_through_risk"] is True


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))








