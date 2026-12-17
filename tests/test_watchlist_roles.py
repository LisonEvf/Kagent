"""观察池角色：必须按**规则**判定，不能按列表下标。

背景：``build_watchlist`` 旧实现是

```python
"role": ["龙头", "先锋", "中军", "跟风"][min(i, 3)]
```

第 1 名永远是「龙头」，而 ``snap["leaders"]`` 是按**成交额**降序的，
于是盘中成交额排名一变角色就跳——用户反馈的「龙头反复跳」。
"""
from __future__ import annotations


from kagent.live import roles as roles_mod
from kagent.live.judgements_parts.watchlist import _leader_of, build_alerts, build_watchlist


def _mk(code, name, chg, *, amount=10.0, up=False, boards=0, seal="", close=10.0):
    return {"code": code, "name": name, "chg": chg, "close": close,
            "amount_yi": amount, "turnover": 5.0, "main_net_yi": 1.0,
            "concepts": ["芯片"], "sector": "芯片", "sector_limit_ups": 8,
            "is_limit_up": up, "boards": boards, "first_seal": seal}


# ---------------------------------------------------------------- 角色规则

def test_leader_is_highest_boards_not_highest_amount():
    """成交额最大的票只是首板 → 它**不是**龙头；龙头是连板最高的那只。"""
    rows = [
        _mk("A", "大成交首板", 9.9, amount=300.0, up=True, boards=1, seal="09:31"),
        _mk("B", "四连板", 9.98, amount=20.0, up=True, boards=4, seal="10:20"),
    ]
    out = roles_mod.assign_roles(rows)
    leader = next(r for r in out if r["role"] == "龙头")
    assert leader["code"] == "B", "按成交额取了龙头（旧 bug）"
    assert "4 连板" in leader["role_reason"]


def test_role_is_stable_when_amount_ranking_changes():
    """成交额排名互换，龙头不能跟着变。"""
    a = _mk("A", "甲", 9.98, amount=50.0, up=True, boards=3, seal="09:40")
    b = _mk("B", "乙", 9.90, amount=80.0, up=True, boards=1, seal="09:35")
    l1 = next(r for r in roles_mod.assign_roles([a, b]) if r["role"] == "龙头")
    # 成交额互换
    a2 = {**a, "amount_yi": 80.0}
    b2 = {**b, "amount_yi": 50.0}
    l2 = next(r for r in roles_mod.assign_roles([a2, b2]) if r["role"] == "龙头")
    assert l1["code"] == l2["code"] == "A"


def test_tie_on_boards_keeps_all_leaders_and_orders_by_seal_then_amount():
    rows = [
        _mk("A", "甲", 9.98, amount=10.0, up=True, boards=2),
        _mk("B", "乙", 9.98, amount=99.0, up=True, boards=2),
    ]
    leaders = [r for r in roles_mod.assign_roles(rows) if r["role"] == "龙头"]
    assert {r["code"] for r in leaders} == {"A", "B"}, "同板允许并列，不能再只留一个"
    assert leaders[0]["code"] == "B" and leaders[1]["code"] == "A"  # 无封板时按成交额


def test_vanguard_uses_earliest_seal_time():
    rows = [
        _mk("A", "龙头", 9.98, up=True, boards=3, seal="09:30"),
        _mk("B", "早封", 9.90, up=True, boards=1, seal="09:32"),
        _mk("C", "晚封", 10.0, up=True, boards=1, seal="14:50"),
    ]
    out = {r["code"]: r for r in roles_mod.assign_roles(rows)}
    assert out["B"]["role"] == "先锋", "先锋没按最早封板取"
    assert "09:32" in out["B"]["role_reason"]


def test_vanguard_falls_back_when_no_seal_times():
    rows = [
        _mk("A", "龙头", 9.98, up=True, boards=2),
        _mk("B", "高涨幅", 10.0, up=True, boards=1),
        _mk("C", "低涨幅", 9.8, up=True, boards=1),
    ]
    out = {r["code"]: r for r in roles_mod.assign_roles(rows)}
    assert out["B"]["role"] == "先锋"
    assert "不可得" in out["B"]["role_reason"]


def test_zhongjun_is_biggest_amount_among_non_limit_up():
    rows = [
        _mk("A", "龙头", 9.98, up=True, boards=1),
        _mk("B", "大中军", 3.0, amount=500.0, up=False),
        _mk("C", "小票", 1.0, amount=5.0, up=False),
    ]
    out = {r["code"]: r for r in roles_mod.assign_roles(rows)}
    assert out["B"]["role"] == "中军"
    assert out["C"]["role"] == "观察"


def test_no_limit_up_does_not_call_anyone_leader():
    """一个涨停都没有时，不能冒用「龙头」这个称呼。"""
    rows = [_mk("A", "甲", 5.0, amount=10.0), _mk("B", "乙", 7.0, amount=2.0)]
    out = roles_mod.assign_roles(rows)
    assert all(r["role"] != "龙头" for r in out)


def test_missing_boards_do_not_fabricate_leader():
    """没有连板数据时不能用成交额冒名；等连板可确认再说。"""
    rows = [
        _mk("A", "甲", 9.98, amount=10.0, up=True),
        _mk("B", "乙", 9.98, amount=99.0, up=True),
    ]
    out = roles_mod.assign_roles(rows)
    assert all(r["role"] != "龙头" for r in out)
    assert all(r.get("role_reason") for r in out)


def test_missing_is_limit_up_field_falls_back_to_chg():
    """``is_limit_up`` 缺失时（旧快照/精简 fixture）按涨幅推断涨停。

    不兜底的话，涨停股会被当成非涨停 → 角色全变成「中军/观察」，
    即「宁可全错也不退化」——这是实测撞到的。
    D15-45 后这些 1 板票只做先锋/跟风，不再把首板叫龙头。
    """
    rows = [
        {"code": "300308", "name": "中际旭创", "chg": 19.98, "amount_yi": 300.0,
         "close": 516.15, "turnover": 6.0, "main_net_yi": 1.0, "boards": 1},
        {"code": "300502", "name": "新易盛", "chg": 20.0, "amount_yi": 20.0,
         "close": 226.84, "turnover": 6.0, "main_net_yi": 1.0, "boards": 1},
    ]
    out = roles_mod.assign_roles(rows)
    assert any(r["role"] == "先锋" for r in out), "涨幅够涨停却没被认成涨停"
    assert all(r["role"] != "龙头" for r in out)


def test_non_limit_up_large_gain_is_not_treated_as_limit_up():
    """主板 +9%（未到 10%）不应被推断成涨停。"""
    rows = [{"code": "600000", "name": "浦发银行", "chg": 9.0, "amount_yi": 99.0,
             "close": 10.0, "turnover": 1.0, "main_net_yi": 0.0}]
    out = roles_mod.assign_roles(rows)
    assert out[0]["role"] != "龙头"


# ---------------------------------------------------------------- 观察池联动

def _snap(leaders):
    return {
        "as_of": "2026-12-11",
        "breadth": {"n": 5580, "up": 3000, "down": 2500, "flat": 80,
                    "limit_up": 61, "limit_down": 12, "up_gt5": 0, "down_lt5": 0,
                    "median": 0.1, "mean": 0.2, "amount_yi": 18000.0,
                    "main_net_yi": 0.0, "up_ratio": 0.54, "limit_up_ratio": 0.011},
        "indexes": [{"code": "000001", "name": "上证", "chg": 0.5, "close": 3300.0}],
        "liquidity": {"amount_yi": 18000.0, "ratio": 1.0, "state": "NEUTRAL",
                      "main_net_yi": 0.0},
        "concepts": [], "hot_concepts": [{"name": "芯片", "limit_ups": 8}],
        "leaders": leaders,
    }


def test_watchlist_l2_uses_rule_roles():
    snap = _snap([
        _mk("300308", "大成交首板", 9.9, amount=300.0, up=True, boards=1, seal="14:50"),
        _mk("300502", "四连板", 9.98, amount=20.0, up=True, boards=4, seal="09:35"),
        _mk("600000", "中军", 3.0, amount=400.0, up=False),
    ])
    wl = build_watchlist(snap, [{"id": "J1"}, {"id": "J2"}])
    assert wl["L2"][0]["role"] == "龙头"
    assert wl["L2"][0]["code"] == "300502", "观察池仍按下标发角色"
    # alert 跟着龙头走
    alerts = [x for x in wl["L2"] if x["alert"]]
    assert len(alerts) == 1 and alerts[0]["code"] == "300502"
    # 每项都带可核对的判定依据
    assert all(x.get("role_reason") for x in wl["L2"])


def test_leader_of_ignores_list_order():
    snap = _snap([
        _mk("300308", "大成交首板", 9.9, amount=300.0, up=True, boards=1),
        _mk("300502", "三连板", 9.98, amount=20.0, up=True, boards=3),
    ])
    assert _leader_of(snap)["code"] == "300502"


def test_leader_alert_quotes_the_real_basis():
    snap = _snap([
        _mk("300308", "大成交首板", 9.9, amount=300.0, up=True, boards=1),
        _mk("300502", "三连板", 9.98, amount=20.0, up=True, boards=3),
    ])
    alerts = build_alerts(snap, [{"id": "J1", "confidence": 0.6}])
    lead = next(a for a in alerts if a["kind"] == "LEADER_SEALED")
    assert lead["code"] == "300502"
    assert any("判定依据" in w for w in lead["why"])


def test_empty_leaders_do_not_crash():
    snap = _snap([])
    wl = build_watchlist(snap, [])
    assert wl["L2"] == []
    alerts = build_alerts(snap, [])
    assert not any(a["kind"] == "LEADER_SEALED" for a in alerts)
    assert _leader_of(snap) == {}
