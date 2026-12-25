"""盘中实时验证（问题1）+ 历史记忆（问题3）测试。

覆盖：
- 算子树求值（各算子 / 代码定位 / 下标定位 / 数据缺失不误判）
- 徽章判定（半数以上证伪才算、确认需全中）
- 「原 → 因 → 新」三段对比结构
- 历史记忆：只追加、幂等、准确率统计、样本不足不编造
"""

from __future__ import annotations

import importlib

import pytest

from kagent.live import memory_mirror
from kagent.live.verify import (
    CONFIRMED,
    FALSIFIED,
    SUSPENDED,
    VerificationEngine,
    build_correction,
    evaluate_check,
    get_path,
    verdict_of,
)

SNAP = {
    "as_of": "2026-12-02",
    "breadth": {"limit_up": 55, "limit_down": 5, "up_ratio": 0.53, "median": 0.18},
    "liquidity": {"ratio": 0.49, "amount_yi": 3820.0},
    "indexes": [
        {"code": "000001", "chg": 0.2},
        {"code": "000688", "chg": 0.51},
        {"code": "000852", "chg": 1.80},
        {"code": "000016", "chg": 0.40},
    ],
    "size_bias": {"spread": 1.40},
    "structure": {"type": "混沌"},
    "rotation": {
        "available": True,
        "strong": [{"name": "数据中心", "limit_up": 20, "limit_down": 0,
                    "net_limit": 20, "main_net_yi": -12.45}],
        "weak": [{"name": "被动元件", "limit_up": 0, "limit_down": 0,
                  "net_limit": 0, "main_net_yi": -3.1}],
        "spread": 9.0, "net_spread": 20, "switching": True,
    },
}


# --------------------------------------------------------------- 路径求值

def test_get_path_array_index_and_code_lookup():
    # 下标
    assert get_path(SNAP, "indexes[0].code") == "000001"
    # 代码定位（A 股代码以 0 开头，绝不能被当成下标）
    assert get_path(SNAP, "indexes[000688].chg") == 0.51
    # 嵌套
    assert get_path(SNAP, "rotation.strong[0].main_net_yi") == -12.45
    # 缺失
    assert get_path(SNAP, "indexes[999999].chg") is None
    assert get_path(SNAP, "nope.deep.path") is None


def test_zero_index_is_index_not_code():
    """回归：``[0]`` 必须当下标，否则 rotation.strong[0] 永远取不到值。"""
    assert get_path(SNAP, "rotation.weak[0].name") == "被动元件"


# --------------------------------------------------------------- 算子

@pytest.mark.parametrize("expr,expect", [
    ({"op": "lt", "path": "breadth.limit_down", "value": 2}, "miss"),
    ({"op": "lte", "path": "breadth.limit_down", "value": 5}, "hit"),
    ({"op": "gte", "path": "liquidity.ratio", "value": 1.0}, "miss"),
    ({"op": "gt", "path": "breadth.limit_up", "value": 50}, "hit"),
    ({"op": "abs_gte", "path": "size_bias.spread", "value": 1.0}, "hit"),
    ({"op": "range", "path": "liquidity.ratio", "min": 0.3, "max": 0.6}, "hit"),
    ({"op": "diff_gte", "a": "indexes[000852].chg", "b": "indexes[000016].chg",
      "value": 1.0}, "hit"),
    # 价差收敛：|1.80-0.40|=1.40 不小于 0.5 → 未收敛
    ({"op": "abs_diff_lt", "a": "indexes[000852].chg", "b": "indexes[000016].chg",
      "value": 0.5}, "miss"),
    ({"op": "all", "items": [
        {"op": "gt", "path": "breadth.limit_up", "value": 10},
        {"op": "lt", "path": "breadth.limit_down", "value": 10}]}, "hit"),
    ({"op": "any", "items": [
        {"op": "gt", "path": "breadth.limit_up", "value": 100},
        {"op": "lt", "path": "breadth.limit_down", "value": 10}]}, "hit"),
])
def test_operators(expr, expect):
    assert evaluate_check(expr, SNAP)["result"] == expect


def test_missing_data_is_unknown_not_miss():
    """数据缺失必须是 unknown（不误判），否则会凭空证伪。"""
    res = evaluate_check({"op": "gt", "path": "indexes[999999].chg", "value": 0}, SNAP)
    assert res["result"] == "unknown"
    assert "无数据" in res["detail"]


def test_operator_actual_value_is_visible():
    """每条判定都要给出实际值，供「证伪依据」展示。"""
    res = evaluate_check({"op": "gte", "path": "liquidity.ratio", "value": 1.0}, SNAP)
    assert res["actual"] == 0.49


# --------------------------------------------------------------- 徽章判定

def _pt(kind, result):
    return {"kind": kind, "result": result, "text": "t", "detail": "d"}


def test_verdict_requires_majority_falsify():
    """1/2 证伪点命中不算证伪（必须过半），避免单点噪声翻案。"""
    assert verdict_of([_pt("falsify", "hit"), _pt("falsify", "miss")]) == SUSPENDED
    assert verdict_of([_pt("falsify", "hit"), _pt("falsify", "hit")]) == FALSIFIED


def test_verdict_single_falsify_point_can_flip():
    assert verdict_of([_pt("falsify", "hit")]) == FALSIFIED


def test_verdict_confirmed_needs_all_confirm_points():
    assert verdict_of([_pt("confirm", "hit"), _pt("confirm", "hit")]) == CONFIRMED
    assert verdict_of([_pt("confirm", "hit"), _pt("confirm", "miss")]) == SUSPENDED


def test_verdict_falsify_wins_over_confirm():
    pts = [_pt("falsify", "hit"), _pt("falsify", "hit"),
           _pt("confirm", "hit"), _pt("confirm", "hit")]
    assert verdict_of(pts) == FALSIFIED


# --------------------------------------------------------------- 引擎

def test_engine_runs_and_reports_changes():
    card = {
        "id": "J-TEST-01", "seq": 3,
        "checks": [
            {"kind": "falsify", "key": "f1", "text": "放量",
             "expr": {"op": "gte", "path": "liquidity.ratio", "value": 1.15}},
            {"kind": "confirm", "key": "c1", "text": "收缩",
             "expr": {"op": "lte", "path": "liquidity.ratio", "value": 0.85}},
        ],
    }
    eng = VerificationEngine()
    # 第一次求值只建立基线：不判定（卡片可能是几天前提出的，不能当场判死）
    assert eng.run(SNAP, [card]) == {}
    assert eng.state_of("J-TEST-01")["status"] == SUSPENDED

    # 第二次起才给结论
    changed = eng.run(SNAP, [card])
    assert "J-TEST-01" in changed
    assert changed["J-TEST-01"]["to"] == CONFIRMED

    # 幂等：同一份快照再跑，不再产生变更
    assert eng.run(SNAP, [card]) == {}

    out = eng.apply([card])[0]
    assert out["status"] == CONFIRMED
    assert out["status_label"].startswith("✅")
    assert len(out["verify_points"]) == 2
    assert out["verify_timeline"]


def test_baseline_does_not_flip_immediately():
    """回归：首次求值即使条件全部命中，也必须保持 SUSPENDED（只建基线）。"""
    card = {"id": "J-BASE", "seq": 3, "checks": [
        {"kind": "falsify", "key": "f1", "text": "t",
         "expr": {"op": "gt", "path": "breadth.limit_up", "value": 1}},
        {"kind": "falsify", "key": "f2", "text": "t2",
         "expr": {"op": "gt", "path": "breadth.limit_down", "value": 1}}]}
    eng = VerificationEngine()
    assert eng.run(SNAP, [card]) == {}
    assert eng.apply([card])[0]["status"] == SUSPENDED
    # 第二次才翻
    assert eng.run(SNAP, [card])["J-BASE"]["to"] == FALSIFIED


def test_engine_handles_cards_without_checks():
    eng = VerificationEngine()
    assert eng.run(SNAP, [{"id": "J-X", "seq": 9}]) == {}


# --------------------------------------------------------------- 原→因→新

def test_build_correction_structure():
    original = {"id": "J-1", "title": "板块轮动", "claim": "c",
                "stance": "ATTACK", "confidence": 0.70}
    points = [{"kind": "falsify", "result": "hit", "text": "主力转为净流出",
               "actual": -12.45, "detail": "main_net_yi = -12.45"}]
    revised = {"title": "轮动证伪", "claim": "c2", "stance": "OBSERVE",
               "confidence": 0.30}
    corr = build_correction(original, points, revised, "2026-12-02T10:43:00")
    assert corr["before"]["title"] == "板块轮动"
    assert corr["why_falsified"][0]["actual"] == -12.45
    assert corr["after"]["title"] == "轮动证伪"
    assert corr["after"]["delta"] == pytest.approx(-0.40)
    assert "盘中证伪" in corr["summary"]


def test_build_correction_without_revised():
    corr = build_correction({"id": "J-1", "title": "t", "confidence": 0.5},
                            [{"kind": "falsify", "result": "hit",
                              "text": "x", "detail": "y", "actual": 1}],
                            None, "now")
    assert corr["after"] is None
    assert "等待下一次重算" in corr["summary"]


# --------------------------------------------------------------- 历史记忆

@pytest.fixture()
def temp_history(tmp_path, monkeypatch):
    path = tmp_path / "judgement_history.jsonl"
    monkeypatch.setattr(memory_mirror, "HISTORY_PATH", path)
    # 旧 verdict_log 自动结案用例：隔离 session 共享的预测账本路径。
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "predictions.jsonl"))
    memory_mirror.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_record_is_append_only_and_idempotent(temp_history):
    cards = [{"id": "J-A", "seq": 1, "title": "t1", "stance": "ATTACK",
              "confidence": 0.6, "status": "SUSPENDED", "concepts": ["芯片"]}]
    assert memory_mirror.record(cards, "2026-12-02") == 1
    # 同日同卡不重复记
    assert memory_mirror.record(cards, "2026-12-02") == 0
    lines = temp_history.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 1


def test_accuracy_computes_from_history(temp_history):
    rows = []
    for i in range(6):
        rows.append({"id": f"J-{i}", "seq": 3, "title": f"t{i}",
                     "confidence": 0.6,
                     "status": "CONFIRMED" if i < 4 else "FALSIFIED"})
    for r in rows:
        memory_mirror.record([r], f"2026-11-2{i}")
    acc = memory_mirror.accuracy()
    s = acc[3]
    assert s["decided"] == 6
    assert s["confirmed"] == 4
    assert s["confirmed_rate"] == pytest.approx(0.667, abs=0.01)
    assert s["avg_confidence"] == 0.6
    assert s["sufficient"] is True


def test_accuracy_marks_insufficient_samples(temp_history):
    memory_mirror.record([{"id": "J-1", "seq": 2, "title": "t",
                           "confidence": 0.5, "status": "CONFIRMED"}], "2026-12-02")
    s = memory_mirror.accuracy()[2]
    assert s["sufficient"] is False      # 样本不足，不做准确率结论
    assert "样本" in " ".join(memory_mirror.build_mirror(2)["notes"])


def test_mirror_prompt_text_nonempty(temp_history):
    text = memory_mirror.mirror_prompt_text()
    assert isinstance(text, str) and text


# --------------------------------------------------------------- 午休降频（D7-30）

def test_lunch_break_suppresses_llm_scheduling(monkeypatch):
    """午休时脉冲驱动的 LLM 叙述必须被跳过（不消耗 token）。

    ``_schedule_enrich`` 按「交易日 + 行情指纹」缓存：同一份快照跑第二次会被
    视为已生成而直接返回。测试必须清掉这两个进程级缓存，否则本用例会因
    之前跑过的用例留下同名 key 而假失败（与生产逻辑无关）。
    """
    from kagent.live import api as live_api
    from tests.test_live_v2 import make_snapshot

    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    live_api._enriching.clear()

    monkeypatch.setattr(live_api, "llm_allowed", lambda *a, **k: False)
    called = []
    monkeypatch.setattr(live_api, "get_narrator",
                        lambda: type("N", (), {"enabled": lambda s: True,
                                               "enrich": lambda s, *a: called.append(1)})())
    live_api._schedule_enrich(make_snapshot(), [], force=False)
    assert called == []          # 午休：一次都不调

    live_api._schedule_enrich(make_snapshot(), [], force=True)
    # force=True（用户手动 regenerate）绕过午休限制
    assert len(called) >= 1


def test_lunch_break_suppresses_phase_analyze(monkeypatch):
    """午休时阶段分析不跑（否则每 180s 一次 LLM）。"""
    from kagent.live import api as live_api
    from tests.test_live_v2 import make_snapshot

    ran = []

    class FakeAnalyst:
        def due(self, phase):
            return True

        def analyze(self, *a, **k):
            ran.append(1)
            return {"id": "x"}

    monkeypatch.setattr(live_api, "_analyst", FakeAnalyst())
    monkeypatch.setattr(live_api, "llm_allowed", lambda *a, **k: False)
    assert live_api._maybe_analyze("INTRADAY_MONITOR", make_snapshot()) is None
    assert ran == []


def test_lunch_follows_real_clock():
    """午休判定边界（11:30–13:00），周末不算午休。"""
    from datetime import datetime

    from kagent.live.service import is_lunch_break

    assert is_lunch_break(datetime(2026, 12, 2, 11, 29)) is False
    assert is_lunch_break(datetime(2026, 12, 2, 11, 30)) is True
    assert is_lunch_break(datetime(2026, 12, 2, 12, 59)) is True
    assert is_lunch_break(datetime(2026, 12, 2, 13, 0)) is False
    assert is_lunch_break(datetime(2026, 12, 5, 12, 0)) is False   # 周六


def test_memory_failure_does_not_break_bootstrap(monkeypatch, temp_history):
    """记忆层抛异常时判断卡必须完好（隔离性）。"""
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore
    from tests.test_live_v2 import make_snapshot

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            from tests.test_action import make_stock
            return make_stock()

    importlib.reload(memory_mirror)
    monkeypatch.setattr(memory_mirror, "record",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    c = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    body = c.get("/api/v2/bootstrap").json()
    assert len(body["judgements"]) == 5      # 主流程完好
    assert body["memory"] is not None


def test_accuracy_ignores_intraday_trail_rows(temp_history):
    """准确率只认日终唯一卡；盘中的 CONFIRMED 徽章不能覆盖日终 SUSPENDED。"""
    card = {"id": "J-DUP", "seq": 3, "title": "t", "confidence": 0.6,
            "stance": "ATTACK", "status": "SUSPENDED"}
    memory_mirror.record([card], "2026-12-01")
    changed = {**card, "status": "CONFIRMED"}
    assert memory_mirror.record([changed], "2026-12-01", force=True) == 1
    s = memory_mirror.accuracy()[3]
    assert s["total"] == 1, "按行计数会把同一张卡算两次"
    assert s["decided"] == 0, "trail 的临时 CONFIRMED 不能算进日终准确率"
    assert s["confirmed"] == 0


def test_accuracy_uses_latest_eod_and_excludes_today_before_close(temp_history,
                                                                 monkeypatch):
    """日终行才计入；未收盘时今天的 eod 也不计入。"""
    monkeypatch.setattr(memory_mirror, "_after_close", lambda: False)
    card = {"id": "J-OLD", "seq": 3, "title": "t", "confidence": 0.6,
            "stance": "ATTACK", "status": "CONFIRMED"}
    memory_mirror.record([card], "2026-12-01")
    today = {**card, "id": "J-TODAY", "status": "FALSIFIED"}
    memory_mirror.record([today], memory_mirror.datetime.now().date().isoformat())
    s = memory_mirror.accuracy()[3]
    assert s["total"] == 1 and s["decided"] == 1 and s["confirmed"] == 1


def test_after_close_eod_can_supersede_morning_provisional_eod(temp_history,
                                                               monkeypatch):
    """09:15 误写的 eod 只是临时快照；15:05 后必须能追加真正的日终并结案。"""
    import kagent.live.memory_mirror as mm
    from kagent.live import verdict_ledger

    monkeypatch.setenv("KAGENT_VERDICT_LEDGER_PATH", str(temp_history.parent / "verdict.jsonl"))

    class _Ledger:
        pass
    # verdict_ledger 路径在 import 时读取 env；用其内部设置路径的方式隔离
    monkeypatch.setattr(verdict_ledger, "DEFAULT_PATH", temp_history.parent / "verdict.jsonl")

    card = {"id": "J-EOD", "seq": 3, "title": "t", "confidence": 0.5,
            "stance": "OBSERVE", "status": "SUSPENDED"}
    # 模拟旧 bug：早盘把临时状态写成 eod
    assert mm.record([card], "2026-12-14", at="2026-12-14T09:15:00") == 1
    assert mm.accuracy()[3]["decided"] == 0

    # 收盘后：旧 eod 不是最终；允许追加真正的 eod，并结案/记校准
    monkeypatch.setattr(mm, "_after_close", lambda: True)
    final = {**card, "status": "CONFIRMED"}
    assert mm.record([final], "2026-12-14", at="2026-12-14T15:06:00") == 1
    rows = [r for r in mm._read_all(limit=None) if r.get("card_id") == "J-EOD"]
    assert [r.get("status") for r in rows] == ["SUSPENDED", "CONFIRMED"]
    assert rows[-1]["at"].startswith("2026-12-14T15:06")
    assert len(verdict_ledger.records(card_id="J-EOD")) == 1
    assert mm.accuracy()[3]["confirmed"] == 1
    # 真正的日终再写一次 → 幂等
    assert mm.record([final], "2026-12-14", at="2026-12-14T15:07:00") == 0


def test_pulse_mirror_stage_never_writes_eod_before_close(monkeypatch):
    """pulse 盘中写 trail；15:05 后才写 eod（并自动结案）。"""
    from types import SimpleNamespace

    from kagent.live import api as live_api
    from kagent.live import memory_mirror

    seen: list[dict] = []
    monkeypatch.setattr(memory_mirror, "record",
                        lambda cards, as_of, **kw: seen.append({"as_of": as_of, **kw}))
    ctx = SimpleNamespace(data={"judgements": []}, as_of="2026-12-14")
    monkeypatch.setattr(memory_mirror, "_after_close", lambda: False)
    live_api._stage_memory_mirror(ctx)
    assert seen[-1] == {"as_of": "2026-12-14", "force": True}
    monkeypatch.setattr(memory_mirror, "_after_close", lambda: True)
    live_api._stage_memory_mirror(ctx)
    assert seen[-1] == {"as_of": "2026-12-14"}


def test_accuracy_reads_full_history_not_max_read_window(temp_history):
    """D15-20：accuracy 要读全量（默认 _read_all 只读最近 400 行 → 老卡被挤出）。"""
    import json as _json

    memory_mirror.record([{"id": "J-OLD", "seq": 2, "title": "old",
                           "confidence": 0.5, "status": "CONFIRMED"}], "2026-01-01")
    # 直接造 450 行后面的记录（同 seq），把老卡挤出 400 行的窗口
    extra = [{"card_id": f"J-NEW-{i}", "seq": 2, "as_of": "2026-12-01",
              "status": "SUSPENDED", "confidence": 0.5, "title": "n"}
             for i in range(450)]
    with temp_history.open("a", encoding="utf-8") as fh:
        for r in extra:
            fh.write(_json.dumps(r, ensure_ascii=False) + "\n")
    s = memory_mirror.accuracy()[2]
    assert s["confirmed"] >= 1, "老卡被 MAX_READ 窗口挤掉 → accuracy 少了历史样本"
    assert s["decided"] >= 1
