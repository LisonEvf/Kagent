"""1 秒逐笔层 + 分阶段分析测试（全部离线）。"""

from __future__ import annotations

import json
import time

import pytest

from kagent.live.analyst import PROFILES, PhaseAnalyst, analysis_to_message
from kagent.live.fast import FastTicker
from kagent.llm.providers import OfflineProvider, ProviderResult
from tests.test_live_v2 import make_snapshot


# --------------------------------------------------------------- FastTicker

class FakeClient:
    def stock_symbol_info(self, mk, code):
        return {"name": f"标的{code}", "pre_close": 100.0, "close": 101.0,
                "amount": 1e9, "vol": 1000}


class FakeService:
    def market_snapshot(self, force: bool = False) -> dict:
        return {"leaders": []}


def test_fast_ticker_build_indexes(monkeypatch):
    from kagent.data import gateway as gw

    monkeypatch.setattr(gw, "new_tdx_client", lambda: FakeClient())
    t = FastTicker(FakeService())  # type: ignore[arg-type]
    tick = t._build()
    assert tick["quality"] in ("ok", "degraded")
    assert len(tick["indexes"]) == 6
    assert tick["indexes"][0]["chg"] == 1.0
    assert tick["trading"] in (True, False)
    assert tick["auction"]["active"] in (True, False)


def test_fast_ticker_loop_increments_seq(monkeypatch):
    import kagent.live.fast as fast_mod
    from kagent.data import gateway as gw

    monkeypatch.setattr(gw, "new_tdx_client", lambda: FakeClient())
    monkeypatch.setattr(fast_mod, "market_open_now", lambda: True)
    t = FastTicker(FakeService(), interval_s=0.5)  # type: ignore[arg-type]
    t.start()
    time.sleep(1.2)
    t.stop()
    assert t.latest()["seq"] >= 1
    assert t.latest()["indexes"]


# --------------------------------------------------------------- PhaseAnalyst

def test_profiles_cover_all_phases_with_responsibility():
    assert set(PROFILES) >= {"AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR",
                             "T_WINDOW", "CLOSE_JOURNAL", "IDLE"}
    agents = {p["agent"] for p in PROFILES.values()}
    assert {"AuctionAgent", "Open30Agent", "IntradaySentinel", "TTradingAgent",
            "JournalAgent", "ReviewAgent"} <= agents
    # 竞价窗口最短、盘后最长
    assert PROFILES["AUCTION"]["min_interval"] < PROFILES["INTRADAY_MONITOR"]["min_interval"]
    assert PROFILES["IDLE"]["min_interval"] > PROFILES["CLOSE_JOURNAL"]["min_interval"]


def test_template_analysis_for_every_phase():
    snap = make_snapshot()
    analyst = PhaseAnalyst(OfflineProvider())
    for phase in PROFILES:
        a = analyst.analyze(phase, snap, {"t": "10:00:00", "indexes": []})
        assert a["phase"] == phase and a["agent"] == PROFILES[phase]["agent"]
        assert a["headline"] and a["view"] and a["falsify"]
        assert 0.3 <= a["confidence"] <= 0.9
        assert a["evidence"]
        assert a["source"] == "template"
    assert set(analyst.history()) == set(PROFILES)
    assert analyst.latest("AUCTION")["phase"] == "AUCTION"


def test_preopen_no_quote_is_data_not_ready_not_crash():
    """盘前无报价（n=0 / up_ratio=None / 指数 chg=None）不能 TypeError，
    也不能把 0 家/0% 当事实；应明确“数据未就绪”。"""
    snap = make_snapshot()
    snap["breadth"].update({"n": 0, "up": 0, "down": 0, "limit_up": 0,
                            "limit_down": 0, "up_ratio": None, "median": None})
    snap["liquidity"].update({"amount_yi": None, "ratio": None})
    snap["structure"] = {"type": "未知"}
    for x in snap["indexes"]:
        x["chg"] = None
        x["no_quote"] = True
    a = PhaseAnalyst(OfflineProvider()).analyze(
        "AUCTION", snap, {"t": "09:20:00", "indexes": [{"code": "399006", "chg": None}]})
    assert a["data_ready"] is False
    assert a["confidence"] == 0.0
    assert "数据未就绪" in a["headline"]
    text = " ".join([a["headline"], a["view"], *a["evidence"]])
    assert "0%" not in text and "0.00%" not in text
    assert "涨停 0 家" not in text


def test_open30_static_full_day_ratio_is_not_used_as_intraday_direction():
    """0.17x 是“累计/全天均”，不能据此说量能不足或涨停未扩张（本次 P0）。"""
    snap = make_snapshot()
    snap["breadth"].update({"limit_up": 24, "limit_down": 12, "up_ratio": 0.31,
                            "fail_rate": 0.25})
    snap["liquidity"] = {"amount_yi": 2405.0, "ratio": 0.17,
                         "state": "CONTRACTING"}
    snap["structure"] = {"type": "撤退"}
    a = PhaseAnalyst(OfflineProvider()).analyze("OPEN_VERIFY", snap)
    joined = " ".join([a["headline"], a["view"], *a["evidence"]])
    assert "涨停未扩张" not in joined
    assert "量能不足" not in joined
    assert "持仓减半" not in joined
    assert "未做同时点归一" in joined or "非同时点" in joined
    assert a["data_ready"] is True


def test_open30_uses_same_time_ratio_when_present():
    snap = make_snapshot()
    snap["breadth"].update({"limit_up": 24, "limit_down": 12, "up_ratio": 0.31,
                            "fail_rate": 0.25})
    snap["liquidity"] = {"amount_yi": 2405.0, "ratio": 0.17,
                         "ratio_same_time": 0.91, "state": "NEUTRAL"}
    snap["structure"] = {"type": "撤退"}
    a = PhaseAnalyst(OfflineProvider()).analyze("OPEN_VERIFY", snap)
    assert "同时点量能 0.91x" in a["headline"]
    assert "同时点量能 0.91x" in a["view"]


def test_auction_with_none_index_chg_and_valid_breadth_does_not_crash():
    """有效宽度 + 无报价指数：显示待开盘占位，不做 :+.2f 的 None 格式化。"""
    snap = make_snapshot()
    for x in snap["indexes"]:
        x["chg"] = None
    a = PhaseAnalyst(OfflineProvider()).analyze(
        "AUCTION", snap, {"t": "09:20:00", "indexes": [{"code": "399006", "chg": None}]})
    joined = " ".join([a["headline"], a["view"], *a["evidence"]])
    assert a["data_ready"] is True
    assert "待开盘" in joined
    assert "None" not in joined and "nan" not in joined


def test_due_respects_min_interval():
    snap = make_snapshot()
    analyst = PhaseAnalyst(OfflineProvider())
    assert analyst.due("INTRADAY_MONITOR") is True
    analyst.analyze("INTRADAY_MONITOR", snap)
    assert analyst.due("INTRADAY_MONITOR") is False
    # 竞价窗口 45s，不会被盘中节奏影响
    assert analyst.due("AUCTION") is True


def test_analysis_message_shape():
    snap = make_snapshot()
    a = PhaseAnalyst(OfflineProvider()).analyze("AUCTION", snap,
                                                extra={"board_ratio": 0.81,
                                                       "board_name": "芯片",
                                                       "leader_open": 1.11})
    msg = analysis_to_message(a)
    assert msg["agent"] == "AuctionAgent" and msg["role_key"] == "auction"
    assert msg["text"].startswith(a["headline"])
    assert msg["tag"].startswith("阶段分析")
    assert msg["id"].startswith("PA-AUCTION-")


class FakeProvider:
    name = "fake"

    def __init__(self, text: str):
        self.text = text
        self.calls = 0
        self.kwargs: dict = {}

    def complete(self, *a, **kw):
        self.calls += 1
        self.kwargs = kw
        return ProviderResult(text=self.text, model="fake-model", provider="fake", latency_ms=5)


def test_llm_analysis_accepted():
    snap = make_snapshot()
    good = json.dumps({
        "headline": "盘中抱团延续：涨停 534 家",
        "view": "量能 1.36 倍支撑，主线未散，持有为主。",
        "confidence": 0.72,
        "evidence": ["涨停 534 家", "量能 1.36 倍"],
        "falsify": "涨停跌回 207 家以下则证伪",
    }, ensure_ascii=False)
    analyst = PhaseAnalyst(FakeProvider(good))
    a = analyst.analyze("INTRADAY_MONITOR", snap)
    assert a["source"] == "llm" and a["confidence"] == 0.72
    assert a["model"] == "fake-model"


def test_llm_analysis_uses_runtime_output_budget(monkeypatch):
    from types import SimpleNamespace

    from kagent.llm import settings_store

    monkeypatch.setattr(settings_store, "effective", lambda: SimpleNamespace(
        llm_max_output_tokens=4321, llm_reasoning_mode="off", llm_model="fake-model"))
    good = json.dumps({
        "headline": "盘中抱团延续：涨停 534 家",
        "view": "量能 1.36 倍支撑，主线未散。",
        "confidence": 0.72,
        "evidence": ["涨停 534 家", "量能 1.36 倍"],
        "falsify": "涨停跌回 207 家以下则证伪",
    }, ensure_ascii=False)
    provider = FakeProvider(good)
    provider.model = "fake-model"
    a = PhaseAnalyst(provider).analyze("INTRADAY_MONITOR", make_snapshot())
    assert a["source"] == "llm"
    assert provider.kwargs["max_tokens"] == 4321


def test_llm_analysis_rejected_on_bad_number():
    snap = make_snapshot()
    bad = json.dumps({"headline": "涨停 9999 家", "view": "主线很强。",
                      "confidence": 0.9, "evidence": [], "falsify": "x"}, ensure_ascii=False)
    analyst = PhaseAnalyst(FakeProvider(bad))
    a = analyst.analyze("INTRADAY_MONITOR", snap)
    assert a["source"] == "template"       # 数字白名单拒绝 → 回退模板
    assert "9999" not in a["headline"]


def test_llm_analysis_rejected_on_forbidden_words():
    snap = make_snapshot()
    bad = json.dumps({"headline": "建议买入主线", "view": "满仓。",
                      "confidence": 0.9, "evidence": [], "falsify": "x"}, ensure_ascii=False)
    a = PhaseAnalyst(FakeProvider(bad)).analyze("INTRADAY_MONITOR", snap)
    assert a["source"] == "template"


# --------------------------------------------------------------- API

@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore
    from tests.test_action import make_stock

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            return make_stock()

    class StubFast:
        def latest(self) -> dict:
            return {"t": "10:00:01", "seq": 7, "quality": "ok", "trading": True,
                    "indexes": [{"code": "000001", "name": "上证指数", "price": 3600.0,
                                 "chg": 1.0, "amount_yi": 9000.0}],
                    "leaders": [], "holdings": [], "auction": {"active": False, "leaders": []}}

    monkeypatch.setattr(live_api, "_service", Stub())
    monkeypatch.setattr(live_api, "_fast", StubFast())
    monkeypatch.setattr(live_api, "_analyst", PhaseAnalyst(OfflineProvider()))
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    with live_api._msg_lock:
        live_api._messages.clear()
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_tick(client):
    t = client.get("/api/v2/tick").json()
    assert t["seq"] == 7 and t["trading"] is True
    assert t["indexes"][0]["price"] == 3600.0


def test_api_analysis_run_and_get(client):
    run = client.post("/api/v2/analysis/run?phase=AUCTION").json()
    assert run["ok"] is True
    assert run["analysis"]["phase"] == "AUCTION"
    state = client.get("/api/v2/analysis").json()
    assert state["latest"]["phase"] == "AUCTION"
    assert state["seq"] >= 1
    assert "AUCTION" in state["profiles"]
    msgs = client.get("/api/v2/messages").json()
    assert any(m["id"].startswith("PA-AUCTION-") for m in msgs["items"])
