"""T+1 门控（t1.py）+ 数据脉冲（pulse.py）+ LLM 叙述限流（narrator）测试。

全部离线、纯函数：不触网、不读写真实 data/settings。
"""

from __future__ import annotations

import time

import pytest

from kagent.live.t1 import (
    EARLIER,
    NONE,
    TODAY,
    UNKNOWN,
    position_state,
    sell_gate,
)

AS_OF = "2026-11-30"


def H(code="300308", bought_at=None, **kw):
    h = {"code": code, "name": "中际旭创", "cost": 480.0, "shares": 100}
    if bought_at is not None:
        h["bought_at"] = bought_at
    h.update(kw)
    return h


def F(code="300308", date=AS_OF, side="buy"):
    return {"code": code, "date": date, "side": side, "price": 500.0, "shares": 100}


# --------------------------------------------------------------- position_state

def test_state_from_holdings_bought_at():
    assert position_state("300308", AS_OF, [H(bought_at=AS_OF)], [])["state"] == TODAY
    assert position_state("300308", AS_OF, [H(bought_at="2026-11-27")], [])["state"] == EARLIER
    p = position_state("300308", AS_OF, [H(bought_at="2026-11-27")], [])
    assert p["since"] == "2026-11-27" and p["sellable"] is True


def test_state_today_is_not_sellable():
    p = position_state("300308", AS_OF, [H(bought_at=AS_OF)], [])
    assert p["sellable"] is False and "T+1" in p["note"]


def test_state_falls_back_to_fills_when_no_bought_at():
    # 持仓没录日期，但今日有买入回单 → 当日建仓
    assert position_state("300308", AS_OF, [H()], [F(date=AS_OF)])["state"] == TODAY
    # 只有历史买入回单 → 按最近一笔推断为 T-1 建仓
    p = position_state("300308", AS_OF, [H()], [F(date="2026-11-27")])
    assert p["state"] == EARLIER and p["since"] == "2026-11-27" and p["source"] == "fills"
    # 什么日期线索都没有 → unknown（按可卖处理但提示补录）
    p = position_state("300308", AS_OF, [H()], [])
    assert p["state"] == UNKNOWN and p["sellable"] is None


def test_state_none_without_holdings():
    assert position_state("300308", AS_OF, [], [])["state"] == NONE
    # 只有今日买入回单（还没录持仓）→ 当日建仓 + 提示补录
    p = position_state("300308", AS_OF, [], [F(date=AS_OF)])
    assert p["state"] == TODAY and "补录" in p["note"]
    # 只有历史回单、无持仓 → 按未建仓处理（提示核对）
    p = position_state("300308", AS_OF, [], [F(date="2026-11-27")])
    assert p["state"] == NONE and "核对" in p["note"]


def test_state_bad_dates_are_tolerated():
    # 非法日期 → 视同未记录
    assert position_state("300308", AS_OF, [H(bought_at="11/27/2026")], [])["state"] == UNKNOWN
    # 建仓日期晚于交易日（录错）→ 保守按当日建仓
    assert position_state("300308", AS_OF, [H(bought_at="2026-12-01")], [])["state"] == TODAY
    # as_of 缺失/非法 → 不与回单比对，持仓无日期即 unknown
    assert position_state("300308", None, [H()], [F(date=AS_OF)])["state"] == UNKNOWN


# --------------------------------------------------------------- sell_gate

def test_gate_none_means_stop_opening():
    g = sell_gate("PLAN_STOP", position_state("300308", AS_OF, [], []))
    assert "停止建仓" in g["headline"]
    assert any("停止建仓" in a for a in g["advice"])


def test_gate_today_means_trapped():
    g = sell_gate("HOLDING_STOP", position_state("300308", AS_OF, [H(bought_at=AS_OF)], []))
    assert "被骗" in g["headline"] and "T+1" in g["headline"]
    assert g["sellable"] is False
    assert any("不补仓" in a for a in g["advice"])
    assert any("次日" in a for a in g["advice"])


def test_gate_earlier_means_sellable_and_t():
    g = sell_gate("HOLDING_MA20", position_state("300308", AS_OF, [H(bought_at="2026-11-27")], []))
    assert "可卖" in g["headline"]
    assert any("做 T" in a and "1/3" in a for a in g["advice"])
    # 止损类信号 → 直接离场话术，不给做 T 建议
    g2 = sell_gate("HOLDING_STOP", position_state("300308", AS_OF, [H(bought_at="2026-11-27")], []))
    assert any("直接离场" in a for a in g2["advice"])


def test_gate_unknown_asks_for_date():
    g = sell_gate("HOLDING_STOP", position_state("300308", AS_OF, [H()], []))
    assert "未记录" in g["headline"]
    assert any("bought_at" in a for a in g["advice"])


# --------------------------------------------------------------- pulse

def test_poll_interval_by_phase():
    from datetime import datetime

    from kagent.live.pulse import LUNCH_POLL_S, PHASE_POLL_S, poll_interval

    morning = datetime(2026, 11, 30, 10, 0)   # 显式非午休时间，避免依赖运行时刻
    assert poll_interval("AUCTION", morning) == 20
    assert poll_interval("OPEN_VERIFY", morning) == 30
    assert poll_interval("INTRADAY_MONITOR", morning) == 30
    assert poll_interval("IDLE", morning) == 600
    assert poll_interval("NO_SUCH_PHASE", morning) == 60  # 未知时段回退
    # 午休降频（D7-30）：时刻优先于阶段，任何 phase 都按 LUNCH_POLL_S
    noon = datetime(2026, 11, 30, 12, 0)
    assert poll_interval("INTRADAY_MONITOR", noon) == LUNCH_POLL_S
    assert poll_interval("NO_SUCH_PHASE", noon) == LUNCH_POLL_S
    assert len(PHASE_POLL_S) >= 5
    # 竞价/开盘验证必须比盘中更快（实时监控的核心窗口）
    assert PHASE_POLL_S["AUCTION"] < PHASE_POLL_S["INTRADAY_MONITOR"]
    assert PHASE_POLL_S["IDLE"] > PHASE_POLL_S["T_WINDOW"]


# --------------------------------------------------------------- LLM 限流

class FakeProvider:
    """记录调用次数的假 provider（name != offline → narrator.enabled() 为 True）。"""

    name = "fake"
    model = "fake-model"

    def __init__(self, fail: bool = False):
        self.calls = 0
        self.fail = fail

    def complete(self, messages, temperature=0.0, max_tokens=0, json_mode=False):
        self.calls += 1
        if self.fail:
            from kagent.llm.providers import ProviderError
            raise ProviderError("boom")
        raise AssertionError("测试里不应走到成功分支（输出无法通过校验）")


def _narrator(provider):
    from kagent.live.narrator import JudgementNarrator
    return JudgementNarrator(provider=provider)


def _snap_cards():
    from tests.test_live_v2 import make_snapshot
    from kagent.live.judgements import build_judgements
    snap = make_snapshot()
    return snap, build_judgements(snap)


def test_narrator_min_interval_waits_instead_of_blocking(monkeypatch):
    """D7-16：最小间隔改为**等待式**——不足间隔时排队等待后真正调用。

    旧行为是直接拒绝（reason=rate_limited），但盘中行情每几分钟换个缓存 key，
    新 key 每次都撞上「还有 N 秒」，表现为永远 pending、永远走模板。
    现在改为等待：间隔到时真的发出调用（这里把间隔压到 0.1s 以免真等）。
    """
    from kagent.config import settings

    monkeypatch.setattr(settings, "llm_narrator_min_interval_s", 0.1, raising=False)
    provider = FakeProvider(fail=True)
    n = _narrator(provider)
    snap, cards = _snap_cards()
    r1 = n.enrich(snap, cards)          # 第一次：放行（provider 报错 → ok=False）
    assert r1["ok"] is False and provider.calls == 1
    assert "provider_error" in r1["meta"]["reason"]

    # 第二次：等够间隔后**真正调用**（calls 增加到 2），而不是被拒绝
    snap2 = {**snap, "as_of": "2026-11-28"}
    r2 = n.enrich(snap2, cards)
    assert provider.calls == 2
    assert not str(r2["meta"].get("reason", "")).startswith("rate_limited")


def test_narrator_daily_budget_still_hard_blocks(monkeypatch):
    """日预算是硬上限：耗尽后必须拒绝（这是唯一真正的限流拒绝）。"""
    from kagent.config import settings

    monkeypatch.setattr(settings, "llm_narrator_daily_budget", 1, raising=False)
    monkeypatch.setattr(settings, "llm_narrator_min_interval_s", 0, raising=False)
    provider = FakeProvider(fail=True)
    n = _narrator(provider)
    snap, cards = _snap_cards()
    n.enrich(snap, cards)
    r2 = n.enrich({**snap, "as_of": "2026-11-28"}, cards)
    assert r2["ok"] is False
    assert "daily_budget" in r2["meta"]["reason"]


def test_narrator_daily_budget(monkeypatch):
    from kagent.config import settings
    monkeypatch.setattr(settings, "llm_narrator_daily_budget", 2, raising=False)
    monkeypatch.setattr(settings, "llm_narrator_min_interval_s", 0, raising=False)
    provider = FakeProvider(fail=True)
    n = _narrator(provider)
    snap, cards = _snap_cards()
    for i in range(3):
        r = n.enrich({**snap, "as_of": f"2026-11-2{i}"}, cards)
        assert r["ok"] is False
    assert provider.calls == 2          # 第 3 次被日预算挡住
    st = n.llm_state()
    assert st["calls_today"] == 2 and st["daily_budget"] == 2


def test_narrator_state_shape():
    n = _narrator(FakeProvider())
    st = n.llm_state()
    assert {"calls_today", "daily_budget", "min_interval_s",
            "next_allowed_in_s", "cache_entries"} <= set(st)
