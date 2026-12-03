"""纸面账户 / 归因 / 教训 / 执行引擎测试。

重点覆盖**容易骗自己的地方**：
- 成本必须真实（否则纸面收益虚高，凯利会把仓位放大）；
- 资金不足不许透支，按整手缩减；
- T+1 当日买入当日不可卖；
- 剧本说「别开仓」时一笔都不许买（执行纪律）；
- 归因必须区分「模式内亏损」与「被欺骗」，且**都不自动改参数**。
"""

from __future__ import annotations

import pytest

from kagent.strategy import attribution as attr
from kagent.strategy import ledger, lessons, paper, paper_engine

# ---------------------------------------------------------------- 1. 账户记账

def test_buy_sell_fees_and_pnl():
    acc = paper.PaperAccount(1_000_000)
    f = acc.buy(code="300001", name="A", price=10.0, shares=1000, date="2026-12-02")
    assert f is not None and f.shares == 1000
    # 滑点抬价 + 双边费用（佣金/印花税/过户费）
    assert f.price > 10.0
    assert f.fee == pytest.approx(paper.fee_of(f.amount, "buy"))
    s = acc.sell(code="300001", price=11.0, date="2026-12-04")
    assert s.fee > f.fee                      # 卖出多一道印花税
    t = acc.closed[0]
    assert t.ret_pct < (11.0 / 10.0 - 1) * 100   # 扣费后收益小于价差
    assert acc.stats()["closed_n"] == 1


def test_insufficient_cash_is_shrunk_not_overdrawn():
    """买不满请求数量时按整手缩减，绝不透支；买不满「一手」时直接拒绝。"""
    acc = paper.PaperAccount(50_000)
    f = acc.buy(code="300001", name="A", price=100.0, shares=1000, date="2026-12-02")
    assert f is not None
    assert acc.cash >= 0                        # 绝不允许透支
    assert f.shares % paper.LOT == 0            # 只买整手
    assert f.shares < 1000

    broke = paper.PaperAccount(10_000)          # 100 元/股 一手 = 1 万元 + 费用，买不起
    assert broke.buy(code="300001", name="A", price=100.0, shares=1000, date="d") is None


def test_lots_of_rounds_shares_not_quotient():
    """回归：``9995/100.02 // 100`` 这种写法会把「能买 99 股」误算成 0。"""
    assert paper.lots_of(99.93) == 0            # 99 股不足一手
    assert paper.lots_of(199.9) == 100          # 199 股 → 1 手
    assert paper.lots_of(999.9) == 900          # 999 股 → 9 手
    assert paper.lots_of(-5) == 0


def test_buy_rejected_when_cash_too_small_for_one_lot():
    acc = paper.PaperAccount(500)
    assert acc.buy(code="300001", name="A", price=100.0, shares=100, date="d") is None
    assert acc.cash == 500


def test_position_cost_includes_fee_and_partial_sell():
    acc = paper.PaperAccount(1_000_000)
    acc.buy(code="300001", name="A", price=10.0, shares=2000, date="d1")
    pos = acc.positions["300001"]
    assert pos.cost > 10.0                      # 含费用与滑点
    acc.sell(code="300001", price=10.5, shares=1000, date="d2")
    assert "300001" in acc.positions            # 未清仓仍在持仓
    assert acc.stats()["closed_n"] == 0         # 部分卖出不产生平仓样本
    acc.sell(code="300001", date="d3", price=10.5)   # 清仓
    assert "300001" not in acc.positions
    assert acc.stats()["closed_n"] == 1         # 只有清仓才落一笔样本


def test_mark_updates_unrealized_and_equity():
    acc = paper.PaperAccount(1_000_000)
    acc.buy(code="300001", name="A", price=10.0, shares=1000, date="d1")
    before = acc.equity()
    acc.mark({"300001": 11.0})
    assert acc.equity() > before
    assert acc.positions["300001"].unrealized_pnl() > 0


def test_equity_snapshot_and_drawdown():
    acc = paper.PaperAccount(1_000_000)
    acc.snapshot_equity("d1")
    acc.cash = 900_000
    acc.snapshot_equity("d2")
    acc.snapshot_equity("d2")                   # 同日重复只保留一条
    assert len(acc.equity_curve) == 2
    assert acc.max_drawdown() == pytest.approx(0.1)


def test_stats_win_rate_and_payoff():
    acc = paper.PaperAccount(1_000_000)
    for code, buy, sell in (("A", 10, 14), ("B", 10, 8)):     # 赢 +40%，输 −20%
        acc.buy(code=code, name=code, price=buy, shares=1000, date="d1")
        acc.sell(code=code, price=sell, date="d2")
    st = acc.stats()
    assert st["closed_n"] == 2 and st["win_rate"] == pytest.approx(0.5)
    assert st["payoff_b"] > 1.0                 # 赚得多于亏
    assert st["avg_win_pct"] > 0 > st["avg_loss_pct"]


# ---------------------------------------------------------------- 2. 归因

def test_deception_flags_detect_opened_board_and_extension():
    opened = attr.deception_flags({"o": 10.0, "h": 11.0, "l": 10.0, "c": 10.4}, limit_pct=10.0)
    assert "OPENED_BOARD" in opened
    plain = attr.deception_flags({"o": 10.0, "h": 10.3, "l": 9.95, "c": 10.2}, limit_pct=10.0)
    assert plain == []                          # 普通阳线不能误判


def test_judge_execution_slip_when_playbook_forbids():
    v = attr.judge({"code": "A", "ret_pct": -7.0, "win": False, "pnl": -700,
                    "playbook_action": "HOLD_ONLY", "kelly_pct": 0.1},
                   entry_bar={"o": 10, "h": 10.1, "l": 9.9, "c": 10.0})
    assert v.category == attr.EXECUTION_SLIP
    assert v.actionable is True


def test_judge_deception_on_whip_saw():
    v = attr.judge({"code": "A", "ret_pct": -3.0, "win": False, "pnl": -300,
                    "playbook_action": "OPEN", "kelly_pct": 0.1},
                   entry_bar={"o": 10.0, "h": 10.2, "l": 9.9, "c": 10.1},
                   bars_after=[{"o": 10.1, "h": 10.9, "l": 10.0, "c": 10.2},
                               {"o": 10.2, "h": 10.3, "l": 9.7, "c": 9.8}],
                   limit_pct=10.0)
    assert v.category == attr.DECEPTION
    assert "SOLD_AT_LOSS_AFTER_GAIN" in v.flags


def test_judge_pattern_loss_is_not_actionable():
    """按剧本止损、入场无诱多特征 → 模式内亏损，**不该改参数**。"""
    v = attr.judge({"code": "A", "ret_pct": -6.0, "win": False, "pnl": -600,
                    "playbook_action": "OPEN", "kelly_pct": 0.1, "reason_close": "跌破计划止损"},
                   entry_bar={"o": 10.0, "h": 10.2, "l": 9.8, "c": 9.9},
                   bars_after=[{"o": 9.9, "h": 9.95, "l": 9.4, "c": 9.4}],
                   limit_pct=10.0)
    assert v.category == attr.PATTERN_LOSS
    assert v.actionable is False


def test_judge_luck_when_no_entry_bar():
    v = attr.judge({"code": "A", "ret_pct": -2.0, "win": False, "pnl": -200,
                    "playbook_action": "OPEN"}, entry_bar=None)
    assert v.category == attr.LUCK
    assert "INSUFFICIENT_DATA" in v.flags


def test_summarize_headline_never_penalizes_pattern_loss():
    verdicts = [attr.judge({"code": f"C{i}", "ret_pct": -5.0, "win": False, "pnl": -500,
                            "playbook_action": "OPEN"}, entry_bar={"o": 10, "h": 10.1, "l": 9.9, "c": 10.0})
                for i in range(3)]
    summary = attr.summarize(verdicts)
    assert summary["by_category"][attr.PATTERN_LOSS]["n"] == 3
    assert "模式内" in summary["headline"]
    assert "不该因为亏损改参数" in summary["headline"]
    # 模式内亏损被明确标为「不可据此调整」——这是本层的核心语义
    assert summary["by_category"][attr.PATTERN_LOSS]["actionable"] is False


# ---------------------------------------------------------------- 3. 教训

def test_lessons_require_human_confirm_and_never_auto_apply():
    verdicts = [attr.judge({"code": f"C{i}", "ret_pct": -6.0, "win": False, "pnl": -600,
                            "playbook_action": "OPEN", "kelly_pct": 0.1},
                           entry_bar={"o": 10.0, "h": 11.0, "l": 10.0, "c": 10.4},
                           limit_pct=10.0) for i in range(3)]
    out = lessons.build_lessons(attr.summarize(verdicts))
    assert out["auto_applied"] is False
    assert all(x["requires_human_confirm"] is True for x in out["lessons"])
    tighten = next(x for x in out["lessons"] if x["kind"] == lessons.KIND_TIGHTEN_ENTRY)
    assert tighten["samples"] == 3 and tighten["sufficient"] is False   # 样本未达门槛


def test_lessons_tighten_only_when_enough_samples_and_concentrated():
    verdicts = [attr.judge({"code": f"C{i}", "ret_pct": -6.0, "win": False, "pnl": -600,
                            "playbook_action": "OPEN", "kelly_pct": 0.1},
                           entry_bar={"o": 10.0, "h": 11.0, "l": 10.0, "c": 10.4},
                           limit_pct=10.0) for i in range(6)]
    out = lessons.build_lessons(attr.summarize(verdicts))
    tighten = next(x for x in out["lessons"] if x["kind"] == lessons.KIND_TIGHTEN_ENTRY)
    assert tighten["sufficient"] is True
    assert "开板" in tighten["suggestion"]


def test_lessons_keep_params_when_pattern_dominant():
    verdicts = [attr.judge({"code": f"C{i}", "ret_pct": -5.0, "win": False, "pnl": -500,
                            "playbook_action": "OPEN", "kelly_pct": 0.1},
                           entry_bar={"o": 10.0, "h": 10.2, "l": 9.8, "c": 9.9},
                           limit_pct=10.0) for i in range(5)]
    out = lessons.build_lessons(attr.summarize(verdicts))
    assert any(x["kind"] == lessons.KIND_KEEP_PARAMS for x in out["lessons"])


# ---------------------------------------------------------------- 4. 执行引擎

def _plan(code="300001", *, tradable=True, kelly=0.1, stop=9.0, t1=11.0, t2=12.0, close=10.0):
    return {"code": code, "name": code, "close": close, "stance": "可计划",
            "entry": {"zone": [close * 0.995, close * 1.03]},
            "stop": {"price": stop}, "target": {"t1": t1, "t2": t2},
            "actionability": {"tradable": tradable, "entry_unreachable": not tradable,
                              "level": "TRADABLE" if tradable else "SEALED"},
            "kelly": {"pct": kelly}}


def _pb(action="OPEN", count=1, single=0.10):
    return {"action": action, "new_positions": {"count": count, "single_pct": single},
            "regime": {"state": "STRUCTURE"}}


def _engine(cash=1_000_000):
    return paper_engine.Engine(account=paper.PaperAccount(cash))


def test_engine_does_not_buy_when_playbook_forbids():
    """执行纪律：剧本 HOLD_ONLY/NO_TRADE 时一笔都不买。"""
    eng = _engine()
    res = eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan()],
                      playbook=_pb("HOLD_ONLY"), bars_fn=lambda c: [])
    assert res["buys"] == []
    assert "300001" not in eng.account.positions


def test_engine_skips_untradable_plan():
    eng = _engine()
    res = eng.run_day(as_of="2026-12-02", prices={"300001": 10.0},
                      plans=[_plan(tradable=False)], playbook=_pb("OPEN"), bars_fn=lambda c: [])
    assert res["buys"] == []


def test_engine_respects_daily_max_and_single_pct():
    eng = _engine()
    plans = [_plan("300001"), _plan("300002"), _plan("300003")]
    prices = {"300001": 10.0, "300002": 10.0, "300003": 10.0}
    res = eng.run_day(as_of="2026-12-02", prices=prices, plans=plans,
                      playbook=_pb("OPEN", count=2, single=0.05), bars_fn=lambda c: [])
    assert len(res["buys"]) == 2
    for f in eng.account.fills:
        assert f.amount <= eng.account.initial_cash * 0.05 * 1.02   # 单票不超预算


def test_engine_t1_blocks_same_day_sell():
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan()],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    assert "300001" in eng.account.positions
    # 当日再跑一次（价格跌破止损）也不许卖
    eng.run_day(as_of="2026-12-02", prices={"300001": 8.0}, plans=[_plan(stop=9.0)],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    assert "300001" in eng.account.positions


def test_engine_sells_on_stop_next_day():
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan()],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    res = eng.run_day(as_of="2026-12-03", prices={"300001": 8.5}, plans=[],
                      playbook=_pb("OPEN"), bars_fn=lambda c: [])
    assert len(res["sells"]) == 1
    assert "止损" in res["sells"][0]["reason"]
    assert "300001" not in eng.account.positions
    assert eng.account.stats()["closed_n"] == 1


def test_engine_partial_take_profit_at_t1():
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan(t1=11.0, t2=12.0)],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    shares_before = eng.account.positions["300001"].shares
    eng.run_day(as_of="2026-12-03", prices={"300001": 11.2}, plans=[],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    assert eng.account.positions["300001"].shares < shares_before     # 减半而非清仓


def test_engine_buy_carries_attribution_context():
    """每笔买入必须带「当时是哪条规则让你买的」，否则事后无法归因。"""
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan(kelly=0.1)],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    f = eng.account.fills[0]
    assert f.plan_ref == "300001:2026-12-02"
    assert f.playbook_action == "OPEN"
    assert f.regime == "STRUCTURE"
    assert f.kelly_pct == 0.1


def test_engine_review_returns_lessons():
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan()],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    eng.run_day(as_of="2026-12-03", prices={"300001": 8.5}, plans=[],
                playbook=_pb("OPEN"), bars_fn=lambda c: [])
    bars = [{"d": "2026-12-02", "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.0},
            {"d": "2026-12-03", "o": 9.5, "h": 9.6, "l": 8.4, "c": 8.5}]
    review = eng.review(bars_fn=lambda c: bars, limit_pct_fn=lambda c, n: 10.0)
    assert review["summary"]["total"] == 1
    assert review["lessons"]["auto_applied"] is False
    assert review["lessons"]["lessons"]


def test_engine_reset_for_tests():
    eng = paper_engine.get_engine()
    assert eng is paper_engine.get_engine()
    new = paper_engine.reset_engine(500_000)
    assert new is paper_engine.get_engine()
    assert new.account.initial_cash == 500_000
    paper_engine._reset_for_tests()

# ---------------------------------------------------------------- 5. 运行中发现问题的回归

def test_ledger_playbook_row_is_idempotent(tmp_path):
    """回归：playbook 行之前没查重，每次轮询追加一行，实测一天堆了 30 行。"""
    p = tmp_path / "ledger.jsonl"
    pb = {"action": "CONFIRM_ONLY", "max_total": 0.07,
          "regime": {"state": "ROTATION"}, "gate": {"verdict": "CONFIRM_ONLY"},
          "blocked": [{"code": "1"}]}
    for _ in range(5):
        ledger.freeze(as_of="2026-11-25", cards=[], plans=[], playbook=pb, path=p)
    rows = [r for r in ledger.read(p) if r["kind"] == "playbook"]
    assert len(rows) == 1


def test_playbook_headline_scoped_when_market_closed():
    """回归：收盘后 headline 写「今天最多开 1 只」会被读成「现在还能买」。"""
    from kagent.strategy import gating, playbook, regime

    rg = regime.Regime(state=regime.REGIME_ROTATION, label="无主线轮动", desc="",
                       score=-0.3, confidence=0.7, can_open_new=True, max_total=0.2)
    gate = gating.gate([{"id": "J1", "stance": "ATTACK", "confidence": 0.9, "title": "t"}])
    plans = [{"code": "300001", "name": "A", "chg": 2.0, "close": 10.0,
              "entry": {"zone": [9.9, 10.3]}, "stop": {"price": 9.2},
              "actionability": {"tradable": True, "entry_unreachable": False, "level": "TRADABLE"},
              "kelly": {"pct": 0.05, "kelly_raw": 0.2, "binding": "cap"}}]
    closed = playbook.build_playbook(regime_obj=rg, gate_obj=gate, plans=plans,
                                     trading=False, next_trading_day="2026-12-03").to_dict()
    assert "2026-12-03 计划" in closed["headline"]
    assert "收盘后" in closed["headline"]          # 明确不是「现在能买」
    assert any("不是「现在还能买」" in g for g in closed["gaps"])

    live = playbook.build_playbook(regime_obj=rg, gate_obj=gate, plans=plans, trading=True).to_dict()
    assert "2026-12-03" not in live["headline"]


def test_alert_does_not_invite_chasing_limit_up():
    """回归：弹窗曾写「XX 封板加速，需人工确认是否跟踪」，与决策卡「买不到」矛盾。"""
    from kagent.live.judgements import build_alerts
    from tests.test_live_v2 import make_snapshot

    snap = make_snapshot()
    alerts = build_alerts(snap, [])
    leader_alert = next(a for a in alerts if a["kind"] == "LEADER_SEALED")
    assert "跟踪" not in leader_alert["title"]
    assert "买入信号" in leader_alert["title"]
    assert any("买不到" in w for w in leader_alert["why"])


def test_paper_why_idle_explains_playbook_block():
    """回归：一笔没成交时面板要直接说清原因，不让用户自己反推。"""
    eng = _engine()
    why = eng.explain_idle(_pb("CONFIRM_ONLY"), [_plan()])
    # CONFIRM_ONLY 本身允许买 1 只，所以这里应给出「可买」
    assert why["blocked"] is False

    why2 = eng.explain_idle(_pb("HOLD_ONLY"), [_plan()])
    assert why2["blocked"] is True and why2["code"] == "PLAYBOOK_FORBID"
    assert "一笔不买" in why2["text"]

    why3 = eng.explain_idle(_pb("OPEN"), [_plan(tradable=False)])
    assert why3["code"] == "NOTHING_TRADABLE"


def test_paper_why_idle_names_alternatives_when_plans_sealed():
    """回归：面板说「可买」而决策卡说「计划标的买不到」时必须点名替代候选，
    否则用户会以为两处在打架。"""
    pb = _pb("CONFIRM_ONLY")
    pb["alternatives"] = {"items": [
        {"code": "688327", "name": "云从科技", "score": 81},
        {"code": "300735", "name": "光弘科技", "score": 85},
    ]}
    eng = _engine()
    why = eng.explain_idle(pb, [_plan("600410", tradable=False), _plan("300001")])
    assert why["blocked"] is False
    assert "600410" in why["text"] and "买不到" in why["text"]
    assert "同主线有 2 只候选" in why["text"]
    assert "云从科技" in why["text"]


def test_paper_run_records_why_idle():
    eng = _engine()
    eng.run_day(as_of="2026-12-02", prices={"300001": 10.0}, plans=[_plan()],
                playbook=_pb("HOLD_ONLY"), bars_fn=lambda c: [])
    assert eng.last_why and eng.last_why["blocked"] is True
