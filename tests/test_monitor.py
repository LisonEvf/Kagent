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
    stock = make_stock(close=500.0)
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
    hot = {"300308": {"deviation_pct": 6.2, "vol_ratio": 0.7, "avg": 480.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], stock_fn, auction_t=hot)
    assert "T_OVERHEAT" in kinds(alerts)
    a = next(x for x in alerts if x["kind"] == "T_OVERHEAT")
    assert "反 T" in " ".join(a["why"])

    cold = {"300308": {"deviation_pct": -5.5, "vol_ratio": 0.6, "avg": 500.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], stock_fn, auction_t=cold)
    assert "T_OVERSOLD" in kinds(alerts)


def test_t_needs_volume_decay():
    hot_but_volume = {"300308": {"deviation_pct": 6.2, "vol_ratio": 1.4, "avg": 480.0}}
    alerts = evaluate(snap_with(), [], [HOLDING], stock_fn, auction_t=hot_but_volume)
    assert "T_OVERHEAT" not in kinds(alerts)


def test_breadth_collapse_and_index_drop():
    alerts = evaluate(snap_with(up_ratio=0.22, cyb=-2.5), [], [], stock_fn)
    assert {"BREADTH_COLLAPSE", "INDEX_DROP"} <= set(kinds(alerts))
    assert next(a for a in alerts if a["kind"] == "BREADTH_COLLAPSE")["level"] == "danger"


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
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            st = make_stock()
            # 制造分时偏离 +6% 且量能衰减 → T_OVERHEAT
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
