"""聚焦观察（focus_watch）的验收测试。

用户反馈：「目前对封死涨停板的标的关注过多，应当聚焦观察名单中的加速上涨
或者对其题材线表现出引领作用的标的」。

这组用例守三件事：

1. **封死涨停不进聚焦**（仍在观察池/档案里，只是不占聚焦位）；
2. **加速上涨**的判定条件（涨幅/量比/贴近日内高点/强于自身 5 日均）；
3. **题材线引领**来自 theme_lines.roles（龙头/先锋/中军）且所属线够强；
   以及 watch_archive 条目会带上 focus 标记（回看时可筛选）。
"""

from __future__ import annotations

import pytest

from kagent.live.focus_watch import (
    ACCEL_MIN_ABOVE_AVG5,
    ACCEL_MIN_CHG,
    ACCEL_MIN_HIGH_PROX,
    ACCEL_MIN_VOL_RATIO,
    build_focus,
)


def _row(code="300001", name="测试股", chg=6.0, close=10.5, high=10.6,
         vol_ratio=1.8, chg_5d=10.0, is_limit_up=False, amount_yi=12.0,
         main_net_yi=1.0, turnover=5.0, chg_20d=15.0):
    return {
        "code": code, "name": name, "chg": chg, "close": close, "high": high,
        "low": close * 0.97, "open": close * 0.98, "pre_close": close / (1 + chg / 100),
        "vol_ratio": vol_ratio, "chg_5d": chg_5d, "chg_20d": chg_20d,
        "is_limit_up": is_limit_up, "is_limit_down": False, "is_fail_limit": False,
        "amount_yi": amount_yi, "amount": amount_yi * 1e8, "main_net": main_net_yi * 1e8,
        "turnover": turnover, "mv_yi": 100.0, "limit_pct": 10.0,
    }


def _snap(rows=(), lines=()):
    return {
        "as_of": "2026-12-17",
        "breadth": {"median": 0.0},
        "_rows": list(rows),
        "leaders": list(rows),
        "theme_lines": {"available": True, "lines": list(lines)},
    }


def _line(line_id="L1", name="测试线", chg=5.0, roles=(), heat_trend=None, heat_delta=None):
    return {"line_id": line_id, "name": name, "chg": chg, "roles": list(roles),
            "heat_trend": heat_trend, "heat_delta": heat_delta,
            "members": [], "leader": None, "limit_up_n": 1}


# ---------------------------------------------------------------- ① 封死涨停不进聚焦

def test_sealed_limit_up_is_excluded_from_focus():
    rows = [_row(code="A", name="封板股", chg=10.0, close=11.0, high=11.0, vol_ratio=3.0,
                 is_limit_up=True),
            _row(code="B", name="加速股", chg=6.0, vol_ratio=1.8)]
    out = build_focus(_snap(rows))
    codes = [x["code"] for x in out["items"]]
    assert "A" not in codes, "封死涨停不得进入聚焦位"
    assert "B" in codes
    assert out["summary"]["n_sealed_excluded"] == 1


def test_sealed_is_still_in_watch_universe_count():
    """剔除不等于不存在：n_scanned 把封板股也算进去了（有对照才看得出删了多少）。"""
    rows = [_row(code="A", chg=10.0, is_limit_up=True, close=11.0, high=11.0),
            _row(code="B", chg=6.0)]
    out = build_focus(_snap(rows))
    s = out["summary"]
    assert s["n_scanned"] == 2
    assert s["n_sealed_excluded"] == 1
    assert s["n"] == 1


# ---------------------------------------------------------------- ② 加速上涨

def test_accel_fires_when_all_conditions_hold():
    out = build_focus(_snap([_row(code="A", chg=6.0, vol_ratio=1.8, close=10.5, high=10.6,
                                   chg_5d=10.0)]))
    it = out["items"][0]
    assert it["signals"] == ["accel"]
    assert it["signal_labels"] == ["加速上涨"]
    assert any(w.startswith("加速：") for w in it["why"])


@pytest.mark.parametrize("overrides", [
    {"chg": ACCEL_MIN_CHG - 0.5},               # 涨幅不够
    {"vol_ratio": ACCEL_MIN_VOL_RATIO - 0.2},   # 没放量
    {"high": 12.0, "close": 10.5},              # 距离日内高点 12.5% → 不算贴近日内高点
    {"chg_5d": 60.0},                           # 5日日均 12 → 今日没有比前两天更猛
])
def test_accel_misses_when_one_condition_fails(overrides):
    base = dict(code="A", chg=6.0, vol_ratio=1.8, close=10.5, high=10.6, chg_5d=10.0)
    base.update(overrides)
    out = build_focus(_snap([_row(**base)]))
    assert all("accel" not in x["signals"] for x in out["items"])


def test_accel_thresholds_boundary():
    """刚好踩线的边界：>= 条件应通过。"""
    row = _row(code="A", chg=ACCEL_MIN_CHG, vol_ratio=ACCEL_MIN_VOL_RATIO,
               close=10.0, high=10.0 / ACCEL_MIN_HIGH_PROX,  # prox == 阈值
               chg_5d=(ACCEL_MIN_CHG - ACCEL_MIN_ABOVE_AVG5) * 5)
    out = build_focus(_snap([row]), limit=50)
    assert any("accel" in x["signals"] for x in out["items"]), "边界值应算命中"


# ---------------------------------------------------------------- ③ 题材线引领

def test_lead_identifies_line_role():
    rows = [_row(code="B", name="线内中军", chg=4.0, vol_ratio=1.0)]   # 不满足加速
    line = _line(chg=6.0, roles=[{"code": "B", "role": "中军", "name": "线内中军"}])
    out = build_focus(_snap(rows, [line]))
    it = out["items"][0]
    assert it["signals"] == ["lead"]
    assert any("线内中军" in w for w in it["why"])
    assert it["lines"][0]["line_id"] == "L1"


def test_lead_roles_only_leader_vanguard_main():
    """跟风 / 普通成员不算引领。"""
    rows = [_row(code="B", chg=4.0, vol_ratio=1.0)]
    line = _line(roles=[{"code": "B", "role": "跟风", "name": "跟风股"}])
    out = build_focus(_snap(rows, [line]))
    assert out["items"] == []


def test_weak_line_is_not_leadership():
    """所属线只有 +1%、热度 flat → 不算引领（只是线内角色，不是当下引领）。"""
    rows = [_row(code="B", chg=4.0, vol_ratio=1.0)]
    line = _line(chg=1.0, heat_trend="flat", roles=[{"code": "B", "role": "龙头", "name": "x"}])
    out = build_focus(_snap(rows, [line]))
    assert out["items"] == []


def test_hot_line_up_trend_counts_even_if_line_chg_low():
    rows = [_row(code="B", chg=4.0, vol_ratio=1.0)]
    line = _line(chg=1.0, heat_trend="up", heat_delta=3.0,
                 roles=[{"code": "B", "role": "中军", "name": "x"}])
    out = build_focus(_snap(rows, [line]))
    assert out["items"] and out["items"][0]["signals"] == ["lead"]


def test_both_signals_combine_and_rank_higher():
    rows = [
        _row(code="A", chg=9.0, vol_ratio=2.2, close=10.6, high=10.65, chg_5d=10.0),
        _row(code="B", chg=6.0, vol_ratio=1.6, close=10.5, high=10.6, chg_5d=10.0),
    ]
    line = _line(chg=6.0, roles=[{"code": "A", "role": "中军", "name": "A"}])
    out = build_focus(_snap(rows, [line]))
    a = next(x for x in out["items"] if x["code"] == "A")
    assert a["signals"] == ["accel", "lead"]
    assert a["signal_labels"] == ["加速上涨", "题材线引领"]
    assert out["items"][0]["code"] == "A", "双信号应排在单信号之前"
    assert out["summary"]["n_both"] == 1


# ---------------------------------------------------------------- ④ 观察名单范围 / 上限

def test_only_watch_codes_are_scanned():
    """不在观察名单（leaders / watchlist.L2 / 线内角色）里的强势股不进聚焦。"""
    rows = [_row(code="Z", chg=7.0, vol_ratio=2.0)]
    snap = _snap(rows)
    snap["leaders"] = []                 # 无 leaders
    out = build_focus(snap, None)
    assert out["items"] == []

    boot = {"watchlist": {"L2": [{"code": "Z", "name": "测试股", "role": "观察"}]}}
    out2 = build_focus(snap, boot)
    assert [x["code"] for x in out2["items"]] == ["Z"]


def test_limit_caps_items():
    rows = [_row(code=f"{i:06d}", chg=5.0 + i * 0.1) for i in range(30)]
    out = build_focus(_snap(rows), limit=5)
    assert len(out["items"]) == 5
    assert out["summary"]["n"] == 5


def test_empty_snapshot_is_graceful():
    out = build_focus({}, None)
    assert out["items"] == []
    assert out["summary"]["n"] == 0


def test_row_without_watchlist_still_works_from_leaders():
    """没有 bootstrap 时也能从 snap.leaders 得到观察名单。"""
    out = build_focus(_snap([_row(code="A", chg=6.0)]), None)
    assert [x["code"] for x in out["items"]] == ["A"]


# ---------------------------------------------------------------- ⑤ 接进 watch_archive

def test_watch_archive_attaches_focus_flag_to_items():
    """bootstrap.focus 命中 → build_watch_items 的条目带 focus/focus_signals/focus_why。"""
    from kagent.live import watch_archive as wa

    payload = {"as_of": "2026-12-17", "plans": [], "holdings": [],
               "playbook": {"can_open_new": False, "max_total": 0},
               "candidate_radar": {"items": []}}
    bootstrap = {
        "watchlist": {"L2": [{"code": "A", "name": "加速股", "role": "观察",
                               "role_reason": "非涨停候补"}]},
        "market": {"leaders": []},
        "focus": {"items": [{"code": "A", "signals": ["accel"], "why": ["加速：今日 +6.00%"],
                              "score": 80}]},
    }
    items = wa.build_watch_items(payload, bootstrap)
    it = next(x for x in items if x["code"] == "A")
    assert it["focus"] is True
    assert it["focus_signals"] == ["accel"]
    assert it["focus_why"] == ["加速：今日 +6.00%"]
    assert "focus" in it["state"]


def test_watch_archive_focus_defaults_false_without_focus_field():
    from kagent.live import watch_archive as wa

    payload = {"plans": [], "holdings": [], "candidate_radar": {"items": []},
               "playbook": {"can_open_new": False, "max_total": 0}}
    bootstrap = {"watchlist": {"L2": [{"code": "A", "name": "x", "role": "观察"}]}}
    items = wa.build_watch_items(payload, bootstrap)
    assert items and items[0]["focus"] is False
    assert "focus_why" not in items[0]
