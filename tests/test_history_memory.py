"""历史记忆与胜率闭环测试（本轮流量的核心可回归点）。

覆盖：
1. ``history_stats``：FIFO 配对、部分成交、胜率/盈亏比、样本不足降级；
2. ``ledger``：冻结幂等、计划按买点成交假设回放（成交/未成交/不可执行/行情不足）、
   判断卡按方向判输赢；
3. ``memory.history``：单日档案拼装、统计口径、凯利输入「账本 > 回单 > 先验」；
4. ``live.archive``：每日快照落盘（同日幂等）+ 指数反推补建；
5. API：/history、/history/{date}、/history-stats、/trade-types 契约。

全部离线：日 K 用注入的假数据，文件路径用 tmp_path。
"""

from __future__ import annotations

import pytest

from kagent.strategy import history_data as hd
from kagent.strategy import history_stats, ledger

# ---------------------------------------------------------------- 假日 K

def make_bars(dates: list[str], closes: list[float], *, opens=None, lows=None) -> list[dict]:
    """构造升序日 K：``{d,o,h,l,c,v}``。"""
    bars = []
    for i, (d, c) in enumerate(zip(dates, closes)):
        o = opens[i] if opens else c
        low = lows[i] if lows else min(o, c) * 0.99
        bars.append({"d": d, "o": o, "h": max(o, c) * 1.01, "l": low, "c": c, "v": 1e6})
    return bars


DATES = ["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
         "2026-11-23", "2026-11-24"]

# 显式开盘/最低，避免 make_bars 默认 o=c 让「低点」跟着收盘价走
PLAIN_BARS = make_bars(
    DATES, [10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0],
    opens=[10.0, 10.3, 10.6, 11.1, 11.6, 12.1, 12.6],
    lows=[9.9, 10.2, 10.5, 11.0, 11.5, 12.0, 12.5],
)


# ---------------------------------------------------------------- 1. FIFO 成交统计

def test_pair_fifo_partial_fills_split_lots():
    fills = [
        {"date": "2026-11-20", "code": "A", "side": "buy", "price": 10, "shares": 100},
        {"date": "2026-11-21", "code": "A", "side": "buy", "price": 12, "shares": 100},
        {"date": "2026-11-24", "code": "A", "side": "sell", "price": 11, "shares": 150},
    ]
    trades, open_buys = history_stats.pair_fifo(fills)
    assert len(trades) == 2
    assert trades[0].shares == 100 and trades[0].ret_pct == pytest.approx(10.0)
    assert trades[1].shares == 50 and trades[1].ret_pct == pytest.approx(-8.333, abs=1e-2)
    assert open_buys == 1          # 第二笔还剩 50 股未平


def test_trade_stats_win_rate_and_payoff():
    fills = [
        {"date": "d1", "code": "A", "side": "buy", "price": 10, "shares": 100},
        {"date": "d2", "code": "A", "side": "sell", "price": 12, "shares": 100},   # +20%
        {"date": "d1", "code": "B", "side": "buy", "price": 10, "shares": 100},
        {"date": "d2", "code": "B", "side": "sell", "price": 9, "shares": 100},    # −10%
    ]
    st = history_stats.trade_stats(fills, min_paired=2)
    assert st.paired == 2 and st.wins == 1 and st.losses == 1
    assert st.win_rate == pytest.approx(0.5)
    assert st.avg_win_pct == pytest.approx(20.0)
    assert st.avg_loss_pct == pytest.approx(-10.0)
    assert st.payoff_b == pytest.approx(2.0)
    assert st.suff is True


def test_trade_stats_insufficient_samples_flag():
    fills = [{"date": "d1", "code": "A", "side": "buy", "price": 10, "shares": 100},
             {"date": "d2", "code": "A", "side": "sell", "price": 11, "shares": 100}]
    st = history_stats.trade_stats(fills)          # 默认 min_paired=10
    assert st.paired == 1 and st.suff is False


def test_kelly_inputs_fall_back_to_prior():
    kin = history_stats.kelly_inputs([])
    assert kin["win_rate"] is None and kin["samples"] == 0 and kin["b"] == history_stats.PRIOR_B


def test_kelly_inputs_uses_payoff_when_enough():
    fills = []
    for i in range(6):
        fills.append({"date": f"d{i}", "code": f"W{i}", "side": "buy", "price": 10, "shares": 100})
        fills.append({"date": f"d{i}x", "code": f"W{i}", "side": "sell", "price": 12, "shares": 100})
        fills.append({"date": f"e{i}", "code": f"L{i}", "side": "buy", "price": 10, "shares": 100})
        fills.append({"date": f"e{i}x", "code": f"L{i}", "side": "sell", "price": 9, "shares": 100})
    kin = history_stats.kelly_inputs(fills)
    assert kin["samples"] == 12
    assert kin["win_rate"] == pytest.approx(0.5)
    assert kin["b"] == pytest.approx(2.0)


# ---------------------------------------------------------------- 2. 账本

def test_ledger_freeze_is_idempotent(tmp_path):
    p = tmp_path / "ledger.jsonl"
    cards = [{"id": "J-1", "title": "t", "stance": "ATTACK", "confidence": 0.7, "status": "SUSPENDED"}]
    plans = [{"code": "300001", "name": "A", "entry": {"zone": [9.8, 10.2]},
              "stop": {"price": 9.0}, "target": {"t1": 10.8},
              "actionability": {"tradable": True, "level": "TRADABLE"},
              "kelly": {"pct": 0.1}}]
    n1 = ledger.freeze(as_of="2026-11-25", cards=cards, plans=plans, path=p)
    n2 = ledger.freeze(as_of="2026-11-25", cards=cards, plans=plans, path=p)
    assert n1 == 2 and n2 == 0
    rows = ledger.read(p)
    assert {r["kind"] for r in rows} == {"card", "plan"}


def test_resolve_plan_filled_and_returns():
    """T+1 开盘落在区间内 → 以开盘价成交，T+1/T+3 收益按成交价算。"""
    bars = PLAIN_BARS
    row = {"as_of": "2026-11-20", "kind": "plan", "ref_id": "300001:2026-11-20",
           "code": "300001", "tradable": True, "zone": [10.0, 12.5], "exec_level": "TRADABLE"}
    o = ledger.resolve_plan(row, bars)
    assert o.status == "filled"
    # T+1（11-23）开盘 12.1，落在 [10.0, 12.5] → 成交价 = 开盘 12.1
    assert o.entry_price == pytest.approx(12.1)
    assert o.returns[1] == pytest.approx(round((12.5 / 12.1 - 1) * 100, 3))
    assert o.win is True
    assert 3 not in o.returns        # T+3 数据不足 → 不输出（不是输出 None）
    # 序列化后 key 才转成字符串
    assert o.to_dict()["returns"]["1"] == pytest.approx(o.returns[1])


def test_resolve_plan_fills_at_zone_ceiling_when_gapped_up():
    """T+1 高开越过上沿、盘中回落触及上沿 → 成交价取上沿（不是开盘价）。"""
    bars = make_bars(DATES, [10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0],
                     opens=[10.0, 10.3, 10.6, 11.1, 11.6, 12.1, 12.6],
                     lows=[10.0, 10.2, 10.4, 11.0, 11.4, 11.9, 11.8])
    row = {"as_of": "2026-11-20", "kind": "plan", "ref_id": "x", "code": "300001",
           "tradable": True, "zone": [10.0, 11.95]}
    o = ledger.resolve_plan(row, bars)
    assert o.status == "filled"
    assert o.entry_price == pytest.approx(11.95)   # min(开盘 12.1, 上沿 11.95)


def test_resolve_plan_not_filled_when_price_never_touches_zone():
    bars = make_bars(DATES, [10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0],
                     lows=[9.9, 10.4, 10.9, 11.4, 11.9, 12.4, 12.9])
    row = {"as_of": "2026-11-20", "kind": "plan", "ref_id": "x", "code": "300001",
           "tradable": True, "zone": [9.7, 9.9]}
    o = ledger.resolve_plan(row, bars)
    assert o.status == "not_filled" and o.win is None
    assert "未成交" in o.note


def test_resolve_plan_skips_untradable():
    """封死涨停的计划不参与统计——否则会把「买不到的票」算成盈亏。"""
    row = {"as_of": "2026-11-20", "kind": "plan", "ref_id": "x", "code": "300001",
           "tradable": False, "zone": [9.7, 9.9], "exec_level": "SEALED"}
    o = ledger.resolve_plan(row, make_bars(DATES, [10.0] * 7))
    assert o.status == "skipped"
    assert "SEALED" in o.note or "封死" in o.note


def test_resolve_plan_pending_without_enough_bars():
    row = {"as_of": "2026-11-20", "kind": "plan", "ref_id": "x", "code": "300001",
           "tradable": True, "zone": [9.7, 9.9]}
    o = ledger.resolve_plan(row, make_bars(DATES[:5], [10.0] * 5))   # 没有 T+1
    assert o.status == "pending"
    assert "T+1" in o.note


def test_resolve_card_direction_win():
    # as_of=11-20 收 12.0，T+1（11-23）收 12.5 → +4.17%
    bars = PLAIN_BARS
    attack = {"as_of": "2026-11-20", "kind": "card", "ref_id": "J-1",
              "codes": ["300001"], "stance": "ATTACK"}
    o = ledger.resolve_card(attack, {"300001": bars})
    assert o.status == "done" and o.win is True
    assert o.returns[1] == pytest.approx(round((12.5 / 12.0 - 1) * 100, 3))

    defend = {**attack, "stance": "DEFEND"}
    assert ledger.resolve_card(defend, {"300001": bars}).win is False

    observe = {**attack, "stance": "OBSERVE"}
    assert ledger.resolve_card(observe, {"300001": bars}).win is None   # 观望不预测方向


def test_resolve_card_without_codes_is_skipped():
    o = ledger.resolve_card({"as_of": "2026-11-20", "ref_id": "J-9", "codes": [], "stance": "ATTACK"}, {})
    assert o.status == "skipped"


# ---------------------------------------------------------------- 3. 历史档案

@pytest.fixture
def fake_bars(monkeypatch):
    """把 ``history_data.bars`` 指向假数据，避免任何网络请求。"""
    data = {
        "300001": make_bars(DATES, [10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0]),
        "300002": make_bars(DATES, [20.0, 19.5, 19.0, 18.5, 18.0, 17.5, 17.0]),
    }
    monkeypatch.setattr(hd, "bars", lambda code, client=None, **kw: data.get(code, []))
    return data


def test_history_archive_merges_sources(fake_bars):
    from kagent.memory import history as mh

    snap = {
        "as_of": "2026-11-20", "source": "opentdx", "quality": "ok",
        "breadth": {"n": 5000, "up": 3000, "down": 2000, "up_ratio": 0.6,
                    "limit_up": 80, "limit_down": 3},
        "liquidity": {"amount_yi": 15000, "ratio": 1.1, "state": "NEUTRAL"},
        "size_bias": {"spread": 1.2, "state": "SMALL_HOT"},
        "structure": {"type": "混沌"},
        "indexes": [{"code": "000001", "chg": 0.8}, {"code": "399006", "chg": 1.5}],
        "hot_concepts": [{"name": "芯片"}],
        "limit_up_premium": {"avg_open": 1.2},
    }
    ledger_rows = [
        {"as_of": "2026-11-20", "kind": "playbook", "regime": "ROTATION",
         "gate": "CONFIRM_ONLY", "action": "CONFIRM_ONLY", "max_total": 0.2, "blocked_n": 1},
        {"as_of": "2026-11-20", "kind": "plan", "ref_id": "300001:2026-11-20", "code": "300001",
         "name": "A", "zone": [10.0, 12.5], "stop": 9.0, "target1": 13.5,
         "tradable": True, "exec_level": "TRADABLE"},
    ]
    history_rows = [{"as_of": "2026-11-20", "card_id": "J-1", "theme": "主线方向",
                     "title": "t", "stance": "ATTACK", "confidence": 0.7, "status": "CONFIRMED"}]
    arc = mh.build_archive("2026-11-20", client=None, snapshots={"2026-11-20": snap},
                           cards_by_date={}, fills=[], ledger_rows=ledger_rows,
                           history=history_rows)
    d = arc.to_dict()
    assert d["market"]["structure"] == "混沌"
    assert d["strategy"]["regime"] == "ROTATION"
    assert d["judgements"][0]["id"] == "J-1"
    assert d["plans"][0]["code"] == "300001"
    fills = [o for o in d["outcomes"] if o["kind"] == "plan"]
    assert fills and fills[0]["status"] == "filled"


def test_history_stats_kelly_inputs_priority(fake_bars):
    """账本样本足够 → 用账本；否则用回单；都没有 → 先验。"""
    from kagent.memory import history as mh

    rows = []
    for i in range(12):
        rows.append({"as_of": "2026-11-20", "kind": "plan",
                     "ref_id": f"300001:{i}", "code": "300001",
                     "zone": [10.0, 12.5], "tradable": True, "exec_level": "TRADABLE"})
    st = mh.stats(fills=[], ledger_rows=rows, client=None, history=[])
    assert st["strategy"]["filled"] == 12
    assert st["strategy"]["sufficient"] is True
    assert st["kelly_inputs"]["chosen"] == "ledger"

    st2 = mh.stats(fills=[], ledger_rows=[], client=None, history=[])
    assert st2["kelly_inputs"]["chosen"] == "prior"


def test_history_themes_calibration(fake_bars):
    from kagent.memory import history as mh

    hist = [
        {"as_of": "d1", "theme": "主线方向", "confidence": 0.8, "status": "FALSIFIED"},
        {"as_of": "d2", "theme": "主线方向", "confidence": 0.8, "status": "FALSIFIED"},
        {"as_of": "d3", "theme": "主线方向", "confidence": 0.8, "status": "CONFIRMED"},
    ]
    st = mh.stats(fills=[], ledger_rows=[], client=None, history=hist)
    theme = next(t for t in st["themes"] if t["theme"] == "主线方向")
    assert theme["decided"] == 3
    assert theme["confirmed_rate"] == pytest.approx(0.333)
    assert theme["calibration"] == pytest.approx(round(1 / 3 - 0.8, 3))   # 负 = 过度自信


def test_history_themes_use_unique_eod_cards_not_trail_rows(fake_bars):
    """同一张卡的 trail/重复 eod 不能把主题确认率撑成 99.7%。"""
    from kagent.memory import history as mh

    hist = [
        {"as_of": "2026-12-21", "card_id": "J-1", "theme": "板块轮动",
         "confidence": 0.9, "status": "CONFIRMED", "mode": "eod"},
        {"as_of": "2026-12-21", "card_id": "J-1", "theme": "板块轮动",
         "confidence": 0.9, "status": "CONFIRMED", "mode": "eod"},
        {"as_of": "2026-12-21", "card_id": "J-1", "theme": "板块轮动",
         "confidence": 0.5, "status": "FALSIFIED", "mode": "trail"},
        {"as_of": "2026-12-22", "card_id": "J-2", "theme": "板块轮动",
         "confidence": 0.4, "status": "FALSIFIED", "mode": "eod"},
    ]
    st = mh.stats(fills=[], ledger_rows=[], client=None, history=hist)
    theme = next(t for t in st["themes"] if t["theme"] == "板块轮动")
    assert theme["total"] == 2 and theme["decided"] == 2
    assert theme["confirmed"] == 1 and theme["falsified"] == 1
    assert theme["confirmed_rate"] == pytest.approx(0.5)
    assert "unique_daily_cards" in st["themes_basis"]


def test_history_overlay_rebuilt_close_values(monkeypatch):
    """历史页要拿重建收盘值，不能显示 08:53 的 0 涨停/184 亿成交。"""
    from kagent.live import actuals_rebuild
    from kagent.live import api as live_api
    from kagent.memory.history import market_from_snapshot

    snaps = {"2026-12-04": {
        "as_of": "2026-12-04", "saved_at": "2026-12-04T09:28:30",
        "breadth": {"limit_up": 13, "up_ratio": 0.5302, "n": 5449, "up": 2889},
        "liquidity": {"amount_yi": 184.9, "ratio": 0.14, "state": "CONTRACTING"},
        "structure": {"type": "混沌"},
    }}
    rebuilt = {"2026-12-04": {
        "limit_up": 38, "up_ratio": 0.33, "n": 5578, "up": 1840,
        "amount_yi": 20400.9, "source": "history_kline_rebuilt",
        "built_at": "2026-12-15T19:32:01",
    }}
    monkeypatch.setattr(actuals_rebuild, "load", lambda: rebuilt)
    assert live_api._overlay_rebuilt_market(snaps) == 1
    s = snaps["2026-12-04"]
    assert s["breadth"]["limit_up"] == 38 and s["breadth"]["n"] == 5578
    assert s["liquidity"]["amount_yi"] == 20400.9
    assert s["liquidity"]["ratio"] is None and s["liquidity"]["state"] == "UNKNOWN"
    m = market_from_snapshot(s)
    assert m["data_source"] == "rebuilt_close"
    assert m["snapshot_saved_at"] == "2026-12-04T09:28:30"
    assert m["breadth"]["limit_up"] == 38 and m["liquidity"]["amount_yi"] == 20400.9
    assert m["structure"] == "混沌"


def test_history_timeline_orders_dates_desc(fake_bars):
    from kagent.memory import history as mh

    hist = [{"as_of": "2026-11-20", "theme": "流动性", "status": "CONFIRMED", "confidence": 0.6}]
    fills = [{"date": "2026-11-25", "code": "300001", "side": "buy", "price": 10, "shares": 100}]
    tl = mh.timeline(client=None, snapshots={}, cards_by_date={}, fills=fills,
                     ledger_rows=[], history=hist)
    dates = [i["date"] for i in tl["items"]]
    assert dates == sorted(dates, reverse=True)
    assert "2026-11-25" in dates and "2026-11-20" in dates


# ---------------------------------------------------------------- 4. 每日快照落盘

def test_archive_save_once_and_backfill(tmp_path, monkeypatch):
    from kagent.live import archive

    monkeypatch.setattr(archive, "DIR", tmp_path)
    snap = {"as_of": "2026-12-02", "source": "opentdx", "quality": "ok",
            "breadth": {"up": 3803, "limit_up": 107, "up_ratio": 0.68},
            "indexes": [{"code": "000001", "chg": 0.4}],
            "leaders": [{"code": "600410", "name": "华胜天成", "chg": 10.0}],
            "hot_concepts": [{"name": "东数西算"}]}
    from datetime import datetime
    morning = datetime(2026, 12, 2, 9, 30)
    assert archive.save("2026-12-02", snap, now=morning) is True
    # 盘中：同日不覆盖（保留首份）
    assert archive.save("2026-12-02", snap, now=datetime(2026, 12, 2, 10, 41)) is False
    loaded = archive.load("2026-12-02")
    assert loaded["breadth"]["limit_up"] == 107
    assert archive.dates() == ["2026-12-02"]


def test_archive_eod_overwrites_intraday_snapshot(tmp_path, monkeypatch):
    """D15-25：收盘后的快照必须能覆盖当天的盘中/盘前首份（否则「次日实际」全是盘中值）。"""
    from datetime import datetime

    from kagent.live import archive

    monkeypatch.setattr(archive, "DIR", tmp_path)

    def snap(up_ratio, limit_up):
        return {"as_of": "2026-12-08", "source": "opentdx", "quality": "ok",
                "breadth": {"up_ratio": up_ratio, "limit_up": limit_up}}

    assert archive.save("2026-12-08", snap(0.91, 91),
                        now=datetime(2026, 12, 8, 11, 26)) is True
    assert archive.is_eod_snapshot(archive.load("2026-12-08")) is False
    # 收盘后覆盖成终值
    assert archive.save("2026-12-08", snap(0.94, 108),
                        now=datetime(2026, 12, 8, 15, 10)) is True
    got = archive.load("2026-12-08")
    assert got["breadth"]["up_ratio"] == 0.94
    assert got["saved_at"] == "2026-12-08T15:10:00"
    assert got["first_saved_at"] == "2026-12-08T11:26:00"
    assert got["revision"] == 2
    assert archive.is_eod_snapshot(got) is True
    # 盘中再来一次（时钟回拨/补跑）不得把终值盖回盘中
    assert archive.save("2026-12-08", snap(0.91, 91),
                        now=datetime(2026, 12, 8, 14, 0)) is False
    assert archive.load("2026-12-08")["breadth"]["up_ratio"] == 0.94


def test_archive_backfill_from_index_bars(tmp_path, monkeypatch):
    """补建只写「as_of 之前、且没有快照」的交易日。"""
    from kagent.live import archive

    monkeypatch.setattr(archive, "DIR", tmp_path)

    class FakeClient:
        def stock_kline(self, market, code, period, start=0, count=10):
            if code != "000001":
                return []
            return [{"datetime": f"2026-11-{d:02d}", "close": 100 + d} for d in range(10, 21)]

    n = archive.backfill(FakeClient(), as_of="2026-11-21", days=5)
    assert n == 5
    dates = archive.dates()
    # 取「as_of 之前最近 5 个交易日」补建；as_of 当天与之后的不补
    assert dates == ["2026-11-14", "2026-11-13", "2026-11-12",
                     "2026-11-11", "2026-11-10"]
    assert archive.load("2026-11-14")["source"] == "bars_derived"
    # 幂等：再跑一次不会重复写入
    assert archive.backfill(FakeClient(), as_of="2026-11-21", days=5) == 0


# ---------------------------------------------------------------- 5. API 契约

def test_api_history_and_trade_types_contract(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.live import archive
    from kagent.memory import history as mh
    from kagent.memory.store import InMemoryMemoryStore
    from kagent.strategy import ledger as sl

    monkeypatch.setattr(archive, "DIR", tmp_path / "daily")
    monkeypatch.setattr(sl, "LEDGER_PATH", tmp_path / "ledger.jsonl")
    # 判断历史与成交回单都要指向空文件，否则会读到仓库里的真实记录、把时间线撑开
    empty_hist = tmp_path / "judgement_history.jsonl"
    empty_hist.write_text("", encoding="utf-8")
    monkeypatch.setattr(mh, "JUDGEMENT_PATH", empty_hist)
    monkeypatch.setattr(live_api.fills_store, "list_fills", lambda date=None: [])
    # 历史页从 memory 模块里的函数读历史，那条路径也要指向空文件
    monkeypatch.setattr(mh, "_read_jsonl", lambda path: [])
    monkeypatch.setattr(live_api, "_archive_backfilled", True)
    monkeypatch.setattr(hd, "bars", lambda code, client=None, **kw: make_bars(
        DATES, [10.0, 10.5, 11.0, 11.5, 12.0, 12.5, 13.0]))

    snap = {
        "as_of": "2026-11-20", "source": "stub", "quality": "ok",
        "breadth": {"n": 5000, "up": 3000, "down": 2000, "up_ratio": 0.6,
                    "limit_up": 80, "limit_down": 3, "amount_yi": 15000.0},
        "liquidity": {"amount_yi": 15000.0, "ratio": 1.1, "state": "NEUTRAL"},
        "size_bias": {"spread": 1.0, "state": "SMALL_HOT"},
        "structure": {"type": "混沌", "reasons": []},
        "indexes": [{"code": "000001", "chg": 0.5}],
        "concepts": [{"code": "880001", "name": "芯片", "chg": 3.0}],
        "hot_concepts": [{"name": "芯片", "code": "880001", "codes": ["300001"], "limit_ups": 10}],
        "leaders": [{"code": "300001", "name": "A", "chg": 10.0, "amount_yi": 10.0,
                     "main_net_yi": 1.0, "concepts": ["芯片"], "sector": "芯片"}],
        "top_list": [], "bottom_list": [], "daily": [],
        "_rows": [{"code": "300001", "name": "A", "chg": 10.0, "amount": 1e9,
                   "amount_yi": 10.0, "is_limit_up": True, "is_bj": False, "is_st": False}],
        "_candidates": [],
        "_prev_limit_up": 80,
    }

    class Stub:
        def client(self):
            return None

        def market_snapshot(self, force: bool = False):
            return snap

        def stock(self, code: str):
            raise FileNotFoundError(code)

        def board_members(self, code: str, count: int = 500):
            return []

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()

    # 账本也要指向本用例的临时文件：别的用例跑 /action 时会把计划冻结进仓库账本，
    # 那些行会让时间线出现本用例没注入的日期。
    empty_ledger = tmp_path / "isolated_ledger.jsonl"
    empty_ledger.write_text("", encoding="utf-8")
    monkeypatch.setattr(sl, "LEDGER_PATH", empty_ledger)

    # 直接构造 bundle 并调用模块函数：绕开进程内全局缓存（别的用例可能已经烤热），
    # 同时不经过 HTTP 层，确保断言的是「本用例注入的数据」。
    archive.save("2026-11-20", snap)
    bundle = {
        "module": mh, "client": None,
        "snapshots": archive.load_all(), "cards_by_date": {},
        "fills": [], "ledger_rows": sl.read(), "history": [],
    }
    tl = mh.timeline(client=None, snapshots=bundle["snapshots"], cards_by_date={},
                     fills=[], ledger_rows=bundle["ledger_rows"], history=[], limit=10)
    assert tl["items"] and tl["items"][0]["date"] == "2026-11-20"
    assert mh.build_archive("2026-11-20", client=None, snapshots=bundle["snapshots"],
                            cards_by_date={}, fills=[], ledger_rows=bundle["ledger_rows"],
                            history=[]).market["structure"] == "混沌"

    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    for path in ("/api/v2/history", "/api/v2/history/2026-11-20", "/api/v2/history-stats",
                 "/api/v2/trade-types"):
        assert client.get(path).status_code == 200, path
    assert client.get("/api/v2/history/2026-13-99").status_code == 400

    st = client.get("/api/v2/history-stats").json()
    assert set(st) >= {"trade", "strategy", "themes", "kelly_inputs"}

    tt = client.get("/api/v2/trade-types").json()
    assert set(tt) >= {"kinds", "allowed", "holdings_n"}
    assert set(tt["kinds"]) == {"T", "TREND", "LIMIT_UP", "CASH"}
