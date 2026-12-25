"""结案归因（cause）必须落值 —— 学习回路的入口。

## 病灶

`verdict_log.jsonl` 26 条 seal 里 **25 条 `cause` 为空**。而
`review_weights.analyze()` 只认 `wrong_judgement` 这一种归因：

    ADJUSTABLE_CAUSES = {"wrong_judgement"}

于是从 26 条结案里筛出 **1 条**可用样本，永远 < 20 的门槛，
`can_apply=False`、权重从未变过。**学习回路不是坏了，是从来没被喂过数据。**

根因很具体：`memory_mirror._seal_if_new()` 调 `vl.seal()` 时**根本没传 cause**，
`seal()` 的默认值是 `cause=""`，于是每条都是空串。

## 这里的口径

归因必须是**可计算**的（规则判定，LLM 不参与 —— plan §0 硬边界），且要保守：

- 决不给 ``wrong_judgement``：那是「判断本身错了」，需要人来认，自动判定会
  把权重调向自我确认的方向（闭环自欺）；
- 卡上有数据缺失 / 验证未完成 → ``data_missing``；
- 卡在**盘中已经被反向推翻过**（曾经证伪又转采信、或反之）→ ``deception``
  （被盘中走势欺骗，改权重解决不了）；
- 正常确认 → ``pattern_inside``（按规则成立，是策略成本，不改规则）；
- 证据不足，落 ``other``，不硬塞。

于是 ``review_weights`` 依然拿不到可调权样本（因为 ``wrong_judgement`` 只来自人工），
这是**刻意**的：自动归因的价值在于「让 25 条空白变成可分类的样本」，
而不是「让机器自己决定改权重」。
"""
from __future__ import annotations

import pytest

from kagent.live import memory_mirror, verdict_ledger


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(verdict_ledger, "DEFAULT_PATH", tmp_path / "verdict.jsonl")
    monkeypatch.setattr(memory_mirror, "HISTORY_PATH", tmp_path / "history.jsonl")
    # 旧 verdict_log 自动结案用例：隔离 session 共享的预测账本路径。
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "predictions.jsonl"))
    memory_mirror.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    return verdict_ledger


def _card(status="CONFIRMED", **kw):
    c = {"id": "J-T-1", "seq": 5, "title": "板块分化", "stance": "OBSERVE",
         "confidence": 0.4, "status": status, "concepts": ["数据中心"]}
    c.update(kw)
    return c


# ---------------------------------------------------------------- 自动归因

def test_auto_seal_writes_a_cause(ledger):
    """最基本的：结案不能再留空 cause。"""
    memory_mirror.record([_card()], "2026-12-14")
    rows = ledger.records(card_id="J-T-1")
    assert len(rows) == 1
    assert rows[0]["cause"], "cause 为空——学习回路又断在入口"
    assert rows[0]["cause"] in ledger.CAUSES


def test_falsified_normal_is_pattern_inside(ledger):
    """正常判错（按规则成立、事后被证伪）→ 模式内亏损，不改权重。"""
    memory_mirror.record([_card("FALSIFIED")], "2026-12-14")
    r = ledger.records(card_id="J-T-1")[0]
    assert r["cause"] == verdict_ledger.CAUSE_INSIDE


def test_confirmed_is_pattern_inside(ledger):
    memory_mirror.record([_card("CONFIRMED")], "2026-12-14")
    r = ledger.records(card_id="J-T-1")[0]
    assert r["cause"] == verdict_ledger.CAUSE_INSIDE


def test_data_missing_when_verification_degraded(ledger):
    """验证点时数据缺失 → 这是 data_missing，不该被当成判断错。"""
    card = _card("FALSIFIED", verification={"missing": ["limit_up_pool"]})
    memory_mirror.record([card], "2026-12-14")
    r = ledger.records(card_id="J-T-1")[0]
    assert r["cause"] == verdict_ledger.CAUSE_DATA


def test_deception_when_card_flipped_intraday(ledger):
    """卡在盘中先被证实、后被推翻（或反之）→ 被走势欺骗。"""
    # 盘中轨迹：同一张卡当天**先出现过相反结论**（这里先证伪，收盘转采信）。
    memory_mirror.record([_card("FALSIFIED", confidence=0.5)], "2026-12-14", force=True)
    memory_mirror.record([_card("CONFIRMED", confidence=0.4)], "2026-12-14")
    r = ledger.records(card_id="J-T-1")[0]
    assert r["cause"] == verdict_ledger.CAUSE_DECEPTION


# ---------------------------------------------------------------- 写入顺序

def test_eod_is_written_even_when_trail_already_exists(ledger):
    """盘中先有轨迹、日终才出结论 —— 这是最正常的顺序，日终行不能被丢掉。

    实测：``record()`` 用 ``(as_of, card_id)`` 判重，把**轨迹行**也算进去了，
    于是「盘中先写一版、收盘再写终版」时终版被静默跳过（``eod write: 0``），
    历史里只留下盘中的中间态，而且那天这张卡**根本没有结案**。
    """
    trail = memory_mirror.record([_card("SUSPENDED", confidence=0.5)], "2026-12-14",
                                 force=True)
    eod = memory_mirror.record([_card("FALSIFIED", confidence=0.4)], "2026-12-14")
    assert trail == 1
    assert eod == 1, "日终行被判重丢弃了"
    assert len(ledger.records(card_id="J-T-1")) == 1, "有轨迹时也要能结案"


def test_eod_still_idempotent(ledger):
    """日终快照本身仍要幂等：同一天重复写只落一次。"""
    assert memory_mirror.record([_card()], "2026-12-14") == 1
    assert memory_mirror.record([_card()], "2026-12-14") == 0
    assert len(ledger.records(card_id="J-T-1")) == 1


def test_never_auto_assigns_wrong_judgement(ledger):
    """自动归因**绝不**产出 wrong_judgement —— 那是调权的开关，只能人工给。"""
    for status in ("CONFIRMED", "FALSIFIED"):
        cid = f"J-T-{status}"
        memory_mirror.record([_card(status, id=cid)], "2026-12-14")
        r = ledger.records(card_id=cid)[0]
        assert r["cause"] != verdict_ledger.CAUSE_JUDGEMENT


def test_causes_actually_fill_the_ledger(ledger):
    """回归到真实病灶：多条结案后，不该再出现大面积为空。"""
    for i, st in enumerate(["CONFIRMED", "FALSIFIED", "FALSIFIED"]):
        memory_mirror.record([_card(st, id=f"J-{i}")], "2026-12-14")
    rows = ledger.records()
    assert len(rows) == 3
    assert sum(1 for r in rows if not r.get("cause")) == 0


# ---------------------------------------------------------------- 读侧仍守住边界

def test_review_weights_still_ignores_auto_causes(ledger):
    """自动归因填上了 cause，但 review_weights 仍然只认 wrong_judgement。"""
    from kagent.strategy import review_weights

    memory_mirror.record([_card("FALSIFIED")], "2026-12-14")
    r = review_weights.analyze()
    causes = {str(x.get("cause") or "") for x in ledger.records()
              if x.get("kind") == "seal"}
    assert verdict_ledger.CAUSE_JUDGEMENT not in causes
    # 没有可调权样本时，权重建议必须是「不变」
    if r.get("can_apply") is False:
        assert r.get("changed") is False
