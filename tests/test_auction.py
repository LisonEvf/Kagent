"""竞价面板测试：竞价快照 / 板块高开 / 做 T 偏离 / 竞价结论 / API。

模块 ``kagent/live/auction.py`` 由本地模型 ornith 生成（llama.cpp, Q4_K_M），
这里用「正常 / 空 / 脏数据」三类输入校验它确实可用。
"""

from __future__ import annotations

import pytest

from kagent.live.auction import (
    auction_verdict,
    intraday_t,
    summarize_auction,
    summarize_board_open,
)
from tests.test_live_v2 import make_snapshot


# --------------------------------------------------------------- 竞价快照

def items(*pairs):
    return [{"time": t, "price": p, "matched": m, "unmatched": -m // 2} for t, p, m in pairs]


def test_auction_normal_series_and_trend():
    raw = items(("09:15:00", 100.0, 100), ("09:20:00", 101.0, 500), ("09:25:00", 102.5, 2000))
    out = summarize_auction(raw, 100.0)
    assert out["ok"] is True
    assert out["last_price"] == 102.5
    assert out["open_pct"] == 2.5
    assert out["trend"] == "抬价"          # 末价 +2.5% > +0.5%
    assert out["matched_last"] == 2000
    assert out["n"] == 3
    assert [s["t"] for s in out["series"]] == ["09:15", "09:20", "09:25"]


def test_auction_press_and_flat():
    assert summarize_auction(items(("09:15:00", 100, 1), ("09:25:00", 99, 2)), 100)["trend"] == "压价"
    assert summarize_auction(items(("09:15:00", 100, 1), ("09:25:00", 100.3, 2)), 100)["trend"] == "平"


def test_auction_handles_empty_and_dirty():
    assert summarize_auction([], 100)["ok"] is False
    assert summarize_auction([{"time": "09:15", "price": 0}], 100)["ok"] is False
    dirty = [{"time": "09:15:00", "price": None}, {"time": None, "price": 101},
             {"price": 102}, "garbage", {"time": "09:16:00", "price": 103, "matched": "x"}]
    out = summarize_auction(dirty, 100)
    assert out["ok"] is True and out["last_price"] == 103
    assert out["matched_last"] == 0      # 非法 matched 归零
    # pre_close 缺失/非法 → open_pct 0，不抛异常
    assert summarize_auction(items(("09:15", 10, 1), ("09:25", 11, 2)), 0)["open_pct"] == 0.0


def test_auction_series_is_capped_at_40():
    raw = items(*[(f"{9 + i // 60:02d}:{i % 60:02d}:00", 100 + i * 0.01, i) for i in range(120)])
    out = summarize_auction(raw, 100)
    assert out["n"] == 120
    assert len(out["series"]) <= 40
    assert out["series"][0]["t"] == "09:00"
    assert out["series"][-1]["t"] == "10:59"


# --------------------------------------------------------------- 板块高开

def test_board_open_counts_and_label():
    members = [
        {"name": "A", "open": 11, "pre_close": 10},
        {"name": "B", "open": 12, "pre_close": 10},
        {"name": "C", "open": 13, "pre_close": 10},
        {"name": "D", "open": 9, "pre_close": 10},
        {"name": "E", "open": 10, "pre_close": 10},
    ]
    out = summarize_board_open(members)
    assert (out["n"], out["up_open"], out["flat_open"], out["down_open"]) == (5, 3, 1, 1)
    assert out["ratio"] == 0.6 and out["label"] == "高开过半"
    assert [s["name"] for s in out["strong"]] == ["C", "B", "A"]
    assert out["strong"][0]["open_pct"] == 30.0


def test_board_open_labels_and_empty():
    assert summarize_board_open([])["label"] == "无数据"
    assert summarize_board_open([{"open": None, "pre_close": 10}])["n"] == 0
    weak = [{"name": "x", "open": 9.9, "pre_close": 10}] * 5 + [{"name": "y", "open": 10.5, "pre_close": 10}] * 1
    assert summarize_board_open(weak)["label"] == "低开为主"
    mid = [{"name": "a", "open": 10.1, "pre_close": 10}] * 2 + [{"name": "b", "open": 9.9, "pre_close": 10}] * 3
    assert summarize_board_open(mid)["label"] == "高开不足"


# --------------------------------------------------------------- 做 T

def pts(prices, vols=None, avg=None):
    vols = vols or [100] * len(prices)
    out = []
    for i, p in enumerate(prices):
        out.append({"t": f"09:{i:02d}", "p": p, "avg": avg or 10.0, "v": vols[i]})
    return out


def test_intraday_t_side_logic():
    # 价格高于均价 4%，量能衰减 → 反 T
    prices = [10.0] * 5 + [10.4] * 5
    vols = [200] * 5 + [80] * 5
    out = intraday_t(pts(prices, vols, avg=10.0), 10.0)
    assert out["ok"] is True
    assert out["deviation_pct"] == pytest.approx(4.0, abs=0.01)
    assert out["vol_ratio"] == 0.4
    assert out["side"].startswith("反T")

    # 低于均价 4%，量能衰减 → 正 T
    prices = [10.0] * 5 + [9.6] * 5
    out = intraday_t(pts(prices, vols, avg=10.0), 10.0)
    assert out["side"].startswith("正T")

    # 偏离够但量能未衰减 → 观察
    vols2 = [100] * 10
    out = intraday_t(pts([10.0] * 5 + [10.4] * 5, vols2, avg=10.0), 10.0)
    assert out["side"].startswith("观察")


def test_intraday_t_handles_short_and_dirty():
    out = intraday_t([], 10)
    assert out["ok"] is False and out["side"].startswith("观察")
    out = intraday_t(pts([10.1] * 3), 10)          # 少于 10 点
    assert out["ok"] is False
    dirty = [{"p": None, "avg": 10}, {"p": 10.2, "avg": 0}, {"p": 10.3, "avg": 10.1, "v": "x"}]
    assert intraday_t(dirty, 10)["ok"] is False   # 不抛异常


# --------------------------------------------------------------- 竞价结论

def test_verdict_levels():
    ok = auction_verdict(0.8, 2.5, "中际旭创")
    assert ok["level"] == "ok" and ok["checks"][0]["ok"] is True

    half = auction_verdict(0.812, 1.11, "中际旭创")   # 真实数据：板块达标、龙头溢价不足
    assert half["level"] == "half"
    assert half["checks"][1]["ok"] is False
    assert "半仓" in half["text"]

    wait = auction_verdict(0.45, 1.0)
    assert wait["level"] == "wait"
    no = auction_verdict(0.2, -1.0)
    assert no["level"] == "no"


# --------------------------------------------------------------- API

def test_api_auction_panel(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.live import fills_store, holdings_store
    from kagent.memory.store import InMemoryMemoryStore

    # 隔离本地存储：不读写真实 data/settings（holdings/fills）
    monkeypatch.setattr(holdings_store, "PATH", tmp_path / "holdings.json")
    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            snap = make_snapshot()
            snap["breadth"].update({"open_n": 5576, "open_up": 3429, "open_ratio": 0.615})
            snap["hot_concepts"] = [
                {"name": "芯片", "code": "880952", "count": 20, "codes": [], "limit_ups": 207,
                 "amount_yi": 900.0},
                {"name": "数据中心", "code": "880951", "count": 12, "codes": [], "limit_ups": 116,
                 "amount_yi": 500.0},
            ]
            return snap

        def board_members(self, code: str, count: int = 500) -> list[dict]:
            return [{"name": "甲", "open": 11, "pre_close": 10},
                    {"name": "乙", "open": 12, "pre_close": 10},
                    {"name": "丙", "open": 9.5, "pre_close": 10}]

        def auction(self, code: str) -> dict:
            if code == "300502":
                return {"code": code, "name": "新易盛", "pre_close": 100.0, "items": []}
            return {"code": code, "name": "中际旭创", "pre_close": 430.18,
                    "items": [{"time": "09:15:00", "price": 432.0, "matched": 100, "unmatched": -50},
                              {"time": "09:25:00", "price": 434.95, "matched": 4047, "unmatched": -20}]}

        def stock(self, code: str) -> dict:
            # 分时偏离 +5%：超过创业板做 T 提示阈值 4.2%（=7%×0.6，D7-16）
            return {"code": code, "name": "中际旭创",
                    "quote": {"pre_close": 430.18, "close": 516.15},
                    "intraday": [{"t": f"09:{i:02d}", "p": 10.0 if i < 5 else 10.5,
                                  "avg": 10.0, "v": 200 if i < 5 else 80} for i in range(10)]}

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))

    client.post("/api/v2/holdings", json={"code": "300308", "name": "中际旭创",
                                          "cost": 480, "shares": 100})
    body = client.get("/api/v2/auction").json()
    assert body["market"]["open_up"] == 3429
    assert len(body["boards"]) == 2 and body["boards"][0]["stats"]["ratio"] == 0.6667
    assert len(body["leaders"]) >= 2
    assert body["leaders"][0]["auction"]["open_pct"] == 1.11
    assert body["leaders"][1]["auction"]["ok"] is False
    # D7-16：龙头带分板溢价被吃线（300308 创业板 → 8%），高开 1.11% 未超限
    assert body["leaders"][0]["chase_max"] == 8.0
    assert body["leaders"][0]["over_ceil"] is False
    assert body["verdict"]["level"] in ("ok", "half", "wait", "no")
    assert body["holdings_t"][0]["t"]["side"].startswith("反T")
    assert body["holdings_t"][0]["dev_th"] == 4.2
    assert body["gaps"]


def test_verdict_over_chase_ceiling_is_no():
    """D7-16：龙头高开超过分板溢价被吃线 → 直接 no（停止追高/停止建仓）。"""
    # 主板默认线 5%：高开 6% 超限
    v = auction_verdict(0.8, 6.0, "浪潮信息")
    assert v["level"] == "no" and "溢价被吃" in v["text"]
    assert v["checks"][2]["ok"] is False
    # 创业板线 8%：同样高开 6% 不超限（旧逻辑会用 5% 一刀切）
    v8 = auction_verdict(0.8, 6.0, "中际旭创", chase_max=8.0)
    assert v8["level"] == "ok" and v8["checks"][2]["ok"] is True
    v8over = auction_verdict(0.8, 9.5, "中际旭创", chase_max=8.0)
    assert v8over["level"] == "no"
