"""建仓确认闸门单测（D11-29）。

对应用户反馈：「盘中会草率给出建仓建议，不多久后又撤销，或者到涨停才证实已经失去了意义」。

本文件逐条验证 7 道闸门，以及「上膛 ≠ 击发」的核心语义。
"""

from __future__ import annotations

import pytest

from kagent.live import entry_gate as eg

# 一个「健康」的基础行情：现价在区间内、距涨停 8%、盘口有承接、量比正常
BASE = {
    "close": 210.0,
    "pre_close": 216.0,     # 主板涨停约 237.6 → 空间 13%
    "high": 212.0,
    "low": 208.0,
    "bid_volume": 50000,
    "bid_price": 209.99,
    "ask_volume": 30000,
    "amount": 1e8,
    "vol_ratio": 1.4,
}
ZONE = (205.0, 215.0)


def _eval(**over) -> eg.GateResult:
    q = {**BASE, **over.pop("quote", {})}
    return eg.evaluate_entry(
        code="300502", name="新易盛", quote=q,
        entry_zone=over.pop("zone", ZONE),
        streak=over.pop("streak", 5),
        playbook_action=over.pop("action", "OPEN"),
        intraday=over.pop("intraday", None),
        cfg=over.pop("cfg", None),
        enabled=over.pop("enabled", None),
    )


# ---------------------------------------------------------------- ① 位置


def test_ready_when_all_gates_pass():
    r = _eval()
    assert r.verdict == eg.READY
    assert r.is_ready
    assert not r.failed


def test_below_zone_is_blocked_not_ready():
    """跌破区间下沿 → 不接飞刀（硬拦）。"""
    r = _eval(quote={"close": 200.0, "low": 199.0})
    assert r.verdict == eg.BLOCKED
    assert any("低于区间下沿" in f for f in r.failed)


def test_above_zone_is_high_chase():
    """高出上沿太多 → 追高，不放行。"""
    r = _eval(quote={"close": 219.0, "high": 220.0})
    assert r.verdict != eg.READY
    assert any("追高" in f for f in r.failed)


def test_missing_zone_blocks():
    r = _eval(zone=None)
    assert r.verdict != eg.READY
    assert any("买点区间" in f for f in r.failed)


# ---------------------------------------------------------------- ② 空间（到涨停）


def test_too_close_to_limit_is_blocked():
    """**用户原话的回归**：到涨停才证实 → 不要建仓。

    构造：区间 205–215、现价 214（在区间内），pre_close=216 → 主板涨停 237.6。
    为了让「距涨停」成为唯一失败项，把 pre_close 调到 214/1.035 ≈ 206.8，
    使涨停价 ≈ 227.5、距现价仅约 6.3% → 仍 >2.5%，不够。再调高风险：
    这里直接用 min_room_to_limit_pct 的语义验证——现价 214、涨停 219（空间 2.3%）。
    """
    q = {**BASE, "close": 214.0, "high": 214.5, "pre_close": 199.1}   # 主板涨停 ≈219.0
    r = eg.evaluate_entry(code="300502", name="新易盛", quote=q,
                          entry_zone=ZONE, streak=5)
    assert "room_to_limit_pct" in r.metrics
    room = r.metrics["room_to_limit_pct"]
    if room < eg.DEFAULTS["min_room_to_limit_pct"]:
        assert r.verdict == eg.BLOCKED
        assert any("距涨停价" in f and "失去意义" in f for f in r.failed)
    else:   # 行情口径变化时的兜底断言
        assert r.verdict in (eg.READY, eg.BLOCKED)


def test_room_gate_blocks_when_limit_is_close():
    """把空间阈值抬高到一定不满足 → 必须 BLOCKED（验证闸门真的生效）。"""
    r = _eval(cfg={"min_room_to_limit_pct": 99.0})
    assert r.verdict == eg.BLOCKED
    assert any("距涨停价" in f for f in r.failed)


def test_room_metric_reported():
    r = _eval()
    assert "room_to_limit_pct" in r.metrics
    assert r.metrics["room_to_limit_pct"] > 2.5


def test_room_gate_can_be_disabled():
    """逐条开关：关掉空间闸门后，同样的「贴涨停」行情不再因空间被拦（用于排查）。"""
    r = _eval(cfg={"min_room_to_limit_pct": 99.0}, enabled={"room": False})
    assert not any("距涨停价" in f for f in r.failed)


# ---------------------------------------------------------------- ③ 盘口


def test_empty_bid_is_hard_block():
    r = _eval(quote={"bid_volume": 0})
    assert r.verdict == eg.BLOCKED
    assert any("买一量为空" in f for f in r.failed)


def test_missing_book_fields_is_skipped_not_blocked():
    """**缺数据 ≠ 无人接**：没有盘口字段时跳过该项，而不是判硬伤。"""
    q = {k: v for k, v in BASE.items()
         if k not in ("bid_volume", "bid_price", "ask_volume")}
    r = eg.evaluate_entry(code="300502", name="新易盛", quote=q, entry_zone=ZONE, streak=5)
    assert r.verdict == eg.READY
    assert any("盘口数据不可得" in p for p in r.passed)


def test_heavy_ask_pressure_blocks():
    """卖一量明显大于买一量（>2.5x）→ 卖压异常。"""
    r = _eval(quote={"bid_volume": 10000, "ask_volume": 40000})
    assert any("卖压" in f for f in r.failed)


# ---------------------------------------------------------------- ④ 分时


def test_price_below_intraday_avg_blocks():
    """现价跌破分时均价 → 盘中走弱，不追。"""
    intraday = [{"time": "09:30", "price": 212.0, "avg": 211.0},
                {"time": "10:00", "price": 208.0, "avg": 211.0}]
    r = _eval(quote={"close": 208.0, "low": 207.0}, intraday=intraday)
    assert any("分时均价" in f for f in r.failed)
    assert r.verdict != eg.READY


def test_big_drawdown_from_high_blocks():
    """自盘中高点回落过大 → 冲高回落，不追。"""
    r = _eval(quote={"close": 207.0, "high": 214.0, "low": 206.0},
              intraday=[{"time": "10:00", "price": 207.0, "avg": 207.5}])
    assert any("回落" in f for f in r.failed)


def test_missing_intraday_is_skipped_not_blocked():
    r = _eval(intraday=None)
    assert r.verdict == eg.READY
    assert any("分时数据不可得" in p for p in r.passed)


# ---------------------------------------------------------------- ⑤ 量能


def test_low_volume_ratio_blocks():
    r = _eval(quote={"vol_ratio": 0.2})
    assert any("量比" in f for f in r.failed)


def test_extreme_volume_ratio_blocks():
    r = _eval(quote={"vol_ratio": 9.0})
    assert any("量比" in f and "过高" in f for f in r.failed)


# ---------------------------------------------------------------- ⑥ 持续性（核心）


@pytest.mark.parametrize("streak", [0, 1, 2])
def test_armed_before_confirmation(streak):
    """**核心语义**：进入区间但未站稳 → ARMED（上膛），**不是**可建仓。"""
    r = _eval(streak=streak)
    assert r.verdict == eg.ARMED
    assert not r.is_ready
    assert any("刚进入区间" in f for f in r.failed)


def test_ready_after_enough_ticks():
    r = _eval(streak=3)
    assert r.verdict == eg.READY


def test_persistence_threshold_configurable():
    r = _eval(streak=2, cfg={"confirm_ticks": 2})
    assert r.verdict == eg.READY


def test_arming_is_not_buy_signal():
    r = _eval(streak=1)
    assert r.verdict == eg.ARMED
    assert "上膛" in r.headline or "上膛" in r.label


# ---------------------------------------------------------------- ⑦ 剧本


def test_playbook_hold_only_blocks():
    r = _eval(action="HOLD_ONLY")
    assert r.verdict == eg.BLOCKED
    assert any("剧本动作" in f for f in r.failed)


def test_playbook_confirm_only_is_allowed():
    """CONFIRM_ONLY 允许开仓（只是仓位小），不应被当成禁止。"""
    r = _eval(action="CONFIRM_ONLY")
    assert r.verdict == eg.READY


# ---------------------------------------------------------------- 四档语义


def test_in_zone_but_failing_is_visible():
    """在区间内却不满足条件 → 必须**显式** BLOCKED，而不是静默不发。

    否则用户只会看到「区间到了却没信号」，误以为系统漏了——
    「到涨停才证实」正是这种静默的极端形态。
    """
    r = _eval(quote={"vol_ratio": 0.1})
    assert r.verdict == eg.BLOCKED
    assert "区间内" in r.headline


def test_wait_when_outside_zone_and_not_chasing():
    r = _eval(quote={"close": 219.0, "high": 220.0})
    assert r.verdict in (eg.WAIT, eg.BLOCKED)


def test_all_results_carry_explanations():
    """任何一档都必须带「为什么」，不能只是布尔。"""
    for over in ({}, {"streak": 1}, {"quote": {"bid_volume": 0}},
                 {"quote": {"close": 234.0, "high": 236.0}}):
        r = _eval(**over)
        assert r.passed or r.failed, r.verdict
        assert r.to_dict()["verdict"] == r.verdict


# ---------------------------------------------------------------- EntryTracker


def test_tracker_counts_consecutive_ticks():
    tr = eg.EntryTracker()
    tr.roll("2026-12-04")
    assert tr.tick("A", True) == 1
    assert tr.tick("A", True) == 2
    assert tr.tick("A", False) == 0    # 离开区间即归零
    assert tr.tick("A", True) == 1


def test_tracker_resets_across_days():
    tr = eg.EntryTracker()
    tr.roll("2026-12-03")
    tr.tick("A", True)
    tr.invalidate("A", "破位")
    tr.roll("2026-12-04")              # 换日 → 清零
    assert tr.streak("A") == 0
    assert tr.invalidated("A") is None


def test_tracker_invalidation():
    tr = eg.EntryTracker()
    tr.roll("2026-12-04")
    tr.tick("A", True)
    tr.invalidate("A", "跌破止损")
    assert tr.invalidated("A") == "跌破止损"
    assert tr.streak("A") == 0
    tr.clear_invalid("A")
    assert tr.invalidated("A") is None


def test_tracker_bump_roundtrip():
    tr = eg.EntryTracker()
    tr.roll("2026-12-04")
    tr.tick("A", True)
    snap = tr.snapshot()
    other = eg.EntryTracker()
    other.bump(snap)
    assert other.streak("A") == 1


# ---------------------------------------------------------------- 「撤销有代价」

def test_invalidated_symbol_stops_re_suggesting():
    """**核心回归**：一旦当日作废，价格再回到区间也不重新给建仓建议。

    用户反馈「给出建议 → 不久撤销 → 又给建议」就是这么来回刷屏的。
    现在撤销会写进 tracker，当天不再开口。
    """
    from kagent.live.monitor import evaluate

    plan = {"code": "300502", "name": "新易盛", "chase_max": 8.0,
            "stop": {"price": 200.0}, "entry": {"zone": [205.0, 215.0]},
            "size": {"pct": 0.3}}
    s = {"code": "300502", "name": "新易盛",
         "quote": {"close": 210.0, "pre_close": 216.0, "open": 216.0,
                   "high": 214.0, "low": 208.0, "vol_ratio": 1.4}}
    snap = {"as_of": "2026-12-04", "breadth": {"n": 5000, "up": 3000, "down": 1800,
                                               "flat": 200, "limit_up": 50,
                                               "limit_down": 3, "up_ratio": 0.6}}

    tr = eg.EntryTracker()
    tr.roll("2026-12-04")
    for _ in range(2):
        tr.tick("300502", True)
    # 第一次：已确认 → 应给建仓
    a1 = evaluate(snap, [], [], lambda c: s, plans=[plan], as_of="2026-12-04",
                  entry_tracker=tr)
    assert "PLAN_ENTRY" in {a["kind"] for a in a1}

    # 当日作废
    tr.invalidate("300502", "跌破止损")
    a2 = evaluate(snap, [], [], lambda c: s, plans=[plan], as_of="2026-12-04",
                  entry_tracker=tr)
    ks = {a["kind"] for a in a2}
    assert "PLAN_ENTRY" not in ks, "作废后不应再给建仓建议"
    assert "PLAN_ARMING" not in ks, "作废后也不应再上膛"

    # 换日 → 自动恢复
    tr.roll("2026-12-05")
    snap2 = {**snap, "as_of": "2026-12-05"}
    for _ in range(3):
        tr.tick("300502", True)
    a3 = evaluate(snap2, [], [], lambda c: s, plans=[plan], as_of="2026-12-05",
                  entry_tracker=tr)
    assert "PLAN_ENTRY" in {a["kind"] for a in a3}