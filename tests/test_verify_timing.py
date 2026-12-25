"""验证签名的时点口径（P0-2 回归）：**没到期就不许结案，日终只结一次**。

## 实测病灶

``verdict_log.jsonl`` 2026-11-27 的四张卡，在 **2026-12-10 09:57** 就被打上
``confirmed/falsified``，而它们的证伪条件写的是「2026-12-10 竞价 / 开盘 30 分钟 /
全天成交跌破 X」——09:57 不可能验证「全天」。

同一张卡 ``J-20261214-05`` 一天内被写入 **94 次**（09:15→14:57），
全天 ``SUSPENDED→CONFIRMED→SUSPENDED`` 翻转 52 次。徽章不是「判断被审判」，
而是「脉冲噪声驱动的闪烁」；``stats().hit_rate`` 的分母因此被这种翻转污染。

这里钉四条：

1. 签名里带未来时点的条件，在到期前求值为 ``unknown``（既不命中也不误判）；
2. 未到期条件缺数据时不算「数据缺失」（那是正常状态，不是故障）；
3. 已到期条件照常判定（不能为了防提前确认把验证整体关掉）；
4. ``seal(force=False)`` 只在**日终**写；盘中由 pulse 调用时 ``force=True`` 不写签名。
"""
from __future__ import annotations


import pytest

from kagent.live import verify


# ---------------------------------------------------------------- 时点提取

@pytest.mark.parametrize("text, expect_slot", [
    ("2026-12-10 10:30 两市成交 <15130 亿（同比 <0.75x）", "10:30"),
    ("2026-12-10 全天成交跌破 16138 亿", "15:05"),
    ("2026-12-10 竞价 芯片 高开家数 <40%", "09:45"),
    ("开盘 30 分钟 科创50 转正且量能回到 1.0x 以上", "09:45"),
    # 只有日期没有时点：日内的价差收敛随时可判，不设时间门
    ("2026-12-14 两极价差收敛至 ±1pct 以内", ""),
    ("炸板率 >25% 且跌停家数增加", ""),
])
def test_due_slot_parser(text, expect_slot):
    assert verify.due_slot(text) == expect_slot


def test_due_slot_accepts_next_day_prefix():
    """带「次日/明日」前缀的条件：日期未知，但时点仍要能读出来。"""
    assert verify.due_slot("次日 09:45 前板块涨停 ≥12 家") == "09:45"
    assert verify.due_slot("明日全天成交跌破 1.2 万亿") == "15:05"


# ---------------------------------------------------------------- 求值守卫

def _snap(limit_up=58, up_ratio=0.28, amount_ratio=0.94):
    return {"breadth": {"limit_up": limit_up, "up_ratio": up_ratio},
            "liquidity": {"ratio": amount_ratio}}


def test_future_slot_is_unknown_not_hit():
    """09:57 时「全天成交跌破」必然为真——但没到收盘，就不能算命中。"""
    chk = {"key": "j3_full_day", "kind": "falsify",
           "text": "2026-12-10 全天成交跌破 16138 亿",
           "expr": {"op": "lt", "path": "liquidity.ratio", "value": 99.0}}
    res = verify.evaluate_check(chk["expr"], _snap(), now="2026-12-10T09:57:00",
                                text=chk["text"])
    assert res["result"] == "unknown"
    assert "未到期" in res["detail"]


def test_future_slot_becomes_decidable_after_close():
    chk = {"text": "2026-12-10 全天成交跌破 16138 亿"}
    res = verify.evaluate_check({"op": "lt", "path": "liquidity.ratio", "value": 99.0},
                                _snap(), now="2026-12-10T15:05:00", text=chk["text"])
    assert res["result"] == "hit"


def test_intraday_slot_decidable_after_its_time():
    text = "2026-12-10 10:30 两市成交 <15130 亿（同比 <0.75x）"
    expr = {"op": "lt", "path": "liquidity.ratio", "value": 0.75}
    snap = _snap(amount_ratio=0.60)
    before = verify.evaluate_check(expr, snap, now="2026-12-10T10:29:00", text=text)
    after = verify.evaluate_check(expr, snap, now="2026-12-10T10:31:00", text=text)
    assert before["result"] == "unknown"
    assert after["result"] == "hit"


def test_next_day_slot_is_unknown_on_the_same_day():
    text = "2026-12-09 竞价 消费电子概念 高开家数 ≥60% 且龙头高开 ≥2%"
    expr = {"op": "gte", "path": "breadth.up_ratio", "value": 0.6}
    res = verify.evaluate_check(expr, _snap(up_ratio=0.9), now="2026-12-09T09:16:00",
                                text=text)
    assert res["result"] == "unknown"


def test_condition_without_time_is_evaluated_as_before():
    expr = {"op": "lt", "path": "liquidity.ratio", "value": 1.0}
    res = verify.evaluate_check(expr, _snap(), now="2026-12-10T10:00:00",
                                text="炸板率 >25% 且跌停家数增加")
    assert res["result"] == "hit"


def test_engine_does_not_confirm_on_undue_conditions():
    """引擎层：全部确认点都未到期 → 徽章保持挂起（不能提前采信）。"""
    eng = verify.VerificationEngine()
    cards = [{
        "id": "J-1", "title": "t", "claim": "c",
        "checks": [
            {"kind": "confirm", "key": "c1", "text": "2026-12-10 全天成交 > 1.5 万亿",
             "expr": {"op": "gt", "path": "liquidity.ratio", "value": 1.0}},
        ],
    }]
    snap = _snap(amount_ratio=2.0)          # 条件本身已满足
    eng.run(snap, cards, now="2026-12-10T09:57:00")     # 建基线
    eng.run(snap, cards, now="2026-12-10T09:58:00")
    st = eng.state_of("J-1")
    assert st["status"] == verify.SUSPENDED


def test_engine_confirm_after_due():
    eng = verify.VerificationEngine()
    cards = [{
        "id": "J-1", "title": "t", "claim": "c",
        "checks": [
            {"kind": "confirm", "key": "c1", "text": "2026-12-10 全天成交 > 1.5 万亿",
             "expr": {"op": "gt", "path": "liquidity.ratio", "value": 1.0}},
        ],
    }]
    snap = _snap(amount_ratio=2.0)
    eng.run(snap, cards, now="2026-12-10T14:00:00")
    eng.run(snap, cards, now="2026-12-10T15:05:00")
    assert eng.state_of("J-1")["status"] == verify.CONFIRMED


# ---------------------------------------------------------------- 结案只写一次

def _cards(status="CONFIRMED"):
    return [{"id": "J-T-1", "seq": 5, "title": "板块分化", "stance": "OBSERVE",
             "confidence": 0.4, "status": status, "concepts": ["数据中心"]}]


@pytest.fixture()
def isolated_ledger(tmp_path, monkeypatch):
    from kagent.live import memory_mirror, verdict_ledger

    monkeypatch.setattr(verdict_ledger, "DEFAULT_PATH", tmp_path / "verdict.jsonl")
    monkeypatch.setattr(memory_mirror, "HISTORY_PATH", tmp_path / "history.jsonl")
    # 这些用例检验旧 verdict_log 的自动结案路径；确保新预测账本未启用，
    # 不受 session 级 KAGENT_PREDICTIONS_PATH 被其他用例写入后的泄漏影响。
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "predictions.jsonl"))
    memory_mirror.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    return verdict_ledger


def test_intraday_run_does_not_seal(isolated_ledger):
    """盘中脉冲（force=True）只记轨迹，**不结案**。"""
    from kagent.live import memory_mirror

    memory_mirror.record(_cards(), "2026-12-14", force=True)
    assert isolated_ledger.records(card_id="J-T-1") == []


def test_eod_run_seals_exactly_once(isolated_ledger):
    """日终快照结案一次；当天再跑（幂等）也不会重复写。"""
    from kagent.live import memory_mirror

    memory_mirror.record(_cards(), "2026-12-14")
    memory_mirror.record(_cards(), "2026-12-14")
    rows = isolated_ledger.records(card_id="J-T-1")
    assert len(rows) == 1
    assert rows[0]["outcome"] == "confirmed"


def test_market_hours_force_run_is_still_not_eod(isolated_ledger):
    """盘中即使被标成日终，也不能结案——除非显式声明这是收盘后的快照。"""
    from kagent.live import memory_mirror

    memory_mirror.record(_cards(), "2026-12-14", at="2026-12-14T10:53:00", eod=False)
    assert isolated_ledger.records(card_id="J-T-1") == []


def test_legacy_verdict_ledger_stops_writing_once_predictions_exist(
        isolated_ledger, tmp_path, monkeypatch):
    """不可变预测账本启用后，旧 verdict_log 只读：不再追加当日 nowcast 结案。"""
    from kagent.live import memory_mirror

    pred_path = tmp_path / "predictions.jsonl"
    pred_path.write_text(
        '{"kind": "prediction", "prediction_id": "P-X", "as_of": "2026-12-14"}\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(pred_path))
    memory_mirror.record(_cards(), "2026-12-14")
    assert isolated_ledger.records(card_id="J-T-1") == []
