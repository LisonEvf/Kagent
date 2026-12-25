"""自选持续观察（watchlist）测试。

覆盖：存取幂等与上限、观察判定（涨跌停/破位/资金反转/结构变化）、
复算队列的满队列丢最旧、结论变更告警的三档条件，以及回灌三处不炸。
"""

from __future__ import annotations

import time

import pytest

from kagent.live import watchlist
from kagent.live.watchlist import ObserveHit, WatchRunner, WatchSession, observe


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_WATCHLIST_PATH", str(tmp_path / "watchlist.json"))
    monkeypatch.setenv("KAGENT_STOCK_ANALYSIS_PATH", str(tmp_path / "stock_analysis.jsonl"))
    from kagent.rules.thresholds import reset_threshold_config

    reset_threshold_config()
    yield
    reset_threshold_config()


def _row(code: str, close: float = 10.0, pre: float = 10.0, main_net: float = 0.0,
         limit_up: bool = False, limit_down: bool = False, ma20: float | None = None) -> dict:
    return {"code": code, "name": f"票{code}", "close": close, "pre_close": pre,
            "main_net": main_net, "is_limit_up": limit_up, "is_limit_down": limit_down,
            **({"ma20": ma20} if ma20 is not None else {})}


def _snap(rows: list[dict], structure: str = "抱团") -> dict:
    return {"as_of": "2026-12-07", "_rows": rows,
            "structure": {"type": structure}}


# ---------------------------------------------------------------- 存取


def test_add_is_idempotent_and_persists():
    watchlist.add("300308", name="中际旭创")
    items = watchlist.add("300308", name="中际旭创")
    assert len(items) == 1
    assert watchlist.codes() == ["300308"]
    assert watchlist.get("300308")["name"] == "中际旭创"


def test_add_rejects_bad_code():
    with pytest.raises(ValueError):
        watchlist.add("30030")
    with pytest.raises(ValueError):
        watchlist.add("abcdef")


def test_add_respects_limit(monkeypatch):
    from kagent.rules.thresholds import upsert_threshold_config

    upsert_threshold_config("stock_analysis.watch_max_items", 2)
    watchlist.add("300308")
    watchlist.add("600519")
    with pytest.raises(ValueError, match="上限"):
        watchlist.add("000001")


def test_remove_and_clear():
    watchlist.add("300308")
    watchlist.add("600519")
    assert len(watchlist.remove("300308")) == 1
    watchlist.clear()
    assert watchlist.list_items() == []


def test_corrupt_watchlist_file_is_empty_not_crash(tmp_path, monkeypatch):
    p = tmp_path / "bad.json"
    p.write_text("{不是 JSON", encoding="utf-8")
    monkeypatch.setenv("KAGENT_WATCHLIST_PATH", str(p))
    assert watchlist.list_items() == []


def test_update_after_analysis_sets_next_due():
    watchlist.add("300308")
    watchlist.update_after_analysis("300308", {
        "id": "SA-1", "action": "buy", "confidence": 0.7, "at": "2026-12-07T10:00:00"})

    item = watchlist.get("300308")
    assert item["last_action"] == "buy"
    assert item["last_confidence"] == pytest.approx(0.7)
    assert item["next_due_ms"] > time.time() * 1000       # 未来才到期


# ---------------------------------------------------------------- 观察


def _items(*codes: str) -> list[dict]:
    for c in codes:
        watchlist.add(c)
    return watchlist.list_items()


def test_observe_detects_limit_up_and_down():
    items = _items("300308", "600519")
    hits = observe(_snap([_row("300308", limit_up=True), _row("600519", limit_down=True)]), items)
    kinds = {h.code: h.kind for h in hits}
    assert kinds["300308"] == "limit_up"
    assert kinds["600519"] == "limit_down"


def test_observe_detects_flow_flip_between_pulses():
    """主力净额由正转负必须有"上一次"才能判定——这正是 WatchSession 的作用。"""
    items = _items("300308")
    session = WatchSession()
    snap1 = _snap([_row("300308", main_net=5e8)])

    assert observe(snap1, items, session) == []      # 首次只建基线
    hits = observe(_snap([_row("300308", main_net=-1e8)]), items, session)
    assert [h.kind for h in hits] == ["flow_flip"]


def test_observe_ignores_flow_flip_below_floor(monkeypatch):
    from kagent.rules.thresholds import upsert_threshold_config

    upsert_threshold_config("stock_analysis.flow_flip_yi", 10.0)   # 门槛抬到 10 亿
    items = _items("300308")
    session = WatchSession()
    observe(_snap([_row("300308", main_net=1e8)]), items, session)
    hits = observe(_snap([_row("300308", main_net=-1e8)]), items, session)
    assert hits == []       # 金额太小，不算有意义的反转


def test_observe_detects_ma20_break():
    items = _items("300308")
    session = WatchSession()
    observe(_snap([_row("300308", close=11.0, ma20=10.0)]), items, session)
    hits = observe(_snap([_row("300308", close=9.5, ma20=10.0)]), items, session)
    kinds = [h.kind for h in hits]
    assert "ma20_break" in kinds


def test_observe_detects_structure_change():
    items = _items("300308")
    session = WatchSession()
    observe(_snap([_row("300308")], structure="抱团"), items, session)
    hits = observe(_snap([_row("300308")], structure="撤退"), items, session)
    assert [h.kind for h in hits] == ["structure_change"]
    assert "撤退" in hits[0].reason


def test_observe_skips_codes_absent_from_snapshot():
    items = _items("300308", "999999")
    hits = observe(_snap([_row("300308")]), items)
    assert all(h.code == "300308" for h in hits)


def test_observe_empty_inputs_are_safe():
    assert observe({}, []) == []
    assert observe(_snap([]), []) == []


def test_session_roll_clears_baseline():
    session = WatchSession()
    session.prev["300308"] = {"main_net": 1.0}
    session.last_structure = "抱团"
    session.roll()
    assert session.prev == {} and session.last_structure == ""


def test_due_returns_expired_items():
    watchlist.add("300308")
    watchlist.add("600519")
    items = watchlist.list_items()
    # 一个已到期、一个未到期
    for it in items:
        it["next_due_ms"] = 0 if it["code"] == "300308" else int(time.time() * 1000) + 10**7
    assert watchlist.due(items) == ["300308"]


# ---------------------------------------------------------------- 队列


def test_runner_drops_oldest_when_full(monkeypatch):
    from kagent.rules.thresholds import upsert_threshold_config

    upsert_threshold_config("stock_analysis.watch_queue_size", 1)
    runner = WatchRunner(analyze_fn=lambda c, t: None)
    assert runner.submit(ObserveHit("300308", "A", "limit_up", "x")) is True
    # 队列已满 → 丢最旧，新的一条进队
    runner.submit(ObserveHit("600519", "B", "limit_up", "y"))
    assert runner.dropped >= 1
    assert runner._q.qsize() == 1


def test_runner_handles_task_and_swallows_errors():
    """复算异常绝不能打死后台线程。"""
    results: list = []

    def boom(code, trigger):
        raise RuntimeError("LLM 挂了")

    runner = WatchRunner(analyze_fn=boom, on_result=lambda c, a: results.append(c))
    runner._handle(ObserveHit("300308", "A", "limit_up", "x"))
    assert results == []          # 没结果，但也没有把异常抛出去


# ---------------------------------------------------------------- 变更告警


def _analysis(**over) -> dict:
    base = {"id": "SA-2", "code": "300308", "name": "中际旭创", "action": "buy",
            "confidence": 0.75, "source": "llm", "reason": "结构资金共振",
            "falsify": ["跌破 MA20"], "at": "2026-12-07T10:00:00"}
    return {**base, **over}


def _seed_prev(**over) -> None:
    from kagent.live import stock_memory

    stock_memory.append({"id": "SA-1", "code": "300308", "action": "watch",
                         "confidence": 0.6, "source": "llm",
                         "falsify": ["跌破 MA20"], "at": "2026-12-07T09:00:00", **over})


def test_alert_on_action_change():
    _seed_prev()
    alert = watchlist.build_change_alert(
        ObserveHit("300308", "中际旭创", "limit_up", "封板"), _analysis())
    assert alert is not None
    assert alert["kind"] == "STOCK_ANALYSIS"
    # LLM 单票观点是研究信息，不是可执行 buy/sell 告警：强制降为 info，
    # 也不允许把 need_confirm 设为 True（规则 playbook 才能产生可执行意图）。
    assert alert["level"] == "info"
    assert alert["need_confirm"] is False
    assert alert["advisory_only"] is True
    assert "变为" in alert["why"][0]


def test_no_alert_when_action_unchanged_and_delta_small():
    _seed_prev(action="buy", confidence=0.72)
    alert = watchlist.build_change_alert(
        ObserveHit("300308", "X", "limit_up", "封板"), _analysis(confidence=0.75))
    assert alert is None        # 动作没变、置信度只差 0.03


def test_alert_on_large_confidence_shift():
    _seed_prev(action="buy", confidence=0.4)
    alert = watchlist.build_change_alert(
        ObserveHit("300308", "X", "limit_up", "封板"), _analysis(confidence=0.75))
    assert alert is not None
    assert "置信度" in alert["why"][0]


def test_no_alert_below_min_confidence(monkeypatch):
    from kagent.rules.thresholds import upsert_threshold_config

    upsert_threshold_config("stock_analysis.min_confidence_alert", 0.9)
    alert = watchlist.build_change_alert(
        ObserveHit("300308", "X", "limit_up", "封板"), _analysis(confidence=0.75))
    assert alert is None


def test_llm_sell_stays_advisory_not_danger():
    alert = watchlist.build_change_alert(
        ObserveHit("300308", "X", "limit_down", "跌停"), _analysis(action="sell"))
    assert alert["level"] == "info"
    assert alert["need_confirm"] is False
    assert alert["actions"] == ["open_chart", "ignore"]
