"""题材线角色判定：**输入必须补全**（P0-3 回归）。

## 实测病灶（2026-12-14 收盘快照）

`snap["theme_lines"]` 里 5 只涨停股的 ``boards`` 全是 0、``first_seal`` 全是空串，
leader 的 ``reason`` 一律是「概念内成交额第 1」——D13-08 刚把「按下标发角色」
改成「按规则判角色」，但**概念线**这条路上规则拿不到任何连板/封板事实，
于是角色又退回了成交额序。而概念线正是给用户看的那 9 条线。

这里钉四件事：

1. 行里自带 ``is_limit_up`` 但没连板数时，不能再默认首板、造一个龙头；
2. 封板时间没给也不能把 ``first_seal`` 抹成空串（行里若有就带上）；
3. 概念线不再手写「龙头=成交额第 1」，而是走 ``assign_roles`` 同一套规则；
4. 线内确实没有任何涨停股时（正常的冷线）不造龙头；中军仍按成交额门槛判定。
"""
from __future__ import annotations

from kagent.live import theme_lines as tl


def _row(code, name, *, chg, amount, is_up=False, boards=0, seal=""):
    return {"code": code, "name": name, "chg": chg, "amount": amount,
            "amount_yi": amount / 1e8, "is_limit_up": is_up,
            "boards": boards, "first_seal": seal, "mv_yi": 100.0}


def test_limit_up_flag_without_boards_does_not_fabricate_leader():
    """涨停但没给连板数据 → 不能默认首板并造龙头；角色仍需有 reason。"""
    rows = {
        "600001": _row("600001", "甲", chg=10.0, amount=3e8, is_up=True),
        "600002": _row("600002", "乙", chg=5.0, amount=5e8),
    }
    roles = tl.assign_roles(["600001", "600002"], rows, {}, {})
    assert all(r.role != "龙头" for r in roles)
    assert all(r.reason for r in roles)


def test_seal_time_from_row_is_used_when_map_is_empty():
    """封板时间在行里就要用上：先锋判定靠它，不能被空 map 抹掉。"""
    rows = {
        "600001": _row("600001", "甲", chg=10.0, amount=3e8, is_up=True, seal="09:31"),
        "600002": _row("600002", "乙", chg=10.0, amount=2e8, is_up=True,
                       boards=2, seal="10:15"),
        "600003": _row("600003", "丙", chg=10.0, amount=1e8, is_up=True,
                       boards=1, seal="09:40"),
    }
    roles = tl.assign_roles(["600001", "600002", "600003"], rows, {}, {})
    by_code = {r.code: r for r in roles}
    assert by_role_leader(roles) == "600002"       # 2 连板压过成交额
    assert by_code["600001"].role == "先锋"
    assert "09:31" in by_code["600001"].reason


def by_role_leader(roles):
    got = [r.code for r in roles if r.role == "龙头"]
    return got[0] if got else ""


def test_rule_roles_beat_amount_order_with_facts():
    """有连板/封板事实时，龙头与先锋都不再按成交额序。"""
    rows = {
        "600009": _row("600009", "大票", chg=10.0, amount=9e8, is_up=True),       # 首板、成交额最大
        "600010": _row("600010", "二连", chg=10.0, amount=2e8, is_up=True, boards=2),
        "600011": _row("600011", "早封", chg=10.0, amount=1e8, is_up=True),
    }
    roles = tl.assign_roles(["600009", "600010", "600011"], rows, {}, {"600011": "09:30"})
    leader = next(r for r in roles if r.role == "龙头")
    assert leader.code == "600010", "龙头应是连板最高的，不是成交额最大的"
    assert by_role(roles, "600009") == "跟风"


def by_role(roles, code):
    for r in roles:
        if r.code == code:
            return r.role
    return ""


def test_line_without_limit_up_has_main_but_no_leader():
    """线内没有涨停股：不造龙头，中军仍按成交额门槛判定。"""
    rows = {
        "600001": _row("600001", "甲", chg=6.0, amount=3e8),
        "600002": _row("600002", "乙", chg=2.0, amount=5e8),
    }
    roles = tl.assign_roles(["600001", "600002"], rows, {}, {})
    assert all(r.role != "龙头" for r in roles)
    assert next(r for r in roles if r.role == "中军").code == "600002"


# ---------------------------------------------------------------- 概念线

def test_concept_line_uses_rule_roles(monkeypatch):
    """概念线也必须走 ``assign_roles``：不能自己写「成交额第 1 = 龙头」。"""
    from kagent.live import theme_lines_source as src

    rows = [
        # 成交额最大的只是首板
        {"code": "600001", "name": "大票", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "amount": 9e8, "mv_yi": 200.0, "is_limit_up": True},
        # 连板 2、成交额小 —— 规则口径下才是龙头
        {"code": "600002", "name": "二连", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "amount": 2e8, "mv_yi": 60.0, "is_limit_up": True,
         "boards": 2, "first_seal": "09:30"},
        {"code": "600003", "name": "首板跟风", "close": 11.0, "high": 11.0,
         "pre_close": 10.0, "amount": 1e8, "mv_yi": 20.0, "is_limit_up": True,
         "boards": 1, "first_seal": "09:40"},
    ]

    class _Svc:
        def board_members(self, code, count=0):
            return list(rows)

    monkeypatch.setattr(src, "_fetch_returns",
                        lambda svc, codes, window: {c: [0.01, 0.02, 0.03] for c in codes})
    monkeypatch.setattr(src.tl, "cluster_codes",
                        lambda *a, **k: [(["600001", "600002", "600003"], 0.3)])

    out = src.build_concept_lines(
        _Svc(), [{"name": "测试概念", "code": "880001"}], window=30, min_size=2)
    lines = out["lines"]
    assert lines, out
    roles = {r["code"]: r["role"] for r in lines[0]["roles"]}
    assert roles.get("600002") == "龙头", f"概念线龙头应来自规则判定：{roles}"
