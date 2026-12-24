"""成交回单单条增删改的 HTTP 契约测试（/api/v2/fills/one）。

## 为什么必须有这一层

`test_fills_crud.py` 只测 `fills_store`（纯函数 + 文件），没有经过路由 /
Pydantic 请求体 / HTTP 状态码。用户报「个股界面录入买卖未能录入成功」时，
最需要先排掉的是 **接口契约**：前端 POST 的字段能不能被 FastAPI 接住、
重复是否仍返回 200 + duplicate、非法输入是否 400 而不是 500。

这里不调用真实行情 `action`（那会把整张快照拖进来）：只把
`_fills_analysis` 换成只数行数的桩，**其余路由逻辑走真实代码**。
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api_portfolio_input, fills_store
    from kagent.memory.store import InMemoryMemoryStore

    monkeypatch.setattr(fills_store, "PATH", tmp_path / "fills.json")
    monkeypatch.setattr(
        api_portfolio_input,
        "_fills_analysis",
        lambda rows: {"rows": [], "summary": {"n": len(rows)}, "not_executed": []},
    )
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


ROW = {
    "date": "2026-12-23", "code": "300058", "side": "buy",
    "price": 12.71, "shares": 300, "time": "10:40", "name": "蓝色光标",
}


def test_quick_fill_post_persists_and_returns_updated_items(client):
    r = client.post("/api/v2/fills/one", json=ROW)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["duplicate"] is False
    assert body["added"] == 1
    assert body["record"]["key"]
    assert body["record"]["side"] == "buy"
    assert len(body["items"]) == 1

    got = client.get("/api/v2/fills").json()
    assert len(got["items"]) == 1
    assert got["items"][0]["price"] == 12.71
    assert got["items"][0]["shares"] == 300


def test_quick_fill_accepts_chinese_side_and_market_prefix(client):
    row = {**ROW, "side": "卖出", "code": "SZ300058", "price": 12.7, "shares": 100}
    r = client.post("/api/v2/fills/one", json=row)
    assert r.status_code == 200, r.text
    rec = r.json()["record"]
    assert rec["side"] == "sell"
    assert rec["code"] == "300058"


def test_quick_fill_duplicate_is_200_with_duplicate_flag_not_an_error(client):
    first = client.post("/api/v2/fills/one", json=ROW).json()
    second = client.post("/api/v2/fills/one", json=ROW)
    assert second.status_code == 200
    body = second.json()
    assert body["ok"] is True
    assert body["duplicate"] is True
    assert body["added"] == 0
    assert body["record"]["key"] == first["record"]["key"]
    assert len(client.get("/api/v2/fills").json()["items"]) == 1


def test_quick_fill_bad_row_is_400_with_reason(client):
    bad = client.post("/api/v2/fills/one", json={**ROW, "code": "abc"})
    assert bad.status_code == 400
    assert "代码" in bad.json()["detail"]


def test_quick_fill_update_then_delete_round_trip(client):
    key = client.post("/api/v2/fills/one", json=ROW).json()["record"]["key"]
    upd = client.put(f"/api/v2/fills/one/{key}", json={**ROW, "price": 12.70})
    assert upd.status_code == 200, upd.text
    new_key = upd.json()["record"]["key"]
    assert new_key != key  # key = 内容哈希，改价会换 key
    assert upd.json()["items"][0]["price"] == 12.70

    gone = client.delete(f"/api/v2/fills/one/{new_key}")
    assert gone.status_code == 200
    assert gone.json()["items"] == []
    assert client.get("/api/v2/fills").json()["items"] == []
