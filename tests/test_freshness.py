"""数据新鲜度与主动性测试：午休节奏 / 行情切片 / 告警→讨论流 / 新增规则。"""

from __future__ import annotations

from datetime import datetime

import pytest

from kagent.live import pulse
from kagent.live.monitor import alert_to_message, evaluate
from kagent.live.service import market_open_now, session_phase
from tests.test_action import make_stock
from tests.test_live_v2 import make_snapshot


def kinds(alerts):
    return [a["kind"] for a in alerts]


# --------------------------------------------------------------- 午休/节奏

def test_lunch_is_not_market_open():
    lunch = datetime(2026, 11, 30, 12, 0)
    phase, note = session_phase(lunch)
    assert phase == "INTRADAY_MONITOR"
    assert "午间休市" in note
    assert market_open_now(lunch) is False
    assert market_open_now(datetime(2026, 11, 30, 10, 0)) is True
    assert market_open_now(datetime(2026, 11, 30, 11, 45)) is False
    assert market_open_now(datetime(2026, 11, 30, 13, 30)) is True
    assert market_open_now(datetime(2026, 11, 28, 10, 0)) is False   # 周六


def test_poll_interval_slows_at_lunch():
    """午休（11:30–13:00）降频到 LUNCH_POLL_S（D7-30），且同时停用 LLM。"""
    from kagent.live.pulse import LUNCH_POLL_S, llm_allowed

    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 10, 0)) == 30
    # 午休：比盘中慢一个量级
    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 12, 0)) == LUNCH_POLL_S
    assert LUNCH_POLL_S >= 180
    # 边界：11:29 仍在盘中节奏，11:30 起降频，12:59 仍休市，13:00 恢复
    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 11, 29)) == 30
    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 11, 30)) == LUNCH_POLL_S
    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 12, 59)) == LUNCH_POLL_S
    assert pulse.poll_interval("INTRADAY_MONITOR", datetime(2026, 11, 30, 13, 0)) == 30

    # 午休停 LLM（脉冲驱动的阶段分析/叙述重算），非午休放行
    assert llm_allowed(datetime(2026, 11, 30, 12, 0)) is False
    assert llm_allowed(datetime(2026, 11, 30, 10, 0)) is True
    assert llm_allowed(datetime(2026, 11, 30, 13, 5)) is True
    # 周末不是「午休」，即使时间落在 11:30–13:00
    assert llm_allowed(datetime(2026, 11, 28, 12, 0)) is True

    assert pulse.poll_interval("AUCTION", datetime(2026, 11, 30, 9, 20)) == 20
    assert pulse.poll_interval("IDLE", datetime(2026, 11, 30, 20, 0)) == 600


def test_trading_phases_and_market_ttl(monkeypatch):
    """快照 TTL 分时段（D7-15），且**与跑测试的时刻无关**。

    原实现直接用 ``datetime.now()`` 判时段，导致盘后跑 CI 必然失败
    （返回 300s 而断言 ≤120）。这里把 ``session_phase`` 固定到指定时刻，
    覆盖全部四档。
    """
    from kagent.live import service as service_mod
    from kagent.live.service import LiveMarketService

    svc = LiveMarketService()

    def ttl_at(now: datetime) -> int:
        """把 session_phase 固定为 now 对应的真实时段，再取 TTL。"""
        phase = session_phase(now)          # 用真实实现算出该时刻的时段
        monkeypatch.setattr(service_mod, "session_phase", lambda: phase)
        return svc._snap_ttl()

    cases = [
        (datetime(2026, 11, 30, 9, 20), 30),    # 集合竞价
        (datetime(2026, 11, 30, 9, 45), 30),    # 开盘验证
        (datetime(2026, 11, 30, 10, 30), 30),   # 盘中
        (datetime(2026, 11, 30, 14, 30), 30),   # 做 T 窗口
        (datetime(2026, 11, 30, 15, 10), 120),  # 收盘日志
        (datetime(2026, 11, 30, 20, 0), None),  # 盘后 → max(ttl_s, 300)
        (datetime(2026, 11, 28, 10, 0), None),  # 周六 → 同上
    ]
    for now, expected in cases:
        ttl = ttl_at(now)
        if expected is None:
            assert ttl == max(svc.ttl_s, 300), f"{now} -> {ttl}"
        else:
            assert ttl == expected, f"{now} -> {ttl}"

    monkeypatch.undo()


# --------------------------------------------------------------- 新增告警规则

def stock_fn(code: str) -> dict:
    return make_stock(close=516.15)


def test_breadth_surge_and_decay():
    surge = evaluate(make_snapshot(), [], [], stock_fn, prev_limit_up_n=300)
    assert "BREADTH_SURGE" in kinds(surge)
    decay = evaluate(make_snapshot(), [], [], stock_fn, prev_limit_up_n=1200)
    assert "BREADTH_DECAY" in kinds(decay)
    calm = evaluate(make_snapshot(), [], [], stock_fn, prev_limit_up_n=520)
    assert "BREADTH_SURGE" not in kinds(calm) and "BREADTH_DECAY" not in kinds(calm)


def test_plan_entry_alert_when_price_in_zone():
    """价格进入买点区间 → 给出建仓信号（D11-29：需先连续站稳，故预置跟踪器）。

    注意：``make_snapshot`` 的行情是**贴着涨停**的（300308 涨 19.98%，20cm 票），
    D11-29 的「空间闸门」会正确地把它判成不建仓——这正是用户反馈的
    「到涨停才证实已失去意义」。所以这里用一条**有空间**的计划来验证"击发"路径。
    """
    from kagent.live import entry_gate

    plans = [{
        "code": "300308", "name": "中际旭创",
        "entry": {"zone": [500.0, 515.0]},     # 现价 516 附近、涨停 516.24 → 仍无空间
        "stop": {"price": 480.79},
        "size": {"pct": 0.125},
        "chase_max": 25,
    }]

    def wide_stock(code: str):
        """把现价压到「距涨停还有 8%」的位置，模拟正常的可建仓场景。"""
        s = stock_fn(code)
        q = dict(s["quote"])
        q["close"] = 478.0          # 涨停 516.24 → 空间约 8%
        q["high"] = 480.0
        return {**s, "quote": q}

    as_of = make_snapshot()["as_of"]
    tr = entry_gate.EntryTracker()
    tr.roll(as_of)
    for _ in range(entry_gate.DEFAULTS["confirm_ticks"] - 1):
        tr.tick("300308", True)
    plans[0]["entry"]["zone"] = [470.0, 480.0]
    alerts = evaluate(make_snapshot(), [], [], wide_stock, plans=plans,
                      fills=[], as_of=as_of, entry_tracker=tr)
    entry = next((a for a in alerts if a["kind"] == "PLAN_ENTRY"), None)
    assert entry is not None, kinds(alerts)
    assert "买点区间" in entry["title"]
    # D11-29：击发后需要人工确认（不再是"看到即买"）
    assert entry["need_confirm"] is True


def test_plan_entry_blocked_when_too_close_to_limit():
    """D11-29：贴着涨停（无空间）时**不得**给出建仓信号。

    这是用户原话「到涨停才证实已经失去了意义」的直接回归——
    旧实现只要价格在区间内就发 PLAN_ENTRY，哪怕此时距涨停只剩 0.2%。
    """
    from kagent.live import entry_gate

    plans = [{
        "code": "300308", "name": "中际旭创",
        "entry": {"zone": [510.0, 520.0]},
        "stop": {"price": 480.79},
        "size": {"pct": 0.125},
        "chase_max": 25,
    }]
    as_of = make_snapshot()["as_of"]
    tr = entry_gate.EntryTracker()
    tr.roll(as_of)
    for _ in range(5):
        tr.tick("300308", True)
    alerts = evaluate(make_snapshot(), [], [], stock_fn, plans=plans,
                      fills=[], as_of=as_of, entry_tracker=tr)
    ks = kinds(alerts)
    assert "PLAN_ENTRY" not in ks, "贴涨停时不应建仓"
    blocked = next((a for a in alerts if a["kind"] == "PLAN_BLOCKED"), None)
    assert blocked is not None
    assert any("涨停" in w for w in blocked["why"])


def test_plan_entry_not_triggered_above_zone():
    plans = [{
        "code": "300308", "name": "中际旭创",
        "entry": {"zone": [400.0, 410.0]},
        "stop": {"price": 380.0},
        "size": {"pct": 0.1},
        "chase_max": 5,
    }]
    alerts = evaluate(make_snapshot(), [], [], stock_fn, plans=plans, fills=[],
                      as_of=make_snapshot()["as_of"])
    assert "PLAN_ENTRY" not in kinds(alerts)


# --------------------------------------------------------------- 告警 → 消息

def test_alert_to_message_maps_agent_and_text():
    alert = {
        "id": "LA-HOLDING_STOP-300308-1",
        "kind": "HOLDING_STOP", "level": "danger",
        "code": "300308", "name": "中际旭创",
        "title": "中际旭创 跌破止损 451.20",
        "subtitle": "现价 440.00",
        "why": ["止损位 451.20", "按纪律执行"],
        "t1": {"headline": "T-1 建仓 · 今日可卖"},
    }
    msg = alert_to_message(alert)
    assert msg["agent"] == "RiskAgent" and msg["role_key"] == "risk"
    assert msg["tone"] == "block"
    assert "止损位" in msg["text"] and "今日可卖" in msg["text"]
    assert msg["event_id"] == alert["id"]
    assert msg["id"] == f"LM-{alert['id']}"


def test_alert_to_message_default_agent_for_unknown_kind():
    msg = alert_to_message({"id": "X", "kind": "SOMETHING_NEW", "title": "t", "why": []})
    assert msg["agent"] == "IntradaySentinel" and msg["role_key"] == "sentinel"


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
            return make_stock()

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    live_api._alerts.clear()
    with live_api._msg_lock:
        live_api._messages.clear()
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_market_slice_and_pulse(client):
    body = client.get("/api/v2/market").json()
    assert body["market"]["breadth"]["limit_up"] >= 1
    assert body["meta"]["collected_at"]
    assert body["pulse"]["interval_s"] >= 5
    assert body["watchlist"]["L2"]

    pulse_body = client.get("/api/v2/pulse").json()
    assert "interval_s" in pulse_body and "trading" in pulse_body


def test_api_messages_after_monitor_check(client):
    client.post("/api/v2/monitor/check")
    body = client.get("/api/v2/messages").json()
    assert body["n"] >= 0
    for m in body["items"]:
        assert m["agent"] and m["text"]
        assert m["id"].startswith(("LM-", "PA-"))   # 告警消息 / 阶段分析消息
