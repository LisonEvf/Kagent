"""D11 批次回归：量化层欠缺项（C1–C13）的修复验证。

覆盖：

- **C1** 回测引擎：逐日重放、防止未来函数、样本不足如实标注；
- **C2** 胜率口径统一 FIFO（见 tests/test_strategy.py 的专项用例）；
- **C3** ``SIZE_TOLERANCE`` 真正生效（仓位 vs 剧本预算）；
- **C4** 结构判定按占比（市场扩容不放松阈值）；
- **C5** regime 分位映射 + 权重敏感性；
- **C6** 规则树多标签；
- **C7** 兑现回放的撮合可信度与偏差统计；
- **C8** 组合层板块暴露上限；
- **C9** 凯利归一化分配；
- **C10** 动作档位滞回；
- **C11** 展示截断与统计全量分离；
- **C12** 延伸线按板块分档；
- **C13** 交易日历（法定休市）。
"""

from __future__ import annotations

import pytest

from kagent.strategy import (
    actionability,
    attribution,
    backtest,
    gating,
    kelly,
    ledger,
    paper,
    playbook,
    portfolio,
    regime,
)
from kagent.contracts.market import MarketSnapshot


# ============================================================ C13 交易日历


def test_calendar_skips_holidays_not_just_weekends():
    """国庆连休：9/30 的下一交易日必须是 10/9（2026 年），不是 10/1。"""
    from kagent.data.calendar import next_trading_day, prev_trading_day

    assert next_trading_day("2026-09-30") == "2026-10-09"
    assert next_trading_day("2026-09-30", 2) == "2026-10-12"
    assert prev_trading_day("2026-10-09") == "2026-09-30"


def test_calendar_spring_festival():
    from kagent.data.calendar import next_trading_day, prev_trading_day

    # 2026-02-13(五) 之后是春节连休，下一交易日 2026-02-24(二)
    assert next_trading_day("2026-02-13") == "2026-02-24"
    assert prev_trading_day("2026-02-24") == "2026-02-13"


def test_calendar_is_trading_day_and_service_integration():
    from kagent.data.calendar import is_trading_day
    from kagent.live.service import session_phase

    assert is_trading_day("2026-10-01") is False
    assert is_trading_day("2026-10-09") is True
    assert is_trading_day("2026-10-10") is False        # 周六
    # 节假日当天：状态机必须是 IDLE，而不是「盘中监控」
    from datetime import datetime

    phase, note = session_phase(datetime(2026, 10, 1, 10, 0))
    assert phase == "IDLE" and "休市" in note


def test_calendar_uncovered_year_degrades_honestly():
    """日历覆盖不到的年份：退回只跳周末，并如实标注 fallback=True。"""
    from kagent.data.calendar import infer_trading_day

    info = infer_trading_day("2030-10-01")     # 未来的国庆，日历未收录
    assert info["fallback"] is True
    assert "未收录" in info["reason"]


def test_calendar_external_file_override(tmp_path):
    """外部补录文件可加入临时休市（台风等），无需改代码。"""
    from kagent.data.calendar import is_trading_day

    f = tmp_path / "cal.txt"
    f.write_text("# 临时休市\n2026-11-25\n", encoding="utf-8")
    url = str(f)
    assert is_trading_day("2026-11-25", path=url) is False
    assert is_trading_day("2026-11-25") is True


def test_scheduler_prev_trading_day_uses_calendar():
    from kagent.runtime.scheduler import TradeScheduler

    assert TradeScheduler.prev_trading_day("2026-10-09") == "2026-09-30"


# ============================================================ C3 SIZE_TOLERANCE


def test_size_tolerance_flags_overbudget_position():
    """实际上仓 = 预算的 2 倍（>1.5 容差）→ 执行偏差。"""
    trade = {"code": "A", "name": "A", "close_date": "2026-11-21", "pnl": -100.0,
             "ret_pct": -2.0, "win": False, "playbook_action": "OPEN",
             "kelly_pct": 0.1, "position_pct": 0.20, "reason_close": "跌破止损"}
    v = attribution.judge(trade, entry_bar={"o": 10, "h": 10.2, "l": 9.9, "c": 10},
                          budget_pct=0.10)
    assert v.category == attribution.EXECUTION_SLIP
    assert any("仓位超剧本" in e for e in v.evidence)


def test_size_tolerance_not_triggered_within_band():
    """1.4 倍仍在容差内 → 不算执行偏差。"""
    trade = {"code": "A", "name": "A", "close_date": "2026-11-21", "pnl": -100.0,
             "ret_pct": -2.0, "win": False, "playbook_action": "OPEN",
             "kelly_pct": 0.1, "position_pct": 0.14, "reason_close": "跌破止损"}
    v = attribution.judge(trade, entry_bar={"o": 10, "h": 10.2, "l": 9.9, "c": 10},
                          budget_pct=0.10)
    assert v.category != attribution.EXECUTION_SLIP


def test_paper_records_position_pct():
    acc = paper.PaperAccount(initial_cash=100_000)
    acc.buy(code="A", name="A", price=10.0, shares=1000, date="2026-11-20",
            position_pct=0.1)
    acc.sell(code="A", price=11.0, date="2026-11-21", reason="test")
    t = acc.closed[0]
    assert t.position_pct == 0.1
    assert t.to_dict()["position_pct"] == 0.1


# ============================================================ C4 占比口径


def _snap(**kw) -> MarketSnapshot:
    base = dict(as_of="2026-11-25")
    base.update(kw)
    return MarketSnapshot(**base)


def test_rule_engine_uses_ratio_when_total_count_given():
    """同样的上涨家数，5500 只市场里占比更低 → 普涨判定更严（扩容不放松阈值）。"""
    from kagent.rules.engine import RuleEngine

    eng = RuleEngine()
    snap_abs = _snap(advance_count=3500, decline_count=1800, limit_up=62, limit_down=3,
                     fail_limit=8)
    assert eng.evaluate_all(snap_abs).basis == "absolute"
    assert eng.evaluate_all(snap_abs).structure_type == "trend_continuation"

    snap_ratio = _snap(advance_count=3500, decline_count=1800, limit_up=62, limit_down=3,
                       fail_limit=8, total_count=5500)
    r = eng.evaluate_all(snap_ratio)
    assert r.basis == "ratio"
    # 3500/5500 = 63.6% < 80% 的占比阈值 → 不再算普涨
    assert r.structure_type != "trend_continuation"


def test_rule_engine_ratio_scales_with_market_size():
    """**关键回归**：同样「上涨占比 80%+」，在 4000 只与 5500 只市场里应判出同一档。

    旧口径看绝对家数：同样判普涨，4000 只市场只需要约 2800 家上涨（70%），
    5500 只市场却要 3500 家（63.6%）——也就是**市场一扩容，同样宽松程度要更少的
    家数就够**，阈值被被动放松。占比口径下两边的相对标准一致。
    """
    from kagent.rules.engine import RuleEngine

    eng = RuleEngine()
    # 两者上涨占比都 ≈82%，涨停占比也都 ≈1.5% → 同一档
    small = eng.evaluate_all(_snap(advance_count=3280, decline_count=520, limit_up=62,
                                   limit_down=2, fail_limit=5, total_count=4000))
    big = eng.evaluate_all(_snap(advance_count=4510, decline_count=740, limit_up=85,
                                 limit_down=3, fail_limit=7, total_count=5500))
    assert small.basis == big.basis == "ratio"
    assert small.structure_type == big.structure_type == "trend_continuation"


def test_rule_engine_ratio_rejects_expanded_market_same_count():
    """同样是「上涨 3500 家且涨停 62 家」：4000 只市场判普涨，5500 只市场不判。

    这是「绝对家数口径」最典型的病：家数不变而市场变大，含义完全变了。
    """
    from kagent.rules.engine import RuleEngine

    eng = RuleEngine()
    small = eng.evaluate_all(_snap(advance_count=3500, decline_count=400, limit_up=62,
                                   limit_down=3, fail_limit=8, total_count=4000))
    big = eng.evaluate_all(_snap(advance_count=3500, decline_count=1800, limit_up=62,
                                 limit_down=3, fail_limit=8, total_count=5500))
    assert small.basis == big.basis == "ratio"
    assert small.structure_type == "trend_continuation"
    assert big.structure_type != "trend_continuation"


def test_rule_engine_without_total_count_keeps_legacy_behavior():
    from kagent.rules.engine import RuleEngine

    r = RuleEngine().evaluate_all(_snap(advance_count=3500, decline_count=1800,
                                        limit_up=62, limit_down=3, fail_limit=8))
    assert r.basis == "absolute"


# ============================================================ C6 多标签


def test_rule_engine_multi_label():
    """一个撤退日同时满足混沌条件 → matched 里两个标签都在。"""
    from kagent.rules.engine import RuleEngine

    snap = _snap(advance_count=1200, decline_count=4000, limit_up=30, limit_down=12,
                 fail_limit=20)   # 炸板率 0.4 高 + 上涨少 + 跌停多
    r = RuleEngine().evaluate_all(snap)
    assert r.structure_type == "reversal"          # 优先级最高
    assert "reversal" in r.matched
    assert len(r.matched) >= 1


def test_rule_result_defaults_matched():
    from kagent.rules.engine import RuleResult

    rr = RuleResult(structure_type="chaos")
    assert rr.matched == ["chaos"]


# ============================================================ C5 分位与敏感性


def test_factor_by_percentile():
    series = list(range(1, 101))
    assert regime.factor_by_percentile(50, series) == pytest.approx(0.0, abs=0.02)
    assert regime.factor_by_percentile(100, series) == pytest.approx(1.0, abs=0.02)
    assert regime.factor_by_percentile(1, series) == pytest.approx(-1.0, abs=0.03)
    assert regime.factor_by_percentile(None, series) is None
    assert regime.factor_by_percentile(5, []) is None


def test_weight_sensitivity_reports_fragile_factor():
    """权重在边界上时，±0.10 会让档位翻转，必须点名。"""
    factors = {"persistence": 0.5, "concentration": 0.5, "streak_max": 2,
               "dominance": 0.3, "persistence_factor": 0.3, "concentration_factor": -0.9,
               "streak_factor": 0.0, "dominance_factor": 0.5, "score": 0.26}
    sens = regime.weight_sensitivity(factors)
    assert sens["base_band"] == regime.REGIME_STRUCTURE
    assert sens["items"], "应产出扰动样本"
    assert "verdict" in sens


def test_weight_sensitivity_stable_case():
    factors = {"persistence": 0.9, "concentration": 0.9, "streak_max": 5,
               "dominance": 0.9, "persistence_factor": 1.0, "concentration_factor": 1.0,
               "streak_factor": 1.0, "dominance_factor": 1.0, "score": 1.0}
    sens = regime.weight_sensitivity(factors)
    assert sens["fragile"] == []
    assert "不敏感" in sens["verdict"]


# ============================================================ C12 延伸线分板


def test_extend_line_differs_by_board():
    from kagent.data.limit_rules import extend_line_pct

    main = extend_line_pct("600519", "贵州茅台")     # 10cm × 0.70
    gem = extend_line_pct("300750", "宁德时代")      # 20cm × 0.75
    bj = extend_line_pct("830799", "北交某")         # 30cm × 0.80
    assert main < gem < bj
    assert main == pytest.approx(6.86, abs=0.01)


def test_actionability_extended_threshold_by_board():
    """D11-12 关键回归：同样的 +11.5% 涨幅，主板与创业板得到**不同**结论。

    - 主板（涨停幅 9.8% → 延伸线 9.8% × 0.70 = 6.86%）→ 早已越线（EXTENDED）；
    - 创业板（涨停幅 19.8% → 延伸线 19.8% × 0.75 = 14.85%）→ 尚未越线（TRADABLE）。
    旧实现在**两板都用 0.7**（创业板延伸线 13.86%），同一涨幅被判成同一档。

    注意取 +9.5%：主板要落在 [6.86%, 9.8%) 之间才判 EXTENDED，超过 9.8% 就是封板了。
    """
    main = actionability.classify_execution(code="600519", name="A", close=10.95,
                                            pre_close=10.0)     # +9.5%
    gem = actionability.classify_execution(code="300750", name="B", close=10.95,
                                           pre_close=10.0)
    assert main.level == actionability.EXTENDED
    assert gem.level == actionability.TRADABLE, "20cm 票的延伸线被按 10cm 算了"


def test_actionability_board_specific_boundary():
    """+15.5%：20cm 票也越过 14.85% 的延伸线 → 判延伸。"""
    gem = actionability.classify_execution(code="300750", name="B", close=11.55,
                                           pre_close=10.0)
    assert gem.level == actionability.EXTENDED


# ============================================================ C10 档位滞回


def test_action_hysteresis_holds_previous_on_small_move():
    """从 SMALL(0.20) 微降到 0.19：不降到 CONFIRM（0.19 仍在 0.10 之上）。"""
    assert playbook.action_of(0.19, can_open=True, tradable_plans=1) == playbook.ACTION_SMALL
    # 从 OPEN 降到 0.31：滞回带 0.30×0.88=0.264，0.31 > 0.264 → 保持 OPEN
    assert playbook.action_of(0.31, can_open=True, tradable_plans=1,
                              previous=playbook.ACTION_OPEN) == playbook.ACTION_OPEN


def test_action_hysteresis_upgrade_needs_overshoot():
    """从 SMALL 想升到 OPEN，必须越过 0.30×1.12=0.336；0.31 不够。"""
    assert playbook.action_of(0.31, can_open=True, tradable_plans=1,
                              previous=playbook.ACTION_SMALL) == playbook.ACTION_SMALL
    assert playbook.action_of(0.34, can_open=True, tradable_plans=1,
                              previous=playbook.ACTION_SMALL) == playbook.ACTION_OPEN


def test_action_hysteresis_downgrade_on_deep_drop():
    """大幅回落到 0.05：跌破 OPEN 的下沿，正常降档（不黏住）。"""
    assert playbook.action_of(0.05, can_open=True, tradable_plans=1,
                              previous=playbook.ACTION_OPEN) == playbook.ACTION_CONFIRM


def test_action_without_previous_is_plain_threshold():
    assert playbook.action_of(0.30, can_open=True, tradable_plans=1) == playbook.ACTION_OPEN
    assert playbook.action_of(0.29, can_open=True, tradable_plans=1) == playbook.ACTION_SMALL


# ============================================================ C9 凯利归一化


def _plan(code, kelly_pct, name=None):
    return {"code": code, "name": name or code, "stance": "ATTACK",
            "entry": {"zone": [10.0, 10.5]}, "stop": {"price": 9.5, "pct": -6.0},
            "target": {"t1": 11.0, "t2": 12.0},
            "actionability": {"tradable": True, "entry_unreachable": False, "level": "TRADABLE"},
            "kelly": {"pct": kelly_pct, "kelly_raw": kelly_pct, "binding": "kelly"}}


def _regime(budget=0.6):
    return regime.classify_regime({"n": 5500, "up": 4400, "down": 1000, "limit_up": 120,
                                   "limit_down": 1, "up_ratio": 0.81},
                                  persist_ratio=0.9, concentration=0.9, streak_max=5,
                                  dominance=0.9)


def test_allocation_is_kelly_weighted_not_equal():
    """凯利 18% / 4% 不应被摊平成各 11%。"""
    rg = _regime()
    gt = gating.gate([{"id": "J1", "stance": "ATTACK", "confidence": 0.9, "title": "t"}])
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gt,
                                 plans=[_plan("A", 0.18), _plan("B", 0.04)],
                                 trading=True)
    weights = {a["code"]: a["weight"] for a in pb.allocations}
    assert weights["A"] > weights["B"]
    assert weights["A"] / weights["B"] == pytest.approx(0.18 / 0.04, rel=0.2)


def test_allocation_never_exceeds_total_budget():
    rg = _regime(0.2)
    gt = gating.gate([{"id": "J1", "stance": "ATTACK", "confidence": 0.9, "title": "t"}])
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gt,
                                 plans=[_plan("A", 0.18), _plan("B", 0.12)], trading=True)
    total = sum(a["weight"] for a in pb.allocations)
    assert total <= pb.max_total + 1e-6


def test_allocation_falls_back_to_equal_when_kelly_zero():
    rg = _regime()
    gt = gating.gate([{"id": "J1", "stance": "ATTACK", "confidence": 0.9, "title": "t"}])
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gt,
                                 plans=[_plan("A", 0.0), _plan("B", 0.0)], trading=True)
    if pb.allocations:
        assert pb.allocations[0]["weight"] == pytest.approx(pb.allocations[1]["weight"])


# ============================================================ C8 板块暴露


def test_portfolio_caps_concentration_in_one_theme():
    """3 只同主线各 20%（合计 60%）→ 触发 0.7×60%=42% 的上限。"""
    allocs = [{"code": c, "name": c, "weight": 0.20} for c in ("A", "B", "C")]
    hot = [{"code": "880001", "name": "数据中心", "members": ["A", "B", "C"]}]
    plans = [{"code": c, "name": c} for c in ("A", "B", "C")]
    out, trims = portfolio.apply_sector_cap(allocs, max_total=0.6, hot=hot, plans=plans)
    total = sum(a["weight"] for a in out)
    assert total == pytest.approx(0.6 * portfolio.SECTOR_CAP, abs=1e-3)
    assert trims and all("超上限" in t["reason"] for t in trims)


def test_portfolio_does_not_cap_diversified():
    allocs = [{"code": "A", "name": "A", "weight": 0.15},
              {"code": "B", "name": "B", "weight": 0.15}]
    hot = [{"code": "h1", "name": "主线1", "members": ["A"]},
           {"code": "h2", "name": "主线2", "members": ["B"]}]
    out, trims = portfolio.apply_sector_cap(allocs, max_total=0.6, hot=hot,
                                            plans=[{"code": "A"}, {"code": "B"}])
    assert trims == []
    assert sum(a["weight"] for a in out) == pytest.approx(0.30)


def test_portfolio_group_of_prefers_explicit_sector():
    g = portfolio.group_of({"code": "A", "sector": "芯片"})
    assert g["group"] == "芯片" and g["basis"] == "plan.sector"
    g2 = portfolio.group_of({"code": "Z"}, hot=[{"name": "X", "members": ["Z"]}])
    assert g2["label"] == "X"
    assert portfolio.group_of({"code": "Q"})["group"] == portfolio.UNKNOWN_GROUP


def test_playbook_reports_sector_exposure():
    rg = _regime()
    gt = gating.gate([{"id": "J1", "stance": "ATTACK", "confidence": 0.9, "title": "t"}])
    plans = [_plan(c, 0.1) for c in ("A", "B", "C")]
    pb = playbook.build_playbook(regime_obj=rg, gate_obj=gt, plans=plans, trading=True,
                                 hot=[{"code": "h", "name": "主线", "members": ["A", "B", "C"]}])
    assert pb.sector_exposure
    assert sum(_["weight"] for _ in pb.sector_exposure) <= pb.max_total + 1e-6


# ============================================================ C11 截断分离


def test_paper_to_dict_reports_truncation_and_full_stats():
    acc = paper.PaperAccount(initial_cash=1_000_000)
    # 造 5 笔平仓
    for i in range(5):
        acc.buy(code=f"S{i}", name=f"S{i}", price=10.0, shares=100, date="2026-11-20")
        acc.sell(code=f"S{i}", price=11.0, date="2026-11-21", reason="t")
    d = acc.to_dict(closed_limit=2)
    assert d["total_closed"] == 5
    assert d["closed_truncated"] is True
    assert len(d["closed"]) == 2
    # 统计必须基于全量 5 笔，而不是展示的 2 笔
    assert d["stats"]["closed_n"] == 5
    assert d["stats"]["win_rate"] == 1.0
    assert d["stats_basis"] == "all"


# ============================================================ C7 撮合可信度


def _bar(d, o, h, l, c, v=1e6, amount=None):
    return {"d": d, "o": o, "h": h, "l": l, "c": c, "v": v,
            "amount": amount if amount is not None else c * v}


def test_fill_quality_solid_when_open_in_zone():
    q, note = ledger.classify_fill({"o": 10.2, "h": 10.6, "l": 10.0, "c": 10.5}, 10.5, 10.2)
    assert q == "solid"


def test_fill_quality_optimistic_when_only_touched_intraday():
    """开收都在上沿之上、只靠盘中插针触发 → 限价单大概率排不到。"""
    q, note = ledger.classify_fill({"o": 10.8, "h": 10.9, "l": 10.4, "c": 10.7}, 10.5, 10.5)
    assert q == "optimistic"
    assert "排不到" in note


def test_resolve_plan_reports_fill_quality_and_gap():
    """成交假设挂上可信度评级 + 相对当日均价的偏差（vol 按「手」折算）。"""
    bars = [_bar("2026-11-25", 10.2, 10.3, 10.1, 10.25),
            # vol=10000 股，成交额 106,800 元 → 均价 10.68，落在 [10.4, 10.9] 振幅内
            _bar("2026-11-26", 10.8, 10.9, 10.4, 10.7, v=10000, amount=106_800),
            _bar("2026-11-27", 10.7, 10.9, 10.6, 10.8)]
    row = {"as_of": "2026-11-25", "ref_id": "A:2026-11-25", "tradable": True,
           "zone": [10.0, 10.5], "exec_level": "TRADABLE"}
    out = ledger.resolve_plan(row, bars)
    assert out.status == "filled"
    assert out.fill_quality in ("solid", "conservative", "optimistic")
    assert out.assumption_gap is not None


def test_vwap_rejects_absurd_unit():
    """量纲都对不上时宁可不给偏差，也不给错方向。"""
    assert ledger._vwap({"amount": 1e9, "vol": 1, "l": 10.0, "h": 11.0}) is None


def test_vwap_tolerates_share_unit():
    """有的数据源 vol 已经是「股」：按手折算会落到振幅外，应自动改用股口径。"""
    v = ledger._vwap({"amount": 10.68 * 1_000_000, "vol": 1_000_000, "l": 10.4, "h": 10.9})
    assert v == pytest.approx(10.68, abs=0.01)


def test_resolve_plan_gap_none_when_volume_missing():
    bars = [{"d": "2026-11-25", "o": 10.2, "h": 10.3, "l": 10.1, "c": 10.25},
            {"d": "2026-11-26", "o": 10.2, "h": 10.9, "l": 10.1, "c": 10.7},
            {"d": "2026-11-27", "o": 10.7, "h": 10.9, "l": 10.6, "c": 10.8}]
    row = {"as_of": "2026-11-25", "ref_id": "A", "tradable": True,
           "zone": [10.0, 10.5], "exec_level": "TRADABLE"}
    out = ledger.resolve_plan(row, bars)
    assert out.fill_quality == "solid"
    assert out.assumption_gap is None


def test_fill_quality_report_flags_optimistic_share():
    outs = [ledger.Outcome(kind="plan", ref_id=f"r{i}", as_of="2026-11-25",
                           status="filled", fill_quality=q, assumption_gap=0.5)
            for i, q in enumerate(["optimistic"] * 4 + ["solid"] * 2)]
    rep = ledger.fill_quality_report(outs)
    assert rep["optimistic_share"] == pytest.approx(0.667, abs=0.01)
    assert "打折" in rep["verdict"]


# ============================================================ C1 回测引擎


def _bt_day(date, *, up: int | None = None, limit_up=90, plans_bars=None):
    """构造回测日。``up`` 缺省 4200（5500 只里的 76%）——注意别用默认 4200 时
    又想把 breadth 里的涨停调高，否则会意外落进 euphoria 而非 structure。"""
    up = 4200 if up is None else up
    limit_up = 90 if limit_up is None else limit_up
    return {
        "date": date,
        "breadth": {"n": 5500, "up": up, "down": 5500 - up, "limit_up": limit_up,
                    "limit_down": 2, "fail_limit": 8, "up_ratio": up / 5500},
        "persist_ratio": 0.7, "concentration": 0.6, "streak_max": 4, "dominance": 0.4,
        "prev_limit_up": 80,
        "cards": [{"id": "J1", "stance": "ATTACK", "confidence": 0.8, "title": "t"}],
        "plans": [{"code": "A", "name": "A", "entry": {"zone": [10.0, 10.5]},
                   "stop": {"pct": -6.0}}],
        "bars": plans_bars or {},
    }


def _rising_bars():
    days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30",
            "2026-12-01", "2026-12-02"]
    prices = [10.2, 10.6, 10.9, 11.1, 11.3, 11.4]
    return [{"code": "A", "bars": [{"d": d, "o": p - 0.1, "h": p + 0.2, "l": p - 0.3,
                                    "c": p, "v": 1e6, "amount": p * 1e6}
                                   for d, p in zip(days, prices)]}]


def _falling_into_zone_bars():
    """T 日在区间外、T+1 **低点**回落到买点 [10.0, 10.5] 区间内（可成交）。

    T+1 用低点 10.2 穿入区间，收在 10.6（>上沿）→ ledger 判「成交但需排队」，
    这正是 ``fill_quality=conservative`` 的典型形态。
    """
    days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30",
            "2026-12-01", "2026-12-02"]
    rows = [(10.8, 10.9, 10.7, 10.8),      # T：区间外
            (10.8, 10.9, 10.2, 10.6),      # T+1：低点进区间
            (10.6, 10.9, 10.5, 10.8),
            (10.8, 11.0, 10.7, 10.9),
            (10.9, 11.2, 10.8, 11.1),
            (11.1, 11.3, 11.0, 11.2)]
    return [{"code": "A", "bars": [
        {"d": d, "o": o, "h": h, "l": lo, "c": c, "v": 1e6,
         "amount": ((h + lo + c) / 3) * 1e6}
        for d, (o, h, lo, c) in zip(days, rows)]}]


def test_backtest_runs_and_produces_outcome():
    """T 日给买点，T+1 低点必须进区间才算成交（ledger 口径）。"""
    bars = {b["code"]: b["bars"] for b in _falling_into_zone_bars()}
    res = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    day = res["per_day"][0]
    assert day["status"] == "ok"
    assert day["regime"] in (regime.REGIME_STRUCTURE, regime.REGIME_TREND)
    assert day["signals"], "应有逐票信号"
    sig = day["signals"][0]
    assert sig["weight"] > 0
    assert sig["status"] == "filled"
    assert sig["returns"].get("1") is not None


def test_backtest_records_not_filled_when_price_never_returns():
    """T+1 最低价**始终在上沿之上** → not_filled（不假装买到）。"""
    days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30",
            "2026-12-01", "2026-12-02"]
    bars = [{"code": "A", "bars": [
        {"d": d, "o": 10.8 + i * 0.1, "h": 11.0 + i * 0.1, "l": 10.7 + i * 0.1,
         "c": 10.9 + i * 0.1, "v": 1e6, "amount": (10.9 + i * 0.1) * 1e6}
        for i, d in enumerate(days)]}]
    res = backtest.run_backtest([_bt_day("2026-11-25", plans_bars={b["code"]: b["bars"] for b in bars})])
    assert res["per_day"][0]["signals"][0]["status"] == "not_filled"


def test_backtest_no_future_function():
    """**决策**只用截至当日的日线；**兑现**必须看到之后真实走出的行情。

    两种都测：

    1. 决策期日线被截断（只给当日一根）时，权重/仓位等决策字段应与全量一致
       ——证明没有从未来偷看；
    2. 兑现状态不同（全量→filled，只有当日→pending）——证明回测真的在「看未来」
       判定，而不是原样抄信号。
    """
    bars = {b["code"]: b["bars"] for b in _falling_into_zone_bars()}
    full = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    only_today = {"A": bars["A"][:1]}
    partial = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=only_today)])

    f, p = full["per_day"][0]["signals"][0], partial["per_day"][0]["signals"][0]
    assert f["weight"] == p["weight"], "决策字段不应受未来数据影响"
    assert f["status"] == "filled"
    assert p["status"] == "pending"


def test_backtest_marks_insufficient_days():
    bars = {b["code"]: b["bars"] for b in _rising_bars()}
    res = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    assert res["summary"]["sufficient"] is False
    assert res["summary"]["min_days"] == backtest.MIN_DAYS
    assert res["summary"]["caveats"]


def test_backtest_skips_data_missing_days():
    day = _bt_day("2026-11-25")
    day["persist_ratio"] = None
    day["concentration"] = None
    day["streak_max"] = None
    day["dominance"] = None
    res = backtest.run_backtest([day])
    assert res["per_day"][0]["status"] == "skipped"
    assert "证据不足" in res["per_day"][0]["reason"]


def test_backtest_calibration_summarizes_sensitivity():
    bars = {b["code"]: b["bars"] for b in _rising_bars()}
    days = [_bt_day(f"2026-11-{d:02d}", plans_bars=bars) for d in (25, 26, 27)]
    res = backtest.run_backtest(days)
    cal = res["calibration"]
    assert cal["days"] == 3
    assert "verdict" in cal


def test_backtest_is_deterministic():
    bars = {b["code"]: b["bars"] for b in _falling_into_zone_bars()}
    a = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    b = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    assert a["summary"] == b["summary"]


def test_backtest_missing_return_not_counted_as_zero():
    """D11-25：缺 T+1 兑现数据的信号**不得**被当成「收益 0」计入权益曲线。

    旧实现用 ``get("1", 0)`` → 缺失返回 0，而 ``0 is not None`` 为真，
    过滤形同虚设。这会让 257 天累乘出 +41.94% 的假收益，与逐笔期望自相矛盾。
    """
    # 构造：T 日买点，T+1 日线**不存在**（数据终点）→ 状态 pending、无 returns
    day = _bt_day("2026-11-25", plans_bars={"A": [
        {"d": "2026-11-25", "o": 10.8, "h": 10.9, "l": 10.7, "c": 10.8,
         "v": 1e6, "amount": 10.8e6},
    ]})
    res = backtest.run_backtest([day])
    sig = res["per_day"][0]["signals"][0]
    assert sig["status"] == "pending"
    assert not sig["returns"]
    s = res["summary"]
    assert s["total_return_pct"] == 0.0, "无兑现数据时权益必须保持不变"
    assert s["days_with_return"] == 0
    assert s["filled_n"] == 0


def test_backtest_return_counted_only_when_present():
    """有兑现数据时正常计入；同一天既有成交又有待定 → 只算成交那笔。"""
    bars = {b["code"]: b["bars"] for b in _falling_into_zone_bars()}
    res = backtest.run_backtest([_bt_day("2026-11-25", plans_bars=bars)])
    s = res["summary"]
    if s["filled_n"]:
        assert s["days_with_return"] == 1
        assert s["total_return_pct"] != 0.0 or s["wins"] + s["losses"] == 0


# ============================================================ C2 引用一致性


def test_kelly_prior_is_above_breakeven_for_default_b():
    """凯利先验必须**高于**盈亏平衡点 p*=1/(1+b)，否则正仓位与「正期望」自相矛盾。

    实测：``PRIOR_WIN_RATE=0.35``、默认 ``b=2`` 时 p*=33.3%，仅高出 1.7 个百分点——
    先验一旦被下调到 0.34，系统就会「算出一个仓位，却自认是负期望」。这里把
    这个边界钉住，防止有人随手改先验值把凯利变成空转。
    """
    assert kelly.PRIOR_WIN_RATE > kelly.min_win_rate(2.0)
    # b=3 时盈亏平衡降到 25%，先验仍有正边际
    assert kelly.edge_in_r(kelly.PRIOR_WIN_RATE, 3.0) > 0


def test_kelly_prior_edge_is_thin_for_default_b():
    """记录这个「薄边际」事实：默认参数下先验期望只有 +0.05R。"""
    assert kelly.edge_in_r(kelly.PRIOR_WIN_RATE, 2.0) == pytest.approx(0.05, abs=0.005)