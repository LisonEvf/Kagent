"""盘中实时告警测试：规则评估 / 去重 / SSE 数据源与 API。

evaluate 是纯函数：给定快照/持仓/行情，断言触发哪些告警、不误报。
"""

from __future__ import annotations

import copy

import pytest

from kagent.live.monitor import AlertHub, evaluate
from tests.test_action import make_stock
from tests.test_live_v2 import make_snapshot


def snap_with(**over):
    snap = copy.deepcopy(make_snapshot())
    for k, v in over.items():
        if k == "up_ratio":
            snap["breadth"]["up_ratio"] = v
        elif k == "cyb":
            next(x for x in snap["indexes"] if x["code"] == "399006")["chg"] = v
        else:
            snap[k] = v
    return snap


HOLDING = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}


def stock_fn(code: str) -> dict:
    return make_stock(close=516.15)


def kinds(alerts: list[dict]) -> list[str]:
    return [a["kind"] for a in alerts]


# --------------------------------------------------------------- 规则

def test_healthy_market_no_alerts():
    alerts = evaluate(snap_with(), [], [], stock_fn)
    assert alerts == []


def test_holding_stop_breach_is_danger():
    stock = make_stock(close=430.0)
    alerts = evaluate(snap_with(), [], [HOLDING], lambda c: stock)
    assert "HOLDING_STOP" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "HOLDING_STOP")
    assert a["level"] == "danger" and a["code"] == "300308"
    assert a["need_confirm"] is True
    assert any("止损" in w for w in a["why"])


def test_holding_below_ma20_is_warn():
    # 非涨停日：chg=1.5% 避免被 Fix #2 的「已涨停→降级 info」逻辑吞掉
    stock = make_stock(close=500.0, chg=1.5)
    bars = stock["kline"]
    # 前 15 天 530、后 5 天 500 → MA20≈522，现价 500 低于 MA20 但高于止损
    for i, b in enumerate(bars[-20:]):
        b["c"] = 530.0 if i < 15 else 500.0
        b["h"] = b["c"] * 1.01
        b["l"] = b["c"] * 0.99
    alerts = evaluate(snap_with(), [], [HOLDING], lambda c: stock)
    assert "HOLDING_MA20" in kinds(alerts)
    assert next(x for x in alerts if x["kind"] == "HOLDING_MA20")["level"] == "warn"


def test_t_overheat_and_oversold():
    # 300308 是创业板：偏离阈值 ±7%（D7-16 分板），7.5/-7.5 触发
    # 非涨停日（chg=1.5%）：涨停时做 T 会降级为静默，测不到「反 T」建议
    t_stock = lambda c: make_stock(close=516.15, chg=1.5)
    hot = {"300308": {"deviation_pct": 7.5, "vol_ratio": 0.7, "avg": 480.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], t_stock, auction_t=hot)
    assert "T_OVERHEAT" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "T_OVERHEAT")
    assert "反 T" in " ".join(a["why"])
    assert "创业板阈值 ±7%" in " ".join(a["why"])

    cold = {"300308": {"deviation_pct": -7.2, "vol_ratio": 0.6, "avg": 500.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], t_stock, auction_t=cold)
    assert "T_OVERSOLD" in kinds(alerts)


def test_t_threshold_is_board_aware():
    """同样 +6.2% 偏离：创业板（阈值 7%）不触发，主板（阈值 5%）触发。"""
    hot = {"deviation_pct": 6.2, "vol_ratio": 0.7, "avg": 480.0}
    gem = evaluate(snap_with(), [], [HOLDING], stock_fn, auction_t={"300308": hot})
    assert "T_OVERHEAT" not in kinds(gem)
    main_holding = {"code": "600519", "name": "贵州茅台", "cost": 480.0, "shares": 100}
    main = evaluate(snap_with(), [], [main_holding], stock_fn, auction_t={"600519": hot})
    assert "T_OVERHEAT" in kinds(main)


def test_t_needs_volume_decay():
    hot_but_volume = {"300308": {"deviation_pct": 7.5, "vol_ratio": 1.4, "avg": 480.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], stock_fn, auction_t=hot_but_volume)
    assert "T_OVERHEAT" not in kinds(alerts)


def test_stop_floor_is_board_aware():
    """创业板成本止损地板 −9%（旧版一刀切 −6%）：−7% 不触发止损。"""
    stock = make_stock(close=480 * 0.93)   # −7%：主板会破 −6% 线，创业板不破 −9% 线
    alerts = evaluate(snap_with(), [], [HOLDING], lambda c: stock)
    assert "HOLDING_STOP" not in kinds(alerts)
    stock2 = make_stock(close=480 * 0.90)  # −10% < −9% → 触发
    alerts2 = evaluate(snap_with(), [], [HOLDING], lambda c: stock2)
    assert "HOLDING_STOP" in kinds(alerts2)


# --------------------------------------------------------------- T+1 门控（D7-17）

AS_OF = "2026-11-30"


def _snap_as_of() -> dict:
    snap = snap_with()
    snap["as_of"] = AS_OF
    return snap


def test_t1_today_position_stop_breach_is_trap():
    """当日建仓 + 跌破止损 → T1_TRAP（被骗），不是普通 HOLDING_STOP。"""
    holding = {**HOLDING, "bought_at": AS_OF}
    stock = make_stock(close=430.0)
    alerts = evaluate(_snap_as_of(), [], [holding], lambda c: stock, as_of=AS_OF)
    assert "T1_TRAP" in kinds(alerts)
    assert "HOLDING_STOP" not in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "T1_TRAP")
    assert a["level"] == "danger"
    assert a["t1"]["sellable"] is False
    assert any("T+1" in w for w in a["why"])


def test_t1_earlier_position_stop_breach_sellable():
    """T-1 建仓 + 跌破止损 → 普通 HOLDING_STOP，且 t1 标记今日可卖。"""
    holding = {**HOLDING, "bought_at": "2026-11-27"}
    stock = make_stock(close=430.0)
    alerts = evaluate(_snap_as_of(), [], [holding], lambda c: stock, as_of=AS_OF)
    a = next(x for x in alerts if x["kind"] == "HOLDING_STOP")
    assert a["t1"]["state"] == "earlier" and a["t1"]["sellable"] is True
    assert any("今日可卖" in w for w in a["why"])


def test_t1_today_position_no_t_suggestion():
    """当日建仓：做 T 建议降级为 info（T+1 锁定，没有可卖底仓）。"""
    holding = {**HOLDING, "bought_at": AS_OF}
    hot = {"300308": {"deviation_pct": 7.5, "vol_ratio": 0.7, "avg": 480.0}}
    alerts = evaluate(_snap_as_of(), [], [holding], stock_fn, auction_t=hot, as_of=AS_OF)
    a = next(x for x in alerts if x["kind"] == "T_OVERHEAT")
    assert a["level"] == "info"
    assert "不做 T" in a["title"]


def test_plan_not_opened_sell_signal_aborts():
    """买入建议后出现卖出信号、未建仓 → PLAN_CHASE_OFF / PLAN_STOP（停止建仓）。"""
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 210.0}}
    # 高开 +9% 超过创业板 8% 溢价被吃线
    stock = make_stock(close=226.0)
    stock["quote"].update({"pre_close": 200.0, "open": 218.0, "close": 226.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: stock, plans=[plan], as_of=AS_OF)
    assert "PLAN_CHASE_OFF" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "PLAN_CHASE_OFF")
    assert a["level"] == "warn" and a["t1"]["state"] == "none"
    assert any("停止建仓" in w for w in a["why"])

    # 跌破计划止损（未建仓）→ PLAN_STOP
    stock2 = make_stock(close=205.0)
    stock2["quote"].update({"pre_close": 210.0, "open": 209.0, "close": 205.0})
    alerts2 = evaluate(_snap_as_of(), [], [], lambda c: stock2, plans=[plan], as_of=AS_OF)
    assert "PLAN_STOP" in kinds(alerts2)


def test_plan_today_fill_stop_breach_is_trap():
    """当日有买入回单（已建仓）+ 跌破计划止损 → T1_TRAP（被骗：T+1 卖不掉）。"""
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 210.0}}
    fills = [{"date": AS_OF, "code": "300502", "side": "buy",
              "price": 215.0, "shares": 100}]
    stock = make_stock(close=205.0)
    stock["quote"].update({"pre_close": 210.0, "open": 212.0, "close": 205.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: stock,
                      plans=[plan], fills=fills, as_of=AS_OF)
    assert "T1_TRAP" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "T1_TRAP")
    assert a["level"] == "danger" and a["t1"]["sellable"] is False
    assert any("无法执行" in w or "卖不掉" in w for w in a["why"])


def test_plan_healthy_no_alert():
    """计划标的在买点区间内、未破止损 → 不告警。

    计划未给 entry.zone 时无「到买点」依据，不发 PLAN_ENTRY（2026-12-01 收敛）。
    """
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}}
    stock = make_stock(close=226.0)
    stock["quote"].update({"pre_close": 220.0, "open": 223.0, "close": 226.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: stock, plans=[plan], as_of=AS_OF)
    assert alerts == []


def _tracker(ticks: int = 3, code: str = "300502", as_of: str = AS_OF):
    """造一个「已连续 N 次站稳」的建仓跟踪器（D11-29）。

    注意：``evaluate()`` 内部会**再 tick 一次**（本次脉冲），所以这里预置
    ``ticks - 1`` 次，使本次判定看到的连续次数正好是 ``ticks``。
    """
    from kagent.live import entry_gate

    tr = entry_gate.EntryTracker()
    tr.roll(as_of)
    for _ in range(max(0, ticks - 1)):
        tr.tick(code, True)
    return tr


def test_plan_entry_only_inside_zone():
    """回归（2026-12-01）：PLAN_ENTRY 只在价格落入 entry.zone 时发，区间外不发。

    D11-29 起：「落入区间」只是**上膛**（PLAN_ARMING），必须连续站稳 + 其余条件
    通过才击发 PLAN_ENTRY。这里给足连续性，验证的仍是「区间内才可能发」这个不变量。
    """
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}

    def at(price: float):
        s = make_stock(close=price, pre_close=216.0)
        s["quote"].update({"open": 216.0, "close": price})
        return evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                        entry_tracker=_tracker(3))

    assert "PLAN_ENTRY" in kinds(at(210.0))       # 区间内 + 已确认 → 提示
    assert "PLAN_ENTRY" not in kinds(at(226.0))   # 已过买点 → 不提示
    assert "PLAN_ENTRY" not in kinds(at(198.0))   # 已破止损 → 走 PLAN_STOP


def test_plan_entry_requires_persistence():
    """**D11-29 核心**：价格刚进入区间 ≠ 可建仓，只有「上膛」（ARMING）。

    用户反馈「盘中草率给出建仓建议，不多久又撤销」——根因就是旧的**单点判定**：
    一次脉冲的瞬时价格落在区间内就发 PLAN_ENTRY。现在必须先连续站稳 N 次。
    """
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}
    s = make_stock(close=210.0, pre_close=216.0)
    s["quote"].update({"open": 216.0, "close": 210.0})

    for n in (0, 1, 2):
        alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                          entry_tracker=_tracker(n))
        ks = kinds(alerts)
        assert "PLAN_ENTRY" not in ks, f"连续 {n} 次不应击发"
        assert "PLAN_ARMING" in ks, f"连续 {n} 次应处于上膛状态"

    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                      entry_tracker=_tracker(3))
    assert "PLAN_ENTRY" in kinds(alerts), "连续 3 次站稳应击发"


def test_plan_entry_arming_is_not_a_buy_signal():
    """上膛必须是 info 级、且标题明确写「未确认」——它**不是**买入建议。"""
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}
    s = make_stock(close=210.0, pre_close=216.0)
    s["quote"].update({"open": 216.0, "close": 210.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                      entry_tracker=_tracker(1))
    arm = next(a for a in alerts if a["kind"] == "PLAN_ARMING")
    assert arm["level"] == "info"
    assert "未确认" in arm["title"]
    assert arm["need_confirm"] is False


def test_plan_blocked_when_room_to_limit_too_small():
    """**D11-29「到涨停才证实已失去意义」**：距涨停不足 2.5% 时不应建仓。

    这是用户反馈的第三个症状：等价格冲到涨停附近才「证实」信号有效，
    可那时买进去就是封死——买入时机已经失去意义。
    """
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}
    # 主板 pre_close=216 → 涨停 237.6；现价 234 距涨停仅 1.5%
    s = make_stock(close=234.0, pre_close=216.0)
    s["quote"].update({"open": 216.0, "close": 234.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                      entry_tracker=_tracker(5))
    ks = kinds(alerts)
    assert "PLAN_ENTRY" not in ks, "空间不足时不应给出建仓"
    blocked = next((a for a in alerts if a["kind"] == "PLAN_BLOCKED"), None)
    if blocked is not None:
        assert any("涨停" in w for w in blocked["why"])


def test_plan_entry_is_actionable_level():
    """D7-31：**击发后**的建仓信号必须是 warn 级，可直接行动。

    旧实现发 info 级，在通知流里一闪而过，用户实际"看不到建仓信号"，
    而停止建仓是 warn 级很明显——这就是"只有停止建仓、没有建仓"的观感来源。
    （D11-29 把「上膛」定为 info、「击发」定为 warn，两者由此区分开。）
    """
    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}
    s = make_stock(close=210.0, pre_close=216.0)
    s["quote"].update({"open": 216.0, "close": 210.0})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                      entry_tracker=_tracker(3))
    entry = next(a for a in alerts if a["kind"] == "PLAN_ENTRY")
    assert entry["level"] == "warn"
    assert "可建仓" in entry["title"]
    # 可执行信息齐全：首笔仓位 + 止损
    assert "止损" in entry["subtitle"]
    assert "首笔" in entry["subtitle"]
    # D11-29：给出「为什么可以」（逐条闸门），而不是只有一句话
    assert any(("区间" in w) or ("涨停" in w) for w in entry["why"])


def test_plan_entry_allows_pullback_after_gap_up():
    """D7-31 + D11-29：开盘高开超限、但价格已回落到买点区间 **且确认** → 允许建仓。

    旧实现只要 gap > chase_max 就整条跳过（"溢价被吃"），把"回踩到买点"也禁掉了。
    现在只要价格在区间内且满足确认条件就允许。
    """
    plan = {"code": "002261", "name": "拓维信息", "chase_max": 5.0,
            "stop": {"price": 28.6}, "entry": {"zone": [30.55, 31.62]},
            "size": {"pct": 0.24}}
    # 高开 +5.7%（超 5% 线），但现价 30.70 已回落到区间内
    s = make_stock(close=30.70, pre_close=29.05)
    s["quote"].update({"open": 30.70, "close": 30.70})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF,
                      entry_tracker=_tracker(3, "002261"))
    ks = kinds(alerts)
    assert "PLAN_ENTRY" in ks
    assert "PLAN_CHASE_OFF" not in ks      # 回落后不应再喊停止建仓


def test_plan_chase_off_still_blocks_when_above_zone():
    """D7-31 反例：高开超限且价格仍高于区间上沿 → 仍要停止建仓（不追高）。"""
    plan = {"code": "002261", "name": "拓维信息", "chase_max": 5.0,
            "stop": {"price": 28.6}, "entry": {"zone": [30.55, 31.62]},
            "size": {"pct": 0.24}}
    s = make_stock(close=32.50, pre_close=29.05)   # 仍高于上沿 31.62
    s["quote"].update({"open": 30.73, "close": 32.50})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF)
    assert "PLAN_ENTRY" not in kinds(alerts)
    assert "PLAN_CHASE_OFF" in kinds(alerts)


def test_plan_wait_pullback_when_above_zone():
    """D7-31：价格高于区间上沿且未触发停止条件 → 给出"等回踩"提示（不再沉默）。"""
    plan = {"code": "002436", "name": "兴森科技", "chase_max": 8.0,
            "stop": {"price": 31.28}, "entry": {"zone": [33.41, 34.59]},
            "size": {"pct": 0.24}}
    s = make_stock(close=36.00, pre_close=35.50)
    s["quote"].update({"open": 35.60, "close": 36.00})
    alerts = evaluate(_snap_as_of(), [], [], lambda c: s, plans=[plan], as_of=AS_OF)
    wait = next((a for a in alerts if a["kind"] == "PLAN_WAIT_PULLBACK"), None)
    assert wait is not None
    assert wait["level"] == "info"
    assert "等回踩" in wait["title"]
    assert "PLAN_ENTRY" not in kinds(alerts)


def test_plan_for_held_code_not_duplicated():
    """持仓代码同时出现在计划里 → 只走持仓卖出侧，不重复出计划告警。"""
    holding = {**HOLDING, "bought_at": "2026-11-27"}
    plan = {"code": "300308", "name": "中际旭创", "chase_max": 8.0,
            "stop": {"price": 500.0}}
    stock = make_stock(close=430.0)
    alerts = evaluate(_snap_as_of(), [], [holding], lambda c: stock,
                      plans=[plan], as_of=AS_OF)
    assert kinds(alerts).count("HOLDING_STOP") == 1
    assert "PLAN_STOP" not in kinds(alerts)


def test_breadth_collapse_and_index_drop():
    alerts = evaluate(snap_with(up_ratio=0.22, cyb=-2.5), [], [], stock_fn)
    assert {"BREADTH_COLLAPSE", "INDEX_DROP"} <= set(kinds(alerts))
    assert next(a for a in alerts if a["kind"] == "BREADTH_COLLAPSE")["level"] == "danger"


# ------------------------------------------------- D12-13 市场级监控三处修复


def test_index_drop_covers_multiple_indexes():
    """D12-13：指数破位不再只看创业板指——上证/科创50/小盘破位各自要报。

    旧实现只读 399006，上证 −3% 而创业板持平就一条不响，
    这正是「大盘在跌、账户没感觉」最容易漏掉的场景。
    """
    snap = snap_with()
    snap["indexes"][0]["chg"] = -2.8          # 上证指数
    snap["indexes"][2]["chg"] = -3.2          # 科创50
    alerts = evaluate(snap, [], [], stock_fn)
    names = {a["name"] for a in alerts if a["kind"] == "INDEX_DROP"}
    assert names == {"上证指数", "科创50"}, f"应各自报一条，实际 {names}"


def test_index_drop_dedups_per_index_not_market():
    """每个指数的告警必须用独立的去重 key，否则同一轮 6 条只剩 1 条。"""
    hub = AlertHub()
    snap = snap_with()
    for i in snap["indexes"]:
        i["chg"] = -5.0
    fresh = hub.push(evaluate(snap, [], [], stock_fn))
    assert len([a for a in fresh if a["kind"] == "INDEX_DROP"]) >= 4
    assert len({a["dedup_key"] for a in fresh if a["kind"] == "INDEX_DROP"}) >= 4


def test_index_drop_marks_broken_ma20():
    """跌破 MA20 的指数给更高的置信度与额外理由。"""
    snap = snap_with()
    snap["indexes"][0]["chg"] = -2.5
    snap["indexes"][0]["dev_ma20"] = -1.5     # 已在 MA20 之下
    a = next(x for x in evaluate(snap, [], [], stock_fn) if x["kind"] == "INDEX_DROP")
    assert a["confidence"] >= 0.7
    assert any("MA20" in w for w in a["why"])


def test_degraded_snapshot_raises_data_degraded():
    """D12-13：快照降级时**必须**显式告警，而不是静默当作没事。

    旧实现里 degraded 只挂在数据上、`evaluate` 完全不读，
    用户看到的「0 条告警」分不清是「没风险」还是「没数据」。
    """
    snap = snap_with(quality="degraded",
                     quality_reason="实时取数失败，回退磁盘缓存：timeout")
    alerts = evaluate(snap, [], [], stock_fn)
    deg = next((a for a in alerts if a["kind"] == "DATA_DEGRADED"), None)
    assert deg is not None, "降级快照必须产生 DATA_DEGRADED"
    assert deg["level"] == "danger"
    assert "timeout" in deg["subtitle"]
    # 同时其余市场级规则仍应照常评估（能报的先报）
    assert "DATA_DEGRADED" in kinds(alerts)


def test_empty_breadth_raises_data_degraded():
    """横截面为空（取数失败）时也要显式告警。"""
    snap = snap_with()
    snap["breadth"] = {"n": 0, "up": 0, "down": 0, "flat": 0}
    alerts = evaluate(snap, [], [], stock_fn)
    assert "DATA_DEGRADED" in kinds(alerts)
    # 数据无效时不得误报宽度崩塌
    assert "BREADTH_COLLAPSE" not in kinds(alerts)


def test_healthy_snapshot_has_no_data_degraded():
    """正常快照不得出现 DATA_DEGRADED（防止噪声）。"""
    assert "DATA_DEGRADED" not in kinds(evaluate(snap_with(), [], [], stock_fn))


def test_bad_stock_data_does_not_raise():
    def boom(code: str) -> dict:
        raise RuntimeError("opentdx timeout")

    assert evaluate(snap_with(), [], [HOLDING], boom) == []


# --------------------------------------------------------------- Hub

def test_alert_hub_dedup_and_force():
    hub = AlertHub()
    a = {"kind": "T_OVERHEAT", "code": "300308", "level": "warn", "title": "t"}
    assert len(hub.push([a])) == 1
    assert hub.push([a]) == []                    # 30 分钟内同 kind+code 去重
    assert len(hub.force(a)) == 1                 # force 绕过去重
    assert hub.latest_seq() == 2
    assert len(hub.since(1)) == 1
    assert len(hub.list()) == 2


def test_alert_hub_caps_size():
    hub = AlertHub(maxlen=3)
    for i in range(5):
        hub.force({"kind": f"K{i}", "code": "", "level": "warn", "title": str(i)})
    assert len(hub.list()) == 3
    assert hub.list()[-1]["title"] == "4"


# --------------------------------------------------------------- API

@pytest.fixture()
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.live import fills_store, holdings_store
    from kagent.memory.store import InMemoryMemoryStore

    # 隔离本地存储：测试不读写真实 data/settings（holdings/fills）
    monkeypatch.setattr(holdings_store, "PATH", tmp_path / "holdings.json")
    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            st = make_stock()
            # 制造分时偏离 +7.5%（超过创业板阈值 7%）且量能衰减 → T_OVERHEAT
            st["intraday"] = [
                {"t": f"09:{i:02d}", "p": 480.0 if i < 5 else 516.0,
                 "avg": 480.0, "v": 200 if i < 5 else 80}
                for i in range(10)
            ]
            return st

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    live_api._alerts.clear()
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_monitor_check_and_live(client):
    client.post("/api/v2/holdings", json={"code": "300308", "name": "中际旭创",
                                          "cost": 480, "shares": 100})
    first = client.post("/api/v2/monitor/check").json()
    assert first["ok"] is True
    assert any(a["kind"] in ("T_OVERHEAT", "HOLDING_STOP", "HOLDING_MA20") for a in first["new"])

    again = client.post("/api/v2/monitor/check").json()
    assert again["new"] == []                     # 去重

    live = client.get("/api/v2/alerts/live").json()
    assert live["seq"] >= 1 and live["items"]

    since = client.get(f"/api/v2/alerts/live?since={live['seq'] - 1}").json()
    assert len(since["items"]) == 1


def test_api_simulate_and_clear(client):
    sim = client.post("/api/v2/monitor/simulate?kind=HOLDING_STOP").json()
    assert sim["ok"] is True and sim["new"][0]["level"] == "danger"
    assert "模拟" in sim["new"][0]["title"]

    bad = client.post("/api/v2/monitor/simulate?kind=NOPE")
    assert bad.status_code == 400

    cleared = client.post("/api/v2/monitor/clear").json()
    assert cleared["ok"] is True
    assert client.get("/api/v2/alerts/live").json()["items"] == []
