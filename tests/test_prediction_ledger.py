"""不可变预测账本：日终冻结、到期原样验证、有效样本才进入学习。"""

from __future__ import annotations

import json
from datetime import datetime

from kagent.live import prediction_ledger as pl


def _card(seq=1, title="主线转弱", checks=None, confidence=0.6,
          next_check="2026-12-28 09:15"):
    return {
        "id": f"J-20261225-{seq:02d}",
        "seq": seq,
        "title": title,
        "claim": "主线转弱",
        "stance": "DEFEND",
        "confidence": confidence,
        "next_check": next_check,
        "checks": checks or [{
            "kind": "confirm", "key": "x", "text": "2026-12-28 09:15 涨停 ≥10",
            "expr": {"op": "gte", "path": "breadth.limit_up", "value": 10},
        }],
    }


def test_freeze_is_immutable_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    card = _card()
    assert pl.freeze_eod([card], "2026-12-25") == 1
    card["title"] = "后来被改写成抱团"
    card["checks"][0]["expr"]["value"] = 999
    assert pl.freeze_eod([card], "2026-12-25") == 0

    preds, _ = pl._state()
    frozen = preds["P-20261225-01"]
    assert frozen["title"] == "主线转弱"
    assert frozen["checks"][0]["expr"]["value"] == 10
    assert frozen["due_date"] == "2026-12-28"


def test_due_date_prevents_same_day_scoring(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_card()], "2026-12-25")
    # 12-25 下午行情命中也不能提前算——这是原 verdict_log 的 P0 自欺。
    assert pl.evaluate_due({"as_of": "2026-12-25", "breadth": {"limit_up": 99}},
                           datetime(2026, 12, 25, 15, 6)) == []
    assert pl.resolved() == []

    out = pl.evaluate_due({"as_of": "2026-12-28", "breadth": {"limit_up": 20}},
                          datetime(2026, 12, 28, 9, 20))
    assert out[0]["outcome"] == "confirmed"
    assert pl.resolved()[0]["prediction_id"] == "P-20261225-01"
    assert pl.evaluate_due({"as_of": "2026-12-28", "breadth": {"limit_up": 20}},
                           datetime(2026, 12, 28, 9, 21)) == []


def test_unknown_at_due_expires_instead_of_becoming_confirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_card()], "2026-12-25")
    # 没用对应交易日快照：过期，不拿旧快照补考。
    out = pl.evaluate_due({"as_of": "2026-12-26", "breadth": {"limit_up": 20}},
                          datetime(2026, 12, 29, 15, 6))
    assert out[0]["outcome"] == "expired"
    assert pl.stats()["n"] == 0


def test_new_weight_loop_counts_falsified_symmetrically(tmp_path, monkeypatch):
    p = tmp_path / "p.jsonl"
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(p))
    rows = []
    for i, outcome in enumerate(("confirmed", "falsified", "confirmed")):
        rows.append({"kind": "prediction", "prediction_id": f"P{i}",
                     "as_of": "2026-12-25", "seq": 1, "confidence": 0.6})
        rows.append({"kind": "outcome", "prediction_id": f"P{i}",
                     "outcome": outcome})
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(pl, "MIN_WEIGHT_SAMPLES", 3)

    from kagent.strategy import review_weights as rw

    res = rw.analyze()
    assert res["source"] == "immutable_predictions"
    assert res["samples"] == 3
    # 3 条里 1 条错也要进错例统计；旧路径只把 wrong_judgement 算错，自动
    # 证伪会被完全过滤，导致“只奖励赢家”。
    assert res["per_factor"]["dominance"]["misses"] == 1
    assert res["per_factor"]["dominance"]["hits"] == 2


def test_prediction_stats_use_real_hit_rate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_card()], "2026-12-25")
    pl.evaluate_due({"as_of": "2026-12-28", "breadth": {"limit_up": 20}},
                    datetime(2026, 12, 28, 9, 20))
    st = pl.stats()
    assert st["n"] == 1 and st["confirmed"] == 1
    assert st["hit_rate"] == 1.0
    assert st["sufficient"] is False


def _ten_oclock_card():
    return _card(
        next_check="2026-12-28 10:00",
        checks=[{
            "kind": "confirm", "key": "x",
            "text": "2026-12-28 10:00 涨停 ≥10",
            "expr": {"op": "gte", "path": "breadth.limit_up", "value": 10},
        }],
    )


def test_late_snapshot_is_not_used_as_10_oclock_check(tmp_path, monkeypatch):
    """软件 11:00 才开，不能拿 11:00 的 snap 冒充 10:00 的检查。"""
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_ten_oclock_card()], "2026-12-25")
    snap = {"as_of": "2026-12-28", "breadth": {"limit_up": 99}}
    assert pl.evaluate_due(snap, datetime(2026, 12, 28, 11, 0)) == []
    assert pl._check_snapshot_index() == {}

    out = pl.evaluate_due(snap, datetime(2026, 12, 28, 15, 6))
    assert out[0]["outcome"] == "expired"
    assert "未在检查时点捕获快照" in out[0]["note"]
    assert pl.stats()["expired"] == 1 and pl.stats()["n"] == 0


def test_captured_checkpoint_is_immutable_and_used(tmp_path, monkeypatch):
    """10:00:30 捕获的快照被冻结：10:05 的新行情不能把它翻成 confirmed。"""
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_ten_oclock_card()], "2026-12-25")
    early = {"as_of": "2026-12-28", "breadth": {"limit_up": 5}}
    assert pl.evaluate_due(early, datetime(2026, 12, 28, 10, 0, 30)) == []
    snaps = pl._check_snapshot_index()
    assert ("2026-12-28", "2026-12-28T10:00") in snaps
    rec = snaps[("2026-12-28", "2026-12-28T10:00")]
    assert rec["snapshot"]["breadth"]["limit_up"] == 5
    assert "_rows" not in rec["snapshot"]

    # 后来盘面变了，但检查时点的输入已冻结，仍只能用 5 判 → 不能 confirmed。
    later = {"as_of": "2026-12-28", "breadth": {"limit_up": 99}}
    assert pl.evaluate_due(later, datetime(2026, 12, 28, 10, 5)) == []
    out = pl.evaluate_due(later, datetime(2026, 12, 28, 15, 6))
    assert out[0]["outcome"] == "expired"
    assert out[0]["points"][0]["actual"] == 5


def test_captured_checkpoint_outcome_records_snapshot_id(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "p.jsonl"))
    pl.freeze_eod([_ten_oclock_card()], "2026-12-25")
    snap = {"as_of": "2026-12-28", "breadth": {"limit_up": 20}}
    out = pl.evaluate_due(snap, datetime(2026, 12, 28, 10, 0, 30))
    assert out[0]["outcome"] == "confirmed"
    assert out[0]["snapshot_id"].startswith("S-20261228-")
    assert out[0]["check_slot"] == "2026-12-28T10:00:00"
    assert out[0]["captured_at"] == "2026-12-28T10:00:30"
    assert pl.stats()["expired"] == 0
