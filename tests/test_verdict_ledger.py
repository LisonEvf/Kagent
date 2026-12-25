"""证伪档案（Verdict Ledger）：只追加、可补录、能统计。

## 这组测试在保护什么

用户反馈「证伪的判断要存档可查询，但是要及时补充新判断」。

系统每天生成 5 张判断卡，次日三段验证打勾——但**验证只覆盖当前状态**：
昨天的判断被证伪后，"我错在哪"这条信息会被下一次快照冲掉。
而真正要积累的恰恰是这些：哪些判断反复错、错在哪一类。

三条约束：
1. **只追加**：结案后不能改，要修正就追加 amend（历史链完整可见）；
2. **必须能补录**：自动验证拿不到的部分（"主线判断对不对"）由人补；
3. **待补不消失**：未结案的会一直挂"待补"，这正是最需要回看的部分。
"""

from __future__ import annotations

import pytest

from kagent.live import verdict_ledger as vl


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_VERDICT_LEDGER_PATH", str(tmp_path / "verdict.jsonl"))
    # 本文件验的是 legacy verdict_log 的迁移口径；预测账本一旦存在（同
    # session 其他用例会写），review_weights 会按设计切到新账本。
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "predictions-none.jsonl"))
    monkeypatch.setenv("KAGENT_ALLOW_LEGACY_WEIGHTS", "1")
    yield


def card(cid="J-20261208-101", theme=1, conf=0.62, stance="ATTACK"):
    return {
        "id": cid, "theme": theme, "title": "主线抱团延续",
        "claim": "芯片主线今日缩量不破，次日仍有承接",
        "stance": stance, "confidence": conf,
        "falsify": ["板块涨停 <15 家", "竞价高开被吃线"],
    }


# ---------------------------------------------------------------- 结案


def test_seal_writes_record():
    r = vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
                note="次日缩量跌破", cause=vl.CAUSE_JUDGEMENT)
    assert r["kind"] == vl.KIND_SEAL
    assert r["card_id"] == "J-20261208-101"
    assert r["outcome"] == "falsified"
    rows = vl.records(card_id="J-20261208-101")
    assert len(rows) == 1


def test_seal_rejects_bad_outcome():
    with pytest.raises(ValueError):
        vl.seal(card(), as_of="2026-12-08", outcome="whatever")


def test_seal_keeps_falsify_conditions():
    """证伪条件必须留在档案里 —— 复盘时才能看出"当时定的判据对不对"。"""
    r = vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED)
    assert r["falsify"] == ["板块涨停 <15 家", "竞价高开被吃线"]


def test_unknown_cause_is_normalized():
    r = vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED,
                cause="随便写的")
    assert r["cause"] == vl.CAUSE_OTHER


# ---------------------------------------------------------------- 只追加


def test_amend_does_not_rewrite_original():
    """修正必须追加，原记录保留 —— 历史链完整可回溯。"""
    vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    vl.amend("J-20261208-101", as_of="2026-12-08", cause=vl.CAUSE_DATA,
             note="其实当天数据缺失，不算判断错")
    rows = vl.records(card_id="J-20261208-101")
    assert len(rows) == 2
    assert rows[0]["kind"] == vl.KIND_SEAL
    assert rows[1]["kind"] == vl.KIND_AMEND
    # 原记录的 cause 没被改
    assert rows[0]["cause"] == vl.CAUSE_JUDGEMENT


def test_effective_merges_latest_amend():
    vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT, note="初判")
    vl.amend("J-20261208-101", as_of="2026-12-08", cause=vl.CAUSE_DATA,
             note="重看数据后修正")
    eff = vl.effective("J-20261208-101", "2026-12-08")
    assert eff["outcome"] == "falsified"
    assert eff["cause"] == vl.CAUSE_DATA      # 以修正为准
    assert "初判" in eff["note"] and "重看数据后修正" in eff["note"]
    assert eff.get("amended_at")


def test_note_appends_without_changing_outcome():
    vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    vl.note("J-20261208-101", "这次对是因为踩对了缩量惜售", as_of="2026-12-08")
    eff = vl.effective("J-20261208-101", "2026-12-08")
    assert eff["outcome"] == "confirmed"
    assert "缩量惜售" in eff["note"]


def test_effective_none_when_not_sealed():
    vl.note("J-NEVER-SEALED", "只有备注没有结案")
    assert vl.effective("J-NEVER-SEALED") is None


def test_same_card_id_across_days_is_distinct():
    """每天会重新生成同 id 的判断卡，所以 (card_id, as_of) 才是主键。"""
    vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED)
    vl.seal(card(), as_of="2026-12-09", outcome=vl.OUTCOME_CONFIRMED)
    assert vl.effective("J-20261208-101", "2026-12-08")["outcome"] == "falsified"
    assert vl.effective("J-20261208-101", "2026-12-09")["outcome"] == "confirmed"


# ---------------------------------------------------------------- 统计


def test_stats_hit_rate():
    vl.seal(card("A", theme=1), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    vl.seal(card("B", theme=1), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    vl.seal(card("C", theme=2), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    s = vl.stats()
    assert s["total"] == 3
    assert s["by_outcome"]["confirmed"] == 2
    assert s["by_outcome"]["falsified"] == 1
    assert s["hit_rate"] == pytest.approx(0.6667, abs=1e-3)


def test_stats_by_theme_and_cause():
    """按主题/归因分布是第 6 步复盘加权的直接输入。"""
    vl.seal(card("A", theme=1), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    vl.seal(card("B", theme=1), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    vl.seal(card("C", theme=2), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    s = vl.stats()
    assert s["by_theme"]["1"]["falsified"] == 2
    assert s["by_theme"]["2"]["confirmed"] == 1
    assert s["by_cause"][vl.CAUSE_JUDGEMENT] == 2


def test_stats_empty_hit_rate_is_none_not_zero():
    """没有已结案样本时 hit_rate 是 None，不是 0 —— 0 会被误读成"全错"。"""
    assert vl.stats()["hit_rate"] is None


def test_stats_dedupes_same_card_repeated_seals():
    """4 张卡×3 重复 seal 不能算成 12 个独立样本。"""
    for _ in range(3):
        vl.seal(card("A", theme=1), as_of="2026-12-21", outcome=vl.OUTCOME_CONFIRMED)
    vl.seal(card("B", theme=1), as_of="2026-12-21", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    s = vl.stats()
    assert s["total"] == 2 and s["settled"] == 2
    assert s["by_outcome"]["confirmed"] == 1
    assert s["hit_rate"] == pytest.approx(0.5)
    assert len(vl.unique_seals()) == 2


def test_review_weights_uses_unique_cards_not_duplicate_rows():
    """重复 seal 不能把 review_weights 的 samples 撑过 can_apply 门槛。"""
    for _ in range(3):
        vl.seal(card("A", theme=1), as_of="2026-12-21", outcome=vl.OUTCOME_CONFIRMED)
    vl.seal(card("B", theme=1), as_of="2026-12-21", outcome=vl.OUTCOME_FALSIFIED,
            cause=vl.CAUSE_JUDGEMENT)
    from kagent.strategy import review_weights
    r = review_weights.analyze()
    assert r["samples"] == 2
    assert r["can_apply"] is False


# ---------------------------------------------------------------- 待补录


def test_pending_lists_unsealed_cards():
    cards = [card("A"), card("B")]
    vl.seal(cards[0], as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    pending = vl.pending_for("2026-12-08", cards)
    assert [p["card_id"] for p in pending] == ["B"]
    assert pending[0]["due"] == "2026-12-09"


def test_pending_empty_when_all_sealed():
    cards = [card("A"), card("B")]
    for c in cards:
        vl.seal(c, as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    assert vl.pending_for("2026-12-08", cards) == []


def test_pending_keeps_falsify_for_conviction_check():
    """待补条目要带证伪条件，补录时才能"对着当时的判据"判断对错。"""
    pending = vl.pending_for("2026-12-08", [card()])
    assert pending[0]["falsify"]


def test_records_since_filter():
    vl.seal(card("A"), as_of="2026-12-01", outcome=vl.OUTCOME_CONFIRMED)
    vl.seal(card("B"), as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED)
    assert len(vl.records(since="2026-12-05")) == 1


def test_corrupt_line_is_skipped():
    vl.seal(card("A"), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    from pathlib import Path
    import os

    p = Path(os.environ["KAGENT_VERDICT_LEDGER_PATH"])
    with p.open("a", encoding="utf-8") as fh:
        fh.write("{坏行\n")
    rows = vl.records()
    assert len(rows) == 1, "坏行跳过，不影响其余记录"


def test_seal_takes_theme_from_seq():
    """D15-24：真卡只有 seq（theme 是中文标签）→ 结案 theme 不能恒为 0。"""
    c = {"id": "J-20261208-102", "seq": 4, "theme": "大小盘风格",
         "title": "大小盘风格", "claim": "c", "stance": "OBSERVE",
         "confidence": 0.5, "falsify": ["x"]}
    r = vl.seal(c, as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    assert r["theme"] == 4, "theme 必须来自 seq（否则 review_weights 只能平摊 4 因子）"


def test_invalid_marking_excludes_from_stats():
    """D15-25：标 invalid 的记录不改写旧账，但 stats 不再计入（幂等）。"""
    vl.seal(card(), as_of="2026-12-08", outcome=vl.OUTCOME_CONFIRMED)
    assert vl.stats()["settled"] == 1
    rec = vl.mark_invalid("J-20261208-101", "test_fixture")
    assert rec["kind"] == vl.KIND_INVALID
    assert vl.invalid_ids()["J-20261208-101"] == "test_fixture"
    assert vl.stats()["settled"] == 0           # 被排除
    again = vl.mark_invalid("J-20261208-101", "whatever")
    assert again.get("already") is True          # 幂等
    assert len(vl.records(card_id="J-20261208-101")) == 1   # 旧账仍在、未被改写
