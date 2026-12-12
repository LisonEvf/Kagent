"""持仓上下文（P_STOCK_04）：持仓感知的个股分析 + 持仓级主动预警。

覆盖三条用户诉求：

1. **个股分析要考虑是否持仓** —— 事实表给成本/浮盈/规则止损/T+1；提示词给
   「持仓角色」段；校验层拦住「未持仓却 sell」「破止损还加仓」「低置信度加仓」
   「T+1 锁定期却说今天卖」四类不成立的组合。
2. **给出调仓建议** —— ``position_view`` 把 action 翻译成"对你这个仓位意味着什么"。
3. **盘中主动关注持仓并预警** —— 接近止损 / 浮盈回吐 / 加仓过热 / 板块退潮 /
   尾盘决策窗，全部早于止损，且统一经 T+1 门控。

全部离线、纯函数。
"""

from __future__ import annotations

import pytest

from kagent.live.holdings_ctx import (
    STANCE_EXIT,
    STANCE_HOLD,
    STANCE_LOCKED,
    STANCE_NONE,
    STANCE_TIGHTEN,
    adjust_view,
    build_holding_context,
    holding_stop,
    role_block,
    to_lines,
)
from kagent.live.monitor import evaluate
from tests.test_action import make_stock
from tests.test_live_v2 import make_snapshot

AS_OF = "2026-12-10"


def bars_with(closes: list[float], lows: list[float] | None = None) -> list[dict]:
    lows = lows or [c * 0.99 for c in closes]
    highs = [c * 1.01 for c in closes]
    return [{"d": f"2026-11-{i + 1:02d}", "o": c, "c": c, "h": h, "l": l, "v": 1e6}
            for i, (c, h, l) in enumerate(zip(closes, highs, lows))]


def stock_close(close: float, *, chg: float = 1.0, bars: list[dict] | None = None,
                name: str = "测试股", code: str = "300809") -> dict:
    s = make_stock(close=close, chg=chg)
    s["code"] = code
    s["name"] = name
    if bars is not None:
        s["kline"] = bars
    return s


def quote_of(close: float, chg: float = 1.0, high: float | None = None) -> dict:
    return {"close": close, "chg": chg, "high": high if high is not None else close * 1.005,
            "pre_close": round(close / (1 + chg / 100), 2)}


# ------------------------------------------------------------ build_holding_context

def test_not_held_context_says_none_stance():
    ctx = build_holding_context("300809", "测试股", quote_of(20.0), bars_with([20.0] * 25),
                                None, as_of=AS_OF)
    assert ctx["held"] is False
    assert ctx["stance"] == STANCE_NONE
    assert to_lines(ctx) == []          # 未持仓不出持仓段
    assert "未持仓" in role_block(ctx)


def test_held_context_computes_pnl_stop_and_t1():
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": "2026-12-08"}
    bars = bars_with([20.0] * 25)
    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars, holding,
                                as_of=AS_OF, holdings=[holding], fills=[])
    assert ctx["held"] is True
    assert ctx["pnl_pct"] == pytest.approx((21.0 / 19.131 - 1) * 100, abs=0.01)
    # 创业板止损地板 9% → 成本止损 17.41；前 5 日低点 ~19.8×0.995 → 取高者
    assert ctx["stop"] == pytest.approx(round(max(19.131 * 0.91,
                                                  min(b["l"] for b in bars[-6:-1]) * 0.995), 2),
                                        abs=0.01)
    assert ctx["sellable"] is True       # 12-08 建仓，12-10 可卖
    assert ctx["stance"] == STANCE_HOLD


def test_bought_today_is_locked_and_says_so():
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": AS_OF}
    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars_with([20.0] * 25),
                                holding, as_of=AS_OF, holdings=[holding])
    assert ctx["sellable"] is False
    assert ctx["stance"] == STANCE_LOCKED
    assert any("T+1" in ln and "不可卖" in ln for ln in to_lines(ctx))
    assert "T+1 锁定" in role_block(ctx)
    # 锁定期不给「今日止损/减仓」的即时指令
    assert any("次日" in v for v in adjust_view(ctx, "sell"))


def test_break_stop_is_exit_stance():
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": "2026-12-08"}
    ctx = build_holding_context("300809", "测试股", quote_of(16.0), bars_with([20.0] * 25),
                                holding, as_of=AS_OF, holdings=[holding])
    assert ctx["stance"] == STANCE_EXIT
    assert ctx["dist_stop_pct"] < 0
    assert any("止损" in v for v in adjust_view(ctx, "sell"))


def test_below_ma20_is_tighten():
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": "2026-12-08"}
    # 前 20 根 25 元、最后几根 20 元 → 现价 20 在 MA20 下方，但未破止损
    bars = bars_with([25.0] * 20 + [20.0] * 5)
    ctx = build_holding_context("300809", "测试股", quote_of(20.0, chg=-2.0), bars, holding,
                                as_of=AS_OF, holdings=[holding])
    assert ctx["stance"] == STANCE_TIGHTEN
    assert ctx["above_ma20"] is False


def test_trail_armed_when_profit_exceeds_threshold():
    holding = {"code": "300809", "name": "测试股", "cost": 15.0, "shares": 1000,
               "bought_at": "2026-12-08"}
    # 浮盈 40% > 创业板 20% 止盈线
    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars_with([20.0] * 25),
                                holding, as_of=AS_OF, holdings=[holding])
    assert ctx["trail_armed"] is True
    assert any("止盈线" in ln or "上移" in ln for ln in to_lines(ctx))


def test_holding_stop_matches_monitor_formula():
    # 与 monitor.evaluate 同口径：max(成本×(1−地板), 前5日低点×0.995)
    lows = [10.0] * 30
    stop = holding_stop("300809", "测试股", 12.0, 11.0, lows)
    assert stop == pytest.approx(max(12.0 * 0.91, 10.0 * 0.995), abs=0.01)


# ------------------------------------------------------------ 提示词角色段

def test_role_block_for_holder_demands_four_way_answer():
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": "2026-12-08"}
    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars_with([20.0] * 25),
                                holding, as_of=AS_OF, holdings=[holding])
    block = role_block(ctx)
    for word in ("持有", "减仓", "离场", "加仓"):
        assert word in block
    # 明确 avoid 对持仓的含义是「不加仓」而不是「卖掉」
    assert "avoid" in block and "不加仓" in block


def test_user_prompt_embeds_role():
    from kagent.prompts.stock_analysis import build_user_prompt

    p = build_user_prompt("【行情】", role="【持仓角色】**已持仓**")
    assert "【持仓角色】**已持仓**" in p
    assert "【行情】" in p
    # 无角色时不留下空行残影
    assert "{role}" not in build_user_prompt("【行情】")


# ------------------------------------------------------------ 事实表接入

def test_facts_include_stop_and_t1_for_holding():
    from kagent.live.stock_facts import build_stock_facts

    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": AS_OF}
    stock = stock_close(21.0)
    sheet = build_stock_facts(stock, make_snapshot(), holding, as_of=AS_OF,
                              holdings=[holding], fills=[])
    assert "规则止损位" in sheet.text
    assert "T+1 今日不可卖" in sheet.text          # 当日建仓
    assert sheet.holding_ctx["held"] is True
    assert "cost" in {r.field for r in sheet.refs}
    # 止损位与上下文一致（模型引用的数必须能在白名单里）
    assert f"{sheet.holding_ctx['stop']:.2f}" in sheet.text


def test_facts_explicitly_mark_not_held():
    from kagent.live.stock_facts import build_stock_facts

    sheet = build_stock_facts(stock_close(21.0), make_snapshot(), None, as_of=AS_OF)
    assert "非持仓标的" in sheet.text
    assert sheet.holding_ctx["held"] is False


# ------------------------------------------------------------ 校验：action × 持仓

def _payload(**over) -> dict:
    base = {
        "action": "watch", "confidence": 0.7, "p_bull": 0.6,
        "verdict": "趋势尚可，等回踩", "structure": "盘整", "divergence": "无",
        "buy_sell_point": "无明确买卖点", "sentiment": "中性", "money": "平稳",
        "judgement": "多空权衡后选择观察",
        "plan": {"entry": "回踩不破 20 元", "target_price": 23.0, "stop_loss": 18.0,
                 "rrr": 1.0, "kelly_pct": 10, "size_reason": "测试"},
        "dont_do": ["不追高"], "falsify": ["跌破 18 元", "主力净额转负"],
    }
    base.update(over)
    return base


def _held_ctx(close: float = 21.0, bought_at: str = "2026-12-08") -> dict:
    holding = {"code": "300809", "name": "测试股", "cost": 19.131, "shares": 1000,
               "bought_at": bought_at}
    return build_holding_context("300809", "测试股", quote_of(close), bars_with([20.0] * 25),
                                 holding, as_of=AS_OF, holdings=[holding])


def test_validate_rejects_sell_when_not_held():
    from kagent.live.stock_analyst import validate_payload

    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars_with([20.0] * 25),
                                None, as_of=AS_OF)
    _, errs = validate_payload(_payload(action="sell", plan={
        "entry": "", "target_price": 0.0, "stop_loss": 0.0, "rrr": 0.0,
        "kelly_pct": 0, "size_reason": ""}), set(), close=21.0, ctx=ctx)
    assert any("未持仓" in e and "sell" in e for e in errs)


def test_validate_allows_avoid_when_not_held():
    from kagent.live.stock_analyst import validate_payload

    ctx = build_holding_context("300809", "测试股", quote_of(21.0), bars_with([20.0] * 25),
                                None, as_of=AS_OF)
    _, errs = validate_payload(_payload(action="avoid"), set(), close=21.0, ctx=ctx)
    assert not any("未持仓" in e for e in errs)


def test_validate_rejects_add_below_stop_and_low_conviction():
    from kagent.live.stock_analyst import validate_payload

    broken = _held_ctx(close=16.0)   # 已破止损
    _, errs = validate_payload(_payload(action="buy", p_bull=0.6), set(),
                               close=16.0, ctx=broken)
    assert any("止损位" in e and "加仓" in e for e in errs)

    ok_ctx = _held_ctx(close=21.0)
    _, errs2 = validate_payload(_payload(action="buy", p_bull=0.45), set(),
                                close=21.0, ctx=ok_ctx)
    assert any("p_bull" in e for e in errs2)


def test_validate_rejects_same_day_exit_wording_when_locked():
    from kagent.live.stock_analyst import validate_payload

    locked = _held_ctx(close=21.0, bought_at=AS_OF)
    p = _payload(action="sell", verdict="今天立即卖出止损")
    _, errs = validate_payload(p, set(), close=21.0, ctx=locked)
    assert any("T+1" in e and "今日" in e for e in errs)


def test_validate_accepts_next_day_wording_when_locked():
    from kagent.live.stock_analyst import validate_payload

    locked = _held_ctx(close=21.0, bought_at=AS_OF)
    p = _payload(action="sell", verdict="次日开盘低开直接走")
    _, errs = validate_payload(p, set(), close=21.0, ctx=locked)
    assert not any("T+1" in e and "今日" in e for e in errs)


def test_validate_without_ctx_keeps_old_behaviour():
    from kagent.live.stock_analyst import validate_payload

    # 未传 ctx（老调用方）→ 不做持仓一致性拦截，行为与改动前一致
    _, errs = validate_payload(_payload(action="sell", plan={
        "entry": "", "target_price": 0.0, "stop_loss": 0.0, "rrr": 0.0,
        "kelly_pct": 0, "size_reason": ""}), set(), close=21.0)
    assert not any("未持仓" in e for e in errs)


# ------------------------------------------------------------ 契约：持仓徽章

def test_contract_label_differs_by_holding():
    from kagent.contracts.stock_analysis import StockAnalysis

    base = dict(id="SA-x", code="300809", falsify=["跌破 18 元"])
    plain = StockAnalysis(**base, action="avoid")
    held = StockAnalysis(**base, action="avoid",
                         holding={"held": True, "stance": "hold"})
    assert plain.held is False and plain.label_for_holder == "回避"
    assert held.held is True and held.label_for_holder == "不加仓"
    buy_held = StockAnalysis(**base, action="buy", holding={"held": True})
    assert buy_held.label_for_holder == "加仓"
    assert buy_held.label == "可考虑"      # 旧字段不变，向后兼容


# ------------------------------------------------------------ 盘中预警

def _snap(**over):
    import copy
    snap = copy.deepcopy(make_snapshot())
    for k, v in over.items():
        snap[k] = v
    return snap


def kinds(alerts: list[dict]) -> list[str]:
    return [a["kind"] for a in alerts]


def _flat_stock(close: float, *, chg: float = 1.0, code: str = "300809",
                name: str = "测试股") -> dict:
    bars = [{"d": f"2026-11-{i + 1:02d}", "o": close, "c": close,
             "h": close * 1.02, "l": close * 0.998, "v": 1e6} for i in range(30)]
    s = make_stock(close=close, chg=chg)
    s["code"], s["name"], s["kline"] = code, name, bars
    s["quote"]["high"] = close * 1.02
    return s


def test_near_stop_warning_fires_before_stop():
    # 成本 20，创业板止损地板 9% → 止损 18.20；现价 18.35 距止损 ~0.8% ≤ 半档
    holding = {"code": "300809", "name": "测试股", "cost": 20.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    stock = _flat_stock(18.35, chg=-3.0)
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_NEAR_STOP" in kinds(alerts)
    assert "HOLDING_STOP" not in kinds(alerts)      # 还没破
    a = next(x for x in alerts if x["kind"] == "HOLDING_NEAR_STOP")
    assert a["level"] == "warn" and "距止损" in a["title"]


def test_near_stop_not_fired_when_far_away():
    """止损 = max(成本地板, 前5日低点×0.995)：任何持仓都离它最多 9%，真正要测的是
    「空间是否已缩到地板的半档以内（主板 3%）」。用主板 600xxx + 缓慢下跌的 K 线，
    让前 5 日低点远离现价但仍在成本地板之上。"""
    holding = {"code": "600111", "name": "测试股", "cost": 10.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    # 前 5 日低点 9.0 → 止损 8.96（成本地板 9.40 更高 → 取 9.40）；现价 10.0 距止损 6.4% > 3%
    bars = [{"d": f"2026-11-{i + 1:02d}", "o": 10.0, "c": 10.0, "h": 10.2,
             "l": 9.0 if i >= 24 else 10.0, "v": 1e6} for i in range(30)]
    stock = make_stock(close=10.0, chg=0.4)
    stock.update({"code": "600111", "name": "测试股", "kline": bars})
    stock["quote"]["high"] = 10.05
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_NEAR_STOP" not in kinds(alerts)
    assert "HOLDING_STOP" not in kinds(alerts)


def test_near_stop_fires_when_low_point_isolates_immediate_loss():
    """低点逼近现价时（止损贴着现价）本来就该预警——验证反向场景不哑火。"""
    holding = {"code": "300809", "name": "测试股", "cost": 20.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    stock = _flat_stock(24.0, chg=1.0)     # 低点 ~23.95 → 止损 23.83，现价距止损 0.7%
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_NEAR_STOP" in kinds(alerts)


def test_add_overheat_blocks_chasing():
    # 成本 15 → 浮盈 40%；当日 +12% ≥ 创业板延伸线 20%×0.75=15%？否 → 用 +16% 触发
    holding = {"code": "300809", "name": "测试股", "cost": 15.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    stock = _flat_stock(21.0, chg=16.0)
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_ADD_OVERHEAT" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "HOLDING_ADD_OVERHEAT")
    assert "不要追着加仓" in a["title"]


def test_profit_giveback_fires_after_peak_fade():
    holding = {"code": "300809", "name": "测试股", "cost": 15.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    stock = _flat_stock(21.0, chg=-2.0)      # 现价 21 → 浮盈 40%
    # 历史高点 24 → 峰值浮盈 60%；回吐 20 点 ≥ 1/3×60；日内回撤 (22-21)/22=4.5% ≥3%
    for b in stock["kline"]:
        b["h"] = 24.0
    stock["quote"]["high"] = 22.0
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_PROFIT_GIVEBACK" in kinds(alerts)


def test_sector_retreat_warns_while_stock_intact():
    holding = {"code": "300809", "name": "测试股", "cost": 20.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    stock = _flat_stock(21.0, chg=1.0)
    stock["sector"] = {"industry": ["半导体"], "concepts": ["芯片"]}
    snap = _snap(industries=[{"name": "半导体", "chg": -4.2}],
                 concepts=[{"name": "芯片", "chg": -4.0}])
    alerts = evaluate(snap, [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_SECTOR_RETREAT" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "HOLDING_SECTOR_RETREAT")
    assert "半导体" in a["title"] or "板块" in a["title"]


def test_tail_exit_window_only_after_1430_and_when_sellable():
    """尾盘窗：14:30 后、可卖、已跌破 MA20 但**未破止损** → 提醒「今天还能卖」。"""
    holding = {"code": "600111", "name": "测试股", "cost": 10.0, "shares": 1000,
               "bought_at": "2026-12-01"}
    # 前 25 根 12 元 → MA20 ≈ 11.6 高于现价 10.4（跌破 MA20）；
    # 低点 10.0 → 止损 max(9.40, 9.95) = 9.95，现价 10.4 未破止损
    bars = [{"d": f"2026-11-{i + 1:02d}", "o": 12.0, "c": 12.0, "h": 12.2,
             "l": 12.0, "v": 1e6} for i in range(25)]
    bars += [{"d": f"2026-12-{i + 1:02d}", "o": 10.4, "c": 10.4, "h": 10.5,
              "l": 10.0, "v": 1e6} for i in range(5)]
    stock = make_stock(close=10.4, chg=-0.5)
    stock.update({"code": "600111", "name": "测试股", "kline": bars})
    stock["quote"]["high"] = 10.5
    early = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    assert "HOLDING_TAIL_EXIT" not in kinds(early)
    late = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="14:45")
    assert "HOLDING_STOP" not in kinds(late)      # 未破止损：这是「提前决策」而不是急救
    assert "HOLDING_TAIL_EXIT" in kinds(late)
    # 当日建仓 → T+1 锁定，尾盘窗不再提「今天卖」
    locked = {**holding, "bought_at": AS_OF}
    locked_alerts = evaluate(_snap(), [], [locked], lambda c: stock, as_of=AS_OF,
                             now_hm="14:45")
    assert "HOLDING_TAIL_EXIT" not in kinds(locked_alerts)


def test_watch_alerts_carry_t1_gate():
    holding = {"code": "300809", "name": "测试股", "cost": 20.0, "shares": 1000,
               "bought_at": AS_OF}
    stock = _flat_stock(18.35, chg=-3.0)
    alerts = evaluate(_snap(), [], [holding], lambda c: stock, as_of=AS_OF, now_hm="10:00")
    near = next(x for x in alerts if x["kind"] == "HOLDING_NEAR_STOP")
    assert near["t1"]["state"] == "today"
    assert near["t1"]["sellable"] is False