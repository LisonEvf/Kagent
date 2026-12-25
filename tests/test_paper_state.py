"""纸面账户持久化：完整状态恢复、重置落盘、损坏隔离、保存失败可见。"""

from __future__ import annotations

import json

from kagent.strategy import paper_engine, paper_store


def _with_position() -> paper_engine.Engine:
    eng = paper_engine.get_engine()
    assert eng.account.buy(
        code="300001", name="测试股", price=10.0, shares=1000, date="2026-12-01",
        reason="单测建仓", signal_kind="manual",
    )
    eng.account.mark({"300001": 10.5})
    eng.last_run = "2026-12-02"
    eng.last_action = "OPEN"
    eng.runs = 3
    eng.last_why = {"code": "OK", "text": "测试"}
    eng.memory["300001"] = {"stop": 9.0}
    eng._day = {"as_of": "2026-12-02", "buys": 1, "sold_codes": []}
    return eng


def test_restart_restores_complete_account_and_engine_state(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(tmp_path / "paper.json"))
    eng = _with_position()
    assert paper_engine.persist_engine(eng) is True

    paper_engine._engine = None  # 模拟进程重启，不删状态文件
    loaded = paper_engine.get_engine()
    assert loaded is not eng
    before = paper_engine.engine_to_state(eng)
    after = paper_engine.engine_to_state(loaded)
    assert after["account"] == before["account"]
    assert after["engine"] == before["engine"]

    # 序号不重置：重启后的新成交不能复用旧成交 ID
    assert loaded.account.fills[0].id == eng.account.fills[0].id
    assert loaded.account.fills[0].id.endswith("-0001")
    assert loaded.account._seq == 1
    assert loaded.account.positions["300001"].shares == 1000
    assert loaded.account.positions["300001"].last_price == 10.5
    assert loaded.account.last_marks["300001"] == 10.5
    assert loaded.account.cash == eng.account.cash


def test_reset_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(tmp_path / "paper.json"))
    paper_engine.reset_engine(500_000)
    paper_engine._engine = None
    loaded = paper_engine.get_engine()
    assert loaded.account.initial_cash == 500_000
    assert loaded.account.cash == 500_000
    assert loaded.account.positions == {}
    assert loaded.runs == 0


def test_restart_restores_closed_trades_and_fill_sequence(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(tmp_path / "paper.json"))
    eng = paper_engine.get_engine()
    assert eng.account.buy(code="300001", name="A", price=10.0, shares=1000,
                           date="2026-12-01")
    assert eng.account.sell(code="300001", price=11.0, date="2026-12-03")
    assert paper_engine.persist_engine(eng)

    paper_engine._engine = None
    loaded = paper_engine.get_engine()
    assert loaded.account.positions == {}
    assert len(loaded.account.closed) == 1
    assert loaded.account.closed[0].code == "300001"
    assert loaded.account.closed[0].pnl > 0
    assert loaded.account._seq == 2
    nxt = loaded.account.buy(code="300002", name="B", price=5.0, shares=100,
                             date="2026-12-04")
    assert nxt is not None and nxt.id.endswith("-0003")


def test_corrupt_file_is_quarantined_and_visible(tmp_path, monkeypatch):
    path = tmp_path / "paper.json"
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(path))
    path.write_text("{not-json", encoding="utf-8")
    paper_engine._engine = None

    eng = paper_engine.get_engine()
    assert eng.account.cash > 0
    assert eng.account.fills == []
    assert paper_engine.state_warning()
    assert "不可读" in paper_engine.state_warning()
    assert not path.exists()
    quarantined = list(tmp_path.glob("paper.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{not-json"


def test_unknown_schema_is_quarantined(tmp_path, monkeypatch):
    path = tmp_path / "paper.json"
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(path))
    path.write_text(json.dumps({"schema": 999, "account": {}}), encoding="utf-8")
    paper_engine._engine = None

    paper_engine.get_engine()
    assert "不支持的纸面状态版本" in (paper_engine.state_warning() or "")
    assert list(tmp_path.glob("paper.json.corrupt-*"))


def test_save_failure_is_reported_without_raising(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PAPER_STATE", str(tmp_path / "paper.json"))

    def _boom(_state):
        raise OSError("disk full")

    monkeypatch.setattr(paper_store, "save_state", _boom)
    eng = paper_engine.get_engine()
    assert paper_engine.persist_engine(eng) is False
    assert "保存失败" in (paper_engine.state_warning() or "")
    assert "disk full" in (paper_engine.state_warning() or "")
