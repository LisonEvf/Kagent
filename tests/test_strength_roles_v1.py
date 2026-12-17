"""W3：强势角色定义 v1 的验收测试（见 docs/STRENGTH_ROLE_ONTOLOGY.md）。"""

from __future__ import annotations

from kagent.live import roles
from kagent.live import theme_lines as tl
from kagent.live.focus_watch import build_focus
from kagent.live.judgements_parts.watchlist import build_watchlist


def _row(code, name, *, boards=0, up=False, amount=10.0, seal="", chg=5.0,
         is_st=False, is_bj=False, close=10.0):
    return {"code": code, "name": name, "chg": chg, "close": close,
            "amount_yi": amount, "turnover": 5.0, "main_net_yi": 1.0,
            "concepts": [], "sector": "", "sector_limit_ups": 0,
            "is_limit_up": up, "boards": boards, "first_seal": seal,
            "is_st": is_st, "is_bj": is_bj}


# ---------------------------------------------------------------- 市场情绪龙头


def test_market_emotion_leader_uses_full_limit_up_pool_not_amount_leaders():
    rows = [
        _row("A", "成交额大首板", boards=1, up=True, amount=500.0),
        _row("B", "五连板", boards=5, up=True, amount=5.0),
        _row("C", "四连板", boards=4, up=True, amount=300.0),
    ]
    got = roles.market_emotion_leaders(rows)
    assert [x["code"] for x in got] == ["B"]
    assert got[0]["role_scope"] == "market_emotion"
    assert "5 连板" in got[0]["role_reason"]


def test_market_emotion_leaders_allow_ties_and_sort_by_seal_then_amount():
    rows = [
        _row("A", "十点封", boards=3, up=True, amount=99.0, seal="10:00"),
        _row("B", "九点半封", boards=3, up=True, amount=10.0, seal="09:30"),
        _row("C", "时间缺", boards=3, up=True, amount=500.0),
        _row("D", "低一板", boards=2, up=True, amount=999.0, seal="09:20"),
    ]
    got = roles.market_emotion_leaders(rows)
    assert {x["code"] for x in got} == {"A", "B", "C"}
    assert [x["code"] for x in got] == ["B", "A", "C"]
    assert all("并列" in x["role_reason"] for x in got)


def test_market_emotion_leaders_exclude_st_bj_and_untradable():
    rows = [
        _row("600001", "ST龙头", boards=9, up=True, is_st=True, amount=100.0),
        _row("920001", "北交", boards=8, up=True, is_bj=True, amount=100.0),
        _row("600002", "无成交", boards=7, up=True, amount=0.0),
        _row("600003", "正常二板", boards=2, up=True, amount=10.0),
    ]
    got = roles.market_emotion_leaders(rows)
    assert [x["code"] for x in got] == ["600003"]


def test_market_emotion_leaders_do_not_fabricate_without_limit_up_or_boards():
    assert roles.market_emotion_leaders([_row("A", "普通", chg=7.0)]) == []
    assert roles.market_emotion_leaders([_row("A", "涨停无连板", up=True)]) == []
    # 首板不是连板：即使有多个 1 板，也不把“最高板并列”当成一堆龙头。
    firsts = [_row("A", "首板甲", boards=1, up=True),
              _row("B", "首板乙", boards=1, up=True)]
    assert roles.market_emotion_leaders(firsts) == []


def test_watchlist_uses_market_emotion_leader_not_amount_list_first():
    rows = [
        _row("A", "成交额最大首板", boards=1, up=True, amount=500.0, chg=10.0),
        _row("B", "四连板", boards=4, up=True, amount=8.0, chg=10.0),
    ]
    snap = {
        "as_of": "2026-12-17",
        "breadth": {"n": 1, "limit_up": 2, "limit_down": 0, "up_ratio": 0.1,
                    "limit_up_ratio": 0.1, "median": 0.0},
        "indexes": [], "liquidity": {"amount_yi": 1.0, "ratio": 1.0},
        "leaders": rows,
        "market_emotion_leaders": roles.market_emotion_leaders(rows),
    }
    wl = build_watchlist(snap, [])
    top = wl["L2"][0]
    assert top["code"] == "B"
    assert top["role"] == "龙头" and top["role_scope"] == "market_emotion"
    assert top["role_label"] == "市场情绪龙头"
    assert top["alert"] is True and top["role_reason"]
    assert "A" != wl["L2"][0]["code"]


# ---------------------------------------------------------------- 线内角色


def test_line_has_single_leader_with_followthrough_and_main_is_amount_not_market_cap():
    rows = {
        "A": {**_row("A", "早封三板", boards=3, up=True, amount=5.0,
                     seal="09:31", chg=10.0), "amount": 5e8, "mv_yi": 1.0},
        "B": {**_row("B", "晚封三板", boards=3, up=True, amount=20.0,
                     seal="10:00", chg=10.0), "amount": 20e8, "mv_yi": 1.0},
        "C": {**_row("C", "大市值未涨停", amount=100.0, chg=4.0, close=10.0),
              "amount": 100e8, "mv_yi": 5000.0},
        "D": {**_row("D", "小市值高成交", amount=50.0, chg=2.0, close=9.0),
              "amount": 50e8, "mv_yi": 20.0},
        "E": {**_row("E", "跟风首板", boards=1, up=True, amount=2.0,
                     seal="10:30", chg=10.0), "amount": 2e8, "mv_yi": 1.0},
    }
    roles_ = tl.assign_roles(["A", "B", "C", "D", "E"], rows,
                             boards_by_code={"A": 3, "B": 3, "E": 1})
    by = {r.code: r for r in roles_}
    leaders = [r.code for r in roles_ if r.role == "龙头"]
    assert leaders == ["A"], "同板只取首封最早的一只，题材内不搞多龙头"
    assert by["B"].role != "龙头"
    assert by["C"].role == "中军", "中军必须按成交额，不是市值"
    assert all(r.reason for r in roles_)
    assert "3 连板" in by["A"].reason and "首封最早" in by["A"].reason
    assert "涨停 3 家" in by["A"].reason


def test_line_without_limit_up_does_not_invent_line_leader():
    rows = {"A": {**_row("A", "甲", amount=10.0, chg=6.0), "amount": 10e8,
                  "mv_yi": 10.0},
            "B": {**_row("B", "乙", amount=3.0, chg=2.0), "amount": 3e8,
                  "mv_yi": 10.0}}
    got = tl.assign_roles(["A", "B"], rows, {}, {})
    assert all(r.role != "龙头" for r in got)
    assert next(r for r in got if r.role == "中军").code == "A"


def test_first_board_only_line_does_not_call_all_limit_ups_leaders():
    """最高只有 1 板时，该线没有龙头——不是 3 只首板都叫龙头。"""
    rows = {
        "A": {**_row("A", "首板甲", boards=1, up=True, amount=10.0,
                     seal="09:35", chg=10.0), "amount": 10e8, "mv_yi": 10.0},
        "B": {**_row("B", "首板乙", boards=1, up=True, amount=8.0,
                     seal="09:31", chg=10.0), "amount": 8e8, "mv_yi": 10.0},
        "C": {**_row("C", "首板丙", boards=1, up=True, amount=1.0,
                     seal="10:00", chg=10.0), "amount": 1e8, "mv_yi": 10.0},
    }
    got = tl.assign_roles(["A", "B", "C"], rows,
                          boards_by_code={"A": 1, "B": 1, "C": 1})
    by = {r.code: r for r in got}
    assert all(r.role != "龙头" for r in got)
    assert by["B"].role == "先锋"   # 最早封板的首板，只做先锋
    assert by["A"].role == by["C"].role == "跟风"


def test_two_limit_up_line_has_no_leader_even_with_high_board():
    """有带动效应才算龙：线内仅 2 只涨停，不足以确认带动，不设龙头。"""
    rows = {
        "A": {**_row("A", "二板", boards=2, up=True, amount=10.0,
                     seal="09:35", chg=10.0), "amount": 10e8, "mv_yi": 10.0},
        "B": {**_row("B", "首板", boards=1, up=True, amount=8.0,
                     seal="09:31", chg=10.0), "amount": 8e8, "mv_yi": 10.0},
    }
    got = tl.assign_roles(["A", "B"], rows, boards_by_code={"A": 2, "B": 1})
    assert all(r.role != "龙头" for r in got)
    assert next(r for r in got if r.role == "先锋").code == "B"


def test_concept_line_uses_real_limit_price_keeps_all_roles_and_no_fake_stability(monkeypatch):
    from kagent.live import theme_lines_source as src

    rows = [
        {"code": "600001", "name": "收最高但没涨停", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "buy_price_limit": 11.5, "amount": 9e8, "chg": 10.0},
        {"code": "600002", "name": "真二板", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "buy_price_limit": 11.0, "amount": 3e8, "chg": 10.0,
         "boards": 2, "first_seal": "09:30"},
        {"code": "600003", "name": "真首板", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "buy_price_limit": 11.0, "amount": 2e8, "chg": 10.0,
         "boards": 1},
        {"code": "600005", "name": "真首板跟风", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "buy_price_limit": 11.0, "amount": 1.5e8, "chg": 10.0,
         "boards": 1},
        {"code": "600004", "name": "线内中军", "close": 10.2, "high": 10.3,
         "pre_close": 10.0, "buy_price_limit": 11.0, "amount": 10e8, "chg": 2.0,
         "boards": 0},
    ]

    class _Svc:
        def board_members(self, code, count=0):
            return [dict(r) for r in rows]

    src.clear_cache()
    monkeypatch.setattr(src, "_fetch_returns",
                        lambda svc, codes, window: {c: [0.01, 0.02, 0.03] for c in codes})
    monkeypatch.setattr(src.tl, "cluster_codes",
                        lambda *a, **k: [(["600001", "600002", "600003",
                                          "600004", "600005"], 0.30)])
    out = src.build_concept_lines(_Svc(), [{"name": "测试概念", "code": "880001"}],
                                  window=30, min_size=2)
    line = out["lines"][0]
    by = {r["code"]: r for r in line["members"]}
    assert by["600001"]["is_limit_up"] is False, "close==high 不是涨停"
    assert by["600002"]["is_limit_up"] is True and by["600002"]["boards"] == 2
    roles_ = {r["code"]: r["role"] for r in line["roles"]}
    assert roles_.get("600002") == "龙头"
    assert roles_.get("600004") == "中军", "不能再 [:2] 截掉中军"
    assert line["stability"] is None and "低置信" in line["stability_note"]
    assert line["low_confidence"] is True
    assert line["leader"]["line_id"] == line["line_id"]
    assert all(r.get("line_id") for r in line["roles"])


# ---------------------------------------------------------------- focus


def _focus_snap(rows, lines=(), median=0.0):
    return {"as_of": "2026-12-17", "breadth": {"median": median},
            "_rows": list(rows), "leaders": list(rows),
            "theme_lines": {"lines": list(lines)}}


def _focus_row(**over):
    d = {"code": "A", "name": "测试股", "chg": 6.0, "close": 10.5, "high": 10.6,
         "vol_ratio": 1.8, "chg_5d": 10.0, "is_limit_up": False,
         "amount_yi": 12.0, "main_net": 1e8, "turnover": 5.0, "chg_20d": 15.0}
    d.update(over)
    return d


def test_focus_missing_chg5_is_unknown_not_zero_and_does_not_accel():
    out = build_focus(_focus_snap([_focus_row(chg_5d=None)]))
    assert out["items"] == []
    assert out["summary"]["n_accel_missing_chg5"] == 1


def test_focus_requires_relative_excess_to_market_and_own_line():
    assert build_focus(_focus_snap([_focus_row()], median=0.0))["items"]
    assert build_focus(_focus_snap([_focus_row()], median=4.6))["items"] == []
    line = {"line_id": "T1", "name": "线", "chg": 5.5, "codes": ["A"],
            "roles": [], "cohesion": 0.6, "low_confidence": False}
    assert build_focus(_focus_snap([_focus_row()], [line], median=0.0))["items"] == []
    line_ok = {**line, "chg": 1.0}
    assert build_focus(_focus_snap([_focus_row()], [line_ok], median=0.0))["items"]
