"""D16-04：每张判断卡都带一句直白的“所以”（takeaway）。

展示层不再靠 stance 猜“所以”；缺字段的旧数据仍由前端 tendency 映射兜底。
"""

from __future__ import annotations

import pytest

from kagent.live.judgements import build_judgements
from tests.test_live_v2 import make_snapshot


def _by_seq(cards):
    return {c["seq"]: c for c in cards}


def _selloff_snapshot():
    snap = make_snapshot()
    idx = {x["code"]: x for x in snap["indexes"]}
    idx["000688"]["chg"] = -4.17
    idx["399006"]["chg"] = -3.16
    idx["000852"]["chg"] = -2.40
    idx["000016"]["chg"] = 0.30
    snap["size_bias"].update({"spread": -2.40, "small": -2.40, "large": 0.30})
    snap["liquidity"].update({"ratio": 0.59, "state": "CONTRACTING"})
    snap["daily"][-1].update(
        {"tech_strength": -3.77, "amt_ratio": 0.59, "kc_chg": -4.17,
         "cyb_chg": -3.16, "spread": -2.40}
    )
    return snap


def test_every_card_has_short_takeaway():
    cards = build_judgements(make_snapshot())
    assert len(cards) == 5
    for c in cards:
        t = c.get("takeaway")
        assert isinstance(t, str) and t.strip(), f"J{c['seq']} 缺 takeaway"
        assert 4 <= len(t) <= 24, f"J{c['seq']} takeaway 过长：{t!r}"
        assert "所以" not in t, "行内已有『所以』标签，字段本身不要再带"


def test_default_branches_have_specific_takeaways():
    """默认快照：主线抱团 / 情绪过热 / 放量 / 小盘占优 / 轮动成立。"""
    c = _by_seq(build_judgements(make_snapshot()))
    assert c[1]["stance"] == "ATTACK"
    assert "可关注" in c[1]["takeaway"] and "不追高" in c[1]["takeaway"]
    assert c[2]["stance"] == "DEFEND"
    assert "不追高" in c[2]["takeaway"] and "10:00" in c[2]["takeaway"]
    assert c[3]["stance"] == "ATTACK"
    assert "放量" in c[3]["takeaway"] and "不追高" in c[3]["takeaway"]
    assert c[4]["takeaway"] == "风格偏题材；不追权重，盯小盘主线。"
    assert "轮动" in c[5]["takeaway"] and "等确认" in c[5]["takeaway"]


def test_selloff_branches_are_plain_and_consistent():
    """杀跌快照：J1 转弱、J2 退潮、J3 缩量、J4 权重抗跌，各自说清‘所以’。"""
    c = _by_seq(build_judgements(_selloff_snapshot()))
    assert c[1]["stance"] == "DEFEND"
    assert "不买" in c[1]["takeaway"] and "不追" in c[1]["takeaway"]
    assert c[2]["stance"] == "DEFEND"
    assert "不追" in c[2]["takeaway"] and "10:00" in c[2]["takeaway"]
    assert c[3]["stance"] == "DEFEND"
    assert "缩量" in c[3]["takeaway"] and "突破" in c[3]["takeaway"]
    assert c[4]["takeaway"] == "风格偏防守；不追小盘题材。"


def test_takeaway_is_not_a_probability_or_execution_instruction():
    """只是把已有 claim 翻译成动作含义：不写概率、不新增价格/仓位指令。"""
    for cards in (build_judgements(make_snapshot()), build_judgements(_selloff_snapshot())):
        for c in cards:
            t = c["takeaway"]
            assert "%" not in t and "胜率" not in t and "概率" not in t
            assert not any(x in t for x in ("买入", "卖出", "加仓", "止损"))


@pytest.mark.parametrize("seq", [1, 2, 3, 4, 5])
def test_takeaway_has_no_leading_trailing_space(seq):
    card = _by_seq(build_judgements(make_snapshot()))[seq]
    assert card["takeaway"] == card["takeaway"].strip()
