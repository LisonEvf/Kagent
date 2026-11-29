"""成交回单：CSV 解析（本地模型 ornith 生成）/ 执行偏差 / 存储 / API。

解析器对中英文表头、无表头、BOM、全角、千分位、脏行都要容错；
偏差只引用计划里公示过的价位（买点区间、止损位）。
"""

from __future__ import annotations

import pytest

from kagent.live import fills_store, holdings_store
from kagent.live.deviation import analyze
from kagent.live.fills import parse_fills


# --------------------------------------------------------------- 解析

CN = """日期,代码,方向,价格,数量,名称
2026-11-27,300308,买入,513.50,100,中际旭创
2026-11-27,300502,卖出,226.84,200,新易盛
2026/11/27,600519,买,1800.00,10,贵州茅台
20261127,000001,证券卖出,11.50,1000,平安银行
"""


def test_parse_chinese_header():
    out = parse_fills(CN)
    assert out["ok"] is True
    assert len(out["rows"]) == 4
    assert out["errors"] == []
    r = out["rows"][0]
    assert r["date"] == "2026-11-27" and r["code"] == "300308"
    assert r["side"] == "buy" and r["price"] == 513.5 and r["shares"] == 100
    assert r["amount"] == 51350.0 and r["name"] == "中际旭创"
    assert out["rows"][1]["side"] == "sell"
    assert out["rows"][2]["date"] == "2026-11-27"      # 2026/11/27 归一
    assert out["rows"][3]["date"] == "2026-11-27"      # 20261127 归一
    assert out["rows"][3]["code"] == "000001"          # 前导 0 保留


def test_parse_english_header_and_bom():
    text = "\ufeffdate,code,side,price,shares,time\n2026-11-27,300308,B,513.5,100,09:31:02\n"
    out = parse_fills(text)
    assert out["ok"] is True
    assert out["rows"][0]["side"] == "buy"
    assert out["rows"][0]["time"] == "09:31:02"


def test_parse_no_header():
    out = parse_fills("2026-11-27,300308,buy,513.5,100\n2026-11-27,300502,sell,226.84,200\n")
    assert out["ok"] is True and len(out["rows"]) == 2


def test_parse_dirty_rows_go_to_errors():
    text = (
        "日期,代码,方向,价格,数量\n"
        "2026-11-27,300308,持有,513.5,100\n"      # 方向非法
        "2026/13/45,300308,买入,513.5,100\n"       # 日期非法
        "2026-11-27,300308,买入,-1,100\n"          # 价格非法
        "2026-11-27,300308,买入,513.5,0\n"         # 数量非法
        "2026-11-27,300308,买入,513.5,100\n"       # 唯一有效
    )
    out = parse_fills(text)
    assert out["ok"] is True and len(out["rows"]) == 1
    assert len(out["errors"]) == 4
    assert [e["line"] for e in out["errors"]] == [2, 3, 4, 5]


def test_parse_bom_fullwidth_and_thousands():
    text = "\ufeff日期，代码，方向，价格，数量\n2026-11-27，300308，买入，\"1,800.50\"，100\n"
    out = parse_fills(text)
    assert out["ok"] is True
    assert out["rows"][0]["price"] == 1800.5


def test_parse_empty_and_none():
    assert parse_fills("")["ok"] is False
    assert parse_fills(None)["ok"] is False
    assert parse_fills("garbage")["ok"] is False


# --------------------------------------------------------------- 偏差

PLANS = [{
    "code": "300308", "name": "中际旭创",
    "entry": {"zone": [513.57, 531.63]},
    "stop": {"price": 480.79},
}]
HOLDINGS = [{"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}]


def fill(code="300308", side="buy", price=520.0, shares=100, name=""):
    return {"date": "2026-11-27", "code": code, "side": side, "price": price,
            "shares": shares, "amount": price * shares, "time": "09:31", "name": name}


def test_deviation_clean_fill():
    out = analyze([fill()], PLANS, HOLDINGS)
    assert out["rows"][0]["issues"] == []
    assert out["summary"]["buy_amount"] == 52000.0
    assert out["summary"]["not_executed"] == 0
    assert out["summary"]["clean"] is True


def test_deviation_chase_off_plan_and_not_executed():
    fills = [
        fill(price=545.0),                                   # 高于 531.63*1.02 → 追高
        fill(code="600000", name="浦发银行", price=10.0, shares=1000),  # 预案外
    ]
    out = analyze(fills, PLANS, HOLDINGS)
    kinds = [i["code"] for r in out["rows"] for i in r["issues"]]
    assert "CHASE" in kinds and "OFF_PLAN" in kinds
    assert out["summary"]["chase"] == 1 and out["summary"]["off_plan"] == 1
    assert out["summary"]["not_executed"] == 0     # 300308 已买


def test_deviation_below_stop_and_sell_without_position():
    out = analyze([fill(price=470.0), fill(side="sell", price=520.0, shares=100)],
                  PLANS, [])
    kinds = [i["code"] for r in out["rows"] for i in r["issues"]]
    assert "BELOW_STOP" in kinds
    assert "SELL_NO_POSITION" in kinds


def test_deviation_not_executed_when_no_buy():
    out = analyze([], PLANS, HOLDINGS)
    assert out["summary"]["not_executed"] == 1
    assert out["not_executed"][0]["code"] == "300308"


# --------------------------------------------------------------- 存储

@pytest.fixture(autouse=True)
def tmp_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")
    monkeypatch.setattr(holdings_store, "PATH", tmp_path / "holdings.json")
    yield


def test_fills_store_dedup():
    rows = parse_fills(CN)["rows"]
    items, added = fills_store.add_fills(rows)
    assert added == 4 and len(items) == 4
    items, added = fills_store.add_fills(rows)     # 重复导入
    assert added == 0 and len(items) == 4
    assert len(fills_store.list_fills("2026-11-27")) == 4
    fills_store.clear()
    assert fills_store.list_fills() == []


# --------------------------------------------------------------- API

@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore
    from tests.test_action import make_stock
    from tests.test_live_v2 import make_snapshot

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
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_fills_preview_save_list_clear(client):
    client.post("/api/v2/holdings", json={"code": "300308", "name": "中际旭创",
                                          "cost": 480, "shares": 100})
    preview = client.post("/api/v2/fills/preview", json={"csv": CN}).json()
    assert preview["ok"] is True
    assert len(preview["parsed"]["rows"]) == 4
    assert preview["analysis"]["summary"]["n"] == 4
    # 预览不落库
    assert client.get("/api/v2/fills").json()["items"] == []

    saved = client.post("/api/v2/fills", json={"csv": CN}).json()
    assert saved["ok"] is True and saved["added"] == 4 and saved["total"] == 4
    listed = client.get("/api/v2/fills").json()
    assert len(listed["items"]) == 4
    assert listed["analysis"]["summary"]["n"] == 4

    again = client.post("/api/v2/fills", json={"csv": CN}).json()
    assert again["added"] == 0

    assert client.delete("/api/v2/fills").json()["ok"] is True
    assert client.get("/api/v2/fills").json()["items"] == []


def test_api_fills_invalid_csv(client):
    body = client.post("/api/v2/fills", json={"csv": "not,a,csv\n1,2\n"}).json()
    assert body["ok"] is False
    assert body["added"] == 0
