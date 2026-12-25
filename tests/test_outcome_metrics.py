"""内部自评口径：有效日终、invalid 排除、自评阈值、经验上下文过滤。"""

from __future__ import annotations

import json

from kagent.live import outcome_metrics as om


def _row(cid, status, *, at="2026-12-24T15:06:00", mode="eod", conf=0.5):
    return {"as_of": "2026-12-24", "at": at, "card_id": cid, "mode": mode,
            "status": status, "confidence": conf, "seq": 3, "title": "t"}


def test_is_after_close_eod():
    assert om.is_after_close_eod(_row("A", "CONFIRMED", at="2026-12-24T15:05:00")) is True
    assert om.is_after_close_eod(_row("A", "CONFIRMED", at="2026-12-24T15:04:59")) is False
    assert om.is_after_close_eod(_row("A", "CONFIRMED", at="2026-12-24T09:15:00")) is False
    assert om.is_after_close_eod(_row("A", "CONFIRMED", at="2026-12-24T15:10:00", mode="trail")) is False
    # 旧格式无 at 不能证明是日终
    assert om.is_after_close_eod({"card_id": "A", "status": "CONFIRMED", "mode": "eod"}) is False


def test_build_canonical_only_final_eod_and_excludes_invalid():
    rows = [
        _row("J-OK-1", "CONFIRMED", at="2026-12-24T15:06:00", conf=0.6),
        _row("J-OK-2", "FALSIFIED", at="2026-12-24T15:06:00", conf=0.4),
        _row("J-PRE", "CONFIRMED", at="2026-12-24T09:15:00", conf=0.9),
        _row("J-BAD", "CONFIRMED", at="2026-12-24T15:06:00", conf=0.8),
        _row("J-TRAIL", "CONFIRMED", at="2026-12-24T15:10:00", mode="trail", conf=0.7),
    ]
    out = om.build(rows=rows, invalid_ids={"J-BAD"})
    can = out["canonical"]
    assert can["basis"] == "after_close_eod"
    assert can["n_decided"] == 2
    assert can["confirmed"] == 1 and can["falsified"] == 1
    assert can["hit_rate"] == 0.5
    assert can["brier"] == 0.16  # ((.6-1)^2 + (.4-0)^2)/2
    assert can["sufficient"] is False
    assert "证据不足" in can["verdict"]
    d = out["diagnostics"]
    assert d["eod_after_close"] == 2 and d["eod_preclose"] == 1
    assert d["invalid_ids"] == 1
    # 旧盘前 eod 只进审计，不算成绩
    legacy = d["legacy_preclose_eod"]
    assert legacy["n_decided"] == 1 and legacy["hit_rate"] == 1.0
    assert legacy["basis"].endswith("legacy_audit_only")


def test_summarize_requires_30_decided_before_sufficient():
    rows = [_row(f"J-{i}", "CONFIRMED" if i < 20 else "FALSIFIED")
            for i in range(29)]
    s29 = om._summarize(rows, basis="after_close_eod")
    assert s29["sufficient"] is False
    rows30 = [_row(f"J-{i}", "CONFIRMED" if i < 20 else "FALSIFIED")
              for i in range(30)]
    s30 = om._summarize(rows30, basis="after_close_eod")
    assert s30["sufficient"] is True
    assert s30["hit_rate"] == round(20 / 30, 4)
    assert s30["wilson_95"][0] < s30["hit_rate"] < s30["wilson_95"][1]


def test_memory_accuracy_excludes_invalid(tmp_path, monkeypatch):
    from kagent.live import memory_mirror as mm
    from kagent.live import verdict_ledger

    p = tmp_path / "judgement_history.jsonl"
    rows = [
        # _row 默认 as_of=今天；这里构造的是 12-14 的已收盘行 → as_of 必须同一天，
        # 否则在 15:05 前跑测试时会被「今日 eod 不进准确率」正确排除（KeyError: 3）。
        {**_row("J-GOOD", "CONFIRMED", at="2026-12-14T15:06:00", conf=0.6),
         "as_of": "2026-12-14"},
        {**_row("J-BAD", "CONFIRMED", at="2026-12-14T15:06:00", conf=0.9),
         "as_of": "2026-12-14"},
    ]
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    monkeypatch.setattr(mm, "HISTORY_PATH", p)
    monkeypatch.setattr(verdict_ledger, "invalid_ids", lambda: {"J-BAD"})
    s = mm.accuracy()[3]
    assert s["total"] == 1 and s["decided"] == 1
    assert s["confirmed"] == 1 and s["confirmed_rate"] == 1.0


def test_self_context_review_only_injects_usable_days(monkeypatch):
    from kagent.live import review_digest as rd
    from kagent.live import review_settlement as rs
    from kagent.live import self_context as sc

    monkeypatch.setattr(rs, "latest_settlements", lambda: {
        "2026-12-08": {"verdict": "hit"},
        "2026-12-09": {"verdict": "miss"},
    })
    monkeypatch.setattr(rd, "audit", lambda by_day: {
        "usable_days": ["2026-12-08"],
        "days": [{"as_of": "2026-12-08", "usable": True},
                 {"as_of": "2026-12-09", "usable": False}],
    })
    out = sc.experience_block()
    rv = out["review"]
    assert rv["days"] == 1 and rv["hit"] == 1
    assert "miss" not in rv
    assert rv["usable_days"] == 1 and rv["all_days"] == 2
    raw = out["review_raw_audit"]
    assert raw["days"] == 2 and raw["hit"] == 1 and raw["miss"] == 1
    assert "仅审计" in raw["note"]


def test_build_uses_immutable_predictions_when_available(tmp_path, monkeypatch):
    """有冻结预测账本后，自评成绩必须改用到期验证，而不是旧可变形 eod。"""
    p = tmp_path / "predictions.jsonl"
    rows = [
        {"kind": "prediction", "prediction_id": "P1", "as_of": "2026-12-25",
         "seq": 1, "confidence": 0.6, "title": "t"},
        {"kind": "outcome", "prediction_id": "P1", "outcome": "confirmed"},
        {"kind": "prediction", "prediction_id": "P2", "as_of": "2026-12-25",
         "seq": 2, "confidence": 0.4, "title": "t2"},
        {"kind": "outcome", "prediction_id": "P2", "outcome": "falsified"},
    ]
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(p))
    from kagent.live import memory_mirror

    monkeypatch.setattr(memory_mirror, "_read_all", lambda **kw: [])
    out = om.build()
    assert out["canonical"]["basis"] == "immutable_eod_prediction"
    assert out["canonical"]["n_decided"] == 2
    assert out["canonical"]["hit_rate"] == 0.5
    assert "immutable_predictions" in out["diagnostics"]
