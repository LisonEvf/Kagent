"""交易计划层测试：买点/止损/目标/仓位、持仓卖出侧、时段清单、持仓存储与 API。

全部离线：行情用固定假数据，持仓文件指到 tmp_path。
"""

from __future__ import annotations

import pytest

from kagent.live import holdings_store
from kagent.live.action import (
    _atr,
    build_action,
    build_holding,
    build_plan,
    build_windows,
)
from kagent.live.judgements import build_judgements
from tests.test_live_v2 import make_snapshot


def make_bars(n: int = 40, start: float = 400.0) -> list[dict]:
    bars = []
    price = start
    for i in range(n):
        step = 1.01 if i % 4 else 0.985
        o = price
        price = round(price * step, 2)
        bars.append({
            "d": f"2026-1{1 + i // 28}-{i % 28 + 1:02d}",
            "o": o, "h": round(max(o, price) * 1.03, 2),
            "l": round(min(o, price) * 0.97, 2), "c": price,
            "v": 1e7, "amt": price * 1e7, "turnover": 4.0,
        })
    return bars


def make_stock(close: float = 516.15, chg: float = 19.98, pre_close: float | None = None) -> dict:
    """构造行情夹具。

    ``pre_close`` 缺省按 ``close / (1 + chg%)`` 反推，保证 ``chg`` 与价格自洽。
    需要「非涨停」形态时显式传 ``chg``（如 1.5）或直接给 ``pre_close``，
    否则默认的 ``chg=19.98`` 在创业板会被 ``is_limit_up`` 判为涨停。
    """
    bars = make_bars(40, start=close / 1.2)
    bars[-1]["c"] = close
    bars[-1]["h"] = close
    pc = pre_close if pre_close is not None else round(close / (1 + chg / 100), 2)
    real_chg = round((close / pc - 1) * 100, 2) if pc else chg
    return {
        "code": "300308", "name": "中际旭创",
        "quote": {"close": close, "pre_close": pc,
                  "open": close * 0.98, "high": close, "low": close * 0.95,
                  "chg": real_chg, "amount_yi": 333.97, "turnover": 6.38, "vol_ratio": 1.44,
                  "main_net_yi": 39.63, "main_net_5d_yi": 51.28},
        "kline": bars,
        "chip": {"peak": close * 0.82, "profit_ratio": 0.55,
                 "range90": [close * 0.75, close * 1.9], "avg_cost": close * 1.15},
    }


def leader(chg: float = 19.98, main_net: float = 39.63) -> dict:
    return {"code": "300308", "name": "中际旭创", "chg": chg, "close": 516.15,
            "amount_yi": 333.97, "turnover": 6.38, "main_net_yi": main_net,
            "concepts": ["5G概念", "数据中心"], "sector": "5G概念", "sector_limit_ups": 207}


# --------------------------------------------------------------- 计划数学

def test_plan_levels_are_ordered_and_bounded():
    from kagent.data.limit_rules import max_stop_pct
    cards = build_judgements(make_snapshot())
    p = build_plan(leader(), make_stock(), cards)
    lo, hi = p["entry"]["zone"]
    assert lo < hi
    assert p["stop"]["price"] < lo < hi < p["target"]["t1"] < p["target"]["t2"]
    # 止损幅度封顶分板（D7-16）：300308 创业板 → 12%
    cap = max_stop_pct("300308", "中际旭创")
    assert -cap <= p["stop"]["pct"] <= 0.0
    assert p["rr"] >= 1.5
    assert 0 < p["size"]["pct"] <= 0.20
    assert p["size"]["risk_pct"] == 0.01
    # 仓位 × 止损幅度 ≈ 单笔风险 1%
    assert abs(p["size"]["pct"] * abs(p["stop"]["pct"]) / 100 - 0.01) < 0.004
    assert p["add"]["zone"][0] > lo  # 第二买点在突破今高之上


def test_plan_chase_ceiling_is_board_aware():
    """D7-16：溢价被吃线分板——创业板 8%、主板 5%（不再一刀切 5%）。"""
    cards = build_judgements(make_snapshot())
    p_gem = build_plan(leader(), make_stock(), cards)
    assert p_gem["chase_max"] == 8.0 and p_gem["board"] == "创业板"
    assert any("高开 >8%" in f for f in p_gem["falsify"])
    assert ">8%" in p_gem["entry"]["trigger"] or "8%" in p_gem["entry"]["trigger"]

    main_leader = {**leader(), "code": "600498", "name": "烽火通信", "chg": 9.9}
    p_main = build_plan(main_leader, make_stock(), cards)
    assert p_main["chase_max"] == 5.0 and p_main["board"] == "主板"
    assert any("高开 >5%" in f for f in p_main["falsify"])


def test_limit_up_stance_requires_auction_confirm():
    cards = build_judgements(make_snapshot())
    p = build_plan(leader(chg=19.98), make_stock(), cards)
    assert p["stance"] == "只做竞价确认"
    assert any("高开 >8%" in f for f in p["falsify"])  # 创业板溢价被吃线 8%


def test_limit_up_stance_mainboard_10pct():
    """D7-16：主板 +9.9% 即涨停 → 「只做竞价确认」（旧版 chg≥19 判据会漏掉主板）。"""
    cards = build_judgements(make_snapshot())
    main_leader = {**leader(), "code": "600498", "name": "烽火通信", "chg": 9.9}
    p = build_plan(main_leader, make_stock(), cards)
    assert p["stance"] == "只做竞价确认"


def test_overheat_stance_is_light_when_not_limit_up():
    cards = build_judgements(make_snapshot())
    risk = next(c for c in cards if c["agent"] == "RiskAgent")
    assert risk["confidence"] >= 0.75  # 真实数据里过热判断置信度高
    p = build_plan(leader(chg=8.0), make_stock(chg=8.0), cards)
    assert p["stance"] == "轻仓试错"


def test_flow_divergence_stance_is_observe():
    # 去掉过热卡（否则先命中「轻仓试错」），单测资金背离分支
    cards = [c for c in build_judgements(make_snapshot()) if c["agent"] != "RiskAgent"]
    p = build_plan(leader(chg=6.0, main_net=-3.2), make_stock(chg=6.0), cards)
    assert p["stance"] == "观察"


def test_atr_matches_manual_mean():
    bars = [{"h": 10, "l": 9, "c": 9.5}, {"h": 10.5, "l": 9.8, "c": 10.2},
            {"h": 10.8, "l": 10.0, "c": 10.6}]
    # TR: max(1.0, |10.5-9.5|, |9.8-9.5|)=1.0 ; max(1.0, |10.8-10.2|, |10.0-10.2|)=1.0
    assert abs(_atr(bars) - 0.9) < 1e-9


def test_plan_has_evidence_and_gaps():
    cards = build_judgements(make_snapshot())
    p = build_plan(leader(), make_stock(), cards)
    assert len(p["evidence"]) >= 3
    assert any("ATR" in e for e in p["evidence"])
    assert p["gaps"], "必须显式说明缺什么数据"


# --------------------------------------------------------------- 持仓

def test_holding_hold_when_above_ma20():
    h = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}
    plan = build_holding(h, make_stock(close=516.15))
    assert plan["pnl_pct"] == pytest.approx(7.53, abs=0.05)
    assert plan["action"] == "持有"
    # 止损 = max(成本×(1−分板地板), 5日低点×0.995)；创业板地板 −9%（D7-16）
    assert plan["stop"] >= round(480 * 0.91, 2) - 0.01
    assert plan["stop"] < plan["close"]


def test_holding_stop_out_when_below_stop():
    h = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}
    plan = build_holding(h, make_stock(close=430.0))
    assert plan["action"] == "止损离场"


def test_holding_reduce_when_below_ma20():
    # 构造下跌形态：现价低于 MA20 但高于止损
    stock = make_stock(close=505.0)
    bars = stock["kline"]
    for i, b in enumerate(bars[-20:]):
        b["c"] = 700 - i * 9
        b["h"] = b["c"] * 1.01
        b["l"] = b["c"] * 0.99
    stock["quote"]["close"] = 505.0
    h = {"code": "300308", "name": "中际旭创", "cost": 520.0, "shares": 100}
    plan = build_holding(h, stock)
    assert plan["action"] in ("减半观察", "止损离场")


# --------------------------------------------------------------- 时段

def test_windows_have_five_slots_and_actions():
    snap = make_snapshot()
    cards = build_judgements(snap)
    wins = build_windows(snap, cards)
    assert [w["id"] for w in wins] == ["auction", "open30", "intraday", "tail", "close"]
    for w in wins:
        assert w["goal"] and w["do"] and w["avoid"]
        assert len(w["look"]) == 3
        assert all(item["target"] for item in w["look"])
    assert "竞价" in wins[0]["label"]


def test_windows_use_live_fail_rate_and_no_static_ratio_target():
    """清单不能把已算好的炸板率写成待采集，也不能把全天均口径当盘中目标。"""
    snap = make_snapshot()
    snap["breadth"]["fail_rate"] = 0.25
    snap["liquidity"]["ratio"] = 0.17
    wins = build_windows(snap, build_judgements(snap))
    open30 = next(w for w in wins if w["id"] == "open30")
    look = {x["k"]: x for x in open30["look"]}
    assert look["炸板率"]["v"] == "25%" and look["炸板率"]["state"] == "live"
    assert look["芯片板块涨停"]["v"].startswith("当前 ")
    assert "收盘" not in look["芯片板块涨停"]["v"]
    assert any("有持仓则减半；空仓则停止开新仓" in x for x in open30["do"])
    intraday = next(w for w in wins if w["id"] == "intraday")
    flow = next(x for x in intraday["look"] if "两市成交" in x["k"])
    assert "累计/前5日全天均" in flow["k"]
    assert "不设目标" in flow["target"] and "0.9x" not in flow["target"]


def test_build_action_assembles_everything():
    snap = make_snapshot()
    cards = build_judgements(snap)
    holding = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}

    def stock_fn(code: str) -> dict:
        return make_stock()

    out = build_action(snap, cards, stock_fn, [holding])
    assert out["summary"]["headline"]
    assert out["summary"]["max_total"] == 0.6
    assert len(out["plans"]) >= 1
    assert len(out["holdings"]) == 1
    assert out["limits"]["risk_per_trade"] == 0.01
    assert out["gaps"]


def test_build_action_marks_execution_and_t_plus():
    snap = make_snapshot()
    cards = build_judgements(snap)
    fill = {"date": snap["as_of"], "code": "300308", "side": "buy",
            "price": 513.57, "shares": 100, "time": "09:31"}
    holding = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}
    out = build_action(snap, cards, lambda c: make_stock(), [holding], fills=[fill])
    p = out["plans"][0]
    assert p["execution"]["status"] == "executed"
    assert p["execution"]["fills_n"] == 1
    assert p["execution"]["avg_price"] == 513.57
    assert "已建仓" in p["t1"] and "T+2" in p["t2"]
    # 未买入的标的 → pending + 作废规则
    other = next(x for x in out["plans"] if x["code"] != "300308") if len(out["plans"]) > 1 else None
    if other:
        assert other["execution"]["status"] == "pending"
        assert "未执行" in other["t1"] and "作废" in other["t2"]
    # 持仓也有 T+1/T+2
    h = out["holdings"][0]
    assert "止损" in h["t1"] and "MA20" in h["t2"]


def test_build_action_survives_stock_error():
    snap = make_snapshot()
    cards = build_judgements(snap)

    def boom(code: str) -> dict:
        raise RuntimeError("opentdx timeout")

    out = build_action(snap, cards, boom, [{"code": "300308", "cost": 480, "shares": 100}])
    assert out["plans"] == [] and out["holdings"] == []


# --------------------------------------------------------------- T+1 门控（D7-17）

def test_build_action_t1_three_way_branches():
    """t1/t2 按「未建仓 / 当日建仓 / T-1 建仓」三分支，且计划带 position 状态。"""
    snap = make_snapshot()
    cards = build_judgements(snap)
    as_of = snap["as_of"]

    # ① 未建仓（无回单、无持仓）→ 出现卖出信号应停止建仓
    out = build_action(snap, cards, lambda c: make_stock(), [])
    p = out["plans"][0]
    assert p["position"]["state"] == "none"
    assert "未执行" in p["t1"] and "停止建仓" in p["t1"]
    assert "作废" in p["t2"]

    # ② 当日建仓（今日买入回单）→ T+1 锁定，被骗警示
    fill = {"date": as_of, "code": "300308", "side": "buy",
            "price": 513.57, "shares": 100, "time": "09:31"}
    out = build_action(snap, cards, lambda c: make_stock(), [], fills=[fill])
    p = out["plans"][0]
    assert p["position"]["state"] == "today" and p["position"]["sellable"] is False
    assert "当日已建仓" in p["t1"] and "卖不掉" in p["t1"]
    assert "离场" in p["t2"]

    # ③ T-1 建仓（holdings.bought_at 早于今日）→ 今日可卖、可做 T
    holding = {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100,
               "bought_at": "2026-11-25"}
    out = build_action(snap, cards, lambda c: make_stock(), [holding])
    p = out["plans"][0]
    assert p["position"]["state"] == "earlier" and p["position"]["sellable"] is True
    assert "今日可卖" in p["t1"] and "做 T" in p["t1"]
    h = out["holdings"][0]
    assert h["bought_at"] == "2026-11-25"
    assert "今日可卖" in h["t1"] and "止损" in h["t1"]

    # ④ 当日建仓的持仓卡 → 明确 T+1 锁定
    holding_today = {**holding, "bought_at": as_of}
    out = build_action(snap, cards, lambda c: make_stock(), [holding_today])
    h = out["holdings"][0]
    assert h["position"]["state"] == "today"
    assert "T+1 锁定" in h["t1"] and "不可卖" in h["t1"]


def test_holdings_store_bought_at_roundtrip():
    holdings_store.upsert_holding("300308", "中际旭创", 480.0, 100, bought_at="2026-11-27")
    assert holdings_store.list_holdings()[0]["bought_at"] == "2026-11-27"
    # 只改成本/股数（不传日期）→ 保留旧建仓日期，T+1 依据不丢
    holdings_store.upsert_holding("300308", "中际旭创", 500.0, 300)
    item = next(h for h in holdings_store.list_holdings() if h["code"] == "300308")
    assert item["cost"] == 500.0 and item["bought_at"] == "2026-11-27"
    # 非法日期 → ValueError（API 层转 400）
    with pytest.raises(ValueError):
        holdings_store.upsert_holding("300308", "x", 10, 100, bought_at="2026/11/27")
    with pytest.raises(ValueError):
        holdings_store.upsert_holding("300308", "x", 10, 100, bought_at="2026-13-01")


# --------------------------------------------------------------- 存储与 API

@pytest.fixture(autouse=True)
def tmp_holdings(tmp_path, monkeypatch):
    from kagent.live import fills_store
    monkeypatch.setattr(holdings_store, "PATH", tmp_path / "holdings.json")
    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")
    yield
    holdings_store.clear_holdings()


def test_holdings_store_roundtrip():
    holdings_store.upsert_holding("300308", "中际旭创", 480.0, 100)
    holdings_store.upsert_holding("300502", "新易盛", 220.0, 200)
    items = holdings_store.list_holdings()
    assert len(items) == 2
    # upsert 覆盖同代码
    holdings_store.upsert_holding("300308", "中际旭创", 500.0, 300)
    items = holdings_store.list_holdings()
    assert len(items) == 2
    assert next(h for h in items if h["code"] == "300308")["shares"] == 300
    holdings_store.remove_holding("300502")
    assert [h["code"] for h in holdings_store.list_holdings()] == ["300308"]


def test_holdings_store_validation():
    with pytest.raises(ValueError):
        holdings_store.upsert_holding("30030", "x", 10, 100)
    with pytest.raises(ValueError):
        holdings_store.upsert_holding("300308", "x", 0, 100)
    with pytest.raises(ValueError):
        holdings_store.upsert_holding("300308", "x", 10, 0)


def test_api_action_and_holdings(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            return make_stock()

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))

    add = client.post("/api/v2/holdings", json={
        "code": "300308", "name": "中际旭创", "cost": 480, "shares": 100,
    })
    assert add.status_code == 200 and add.json()["ok"] is True

    body = client.get("/api/v2/action").json()
    assert len(body["windows"]) == 5
    assert body["plans"] and body["plans"][0]["code"] == "300308"
    assert body["holdings"][0]["shares"] == 100
    assert body["summary"]["max_new_positions"] >= 0

    bad = client.post("/api/v2/holdings", json={"code": "abc", "cost": 1, "shares": 1})
    assert bad.status_code == 400

    deleted = client.delete("/api/v2/holdings/300308")
    assert deleted.status_code == 200
    assert client.get("/api/v2/holdings").json()["items"] == []
