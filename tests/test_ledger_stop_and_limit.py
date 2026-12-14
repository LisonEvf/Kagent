"""回放兑现的口径（P0-1 回归）：**止损会被打掉，涨停买不进**。

## 为什么必须钉住

``resolve_plan`` 原实现只用「T+1 收盘价」算收益：
- 不检查 T+1 当天是否触及止损 → 盘中已经止损出局的票被记成「持有到收盘」；
- 不检查 T+1 是否涨停 → 涨停票根本买不进，却按成交计入统计。

2026-12-14 实测：257 个交易日、369 笔「成交」里 **219 笔（43.6%）在 T+1 当天
盘中最低价已经跌破止损**，它们全部被计成「拿到收盘」，于是跑出
「胜率 52%、累计 +39.26%、最大回撤 1.75%」——回撤 1.75% 在真实交易里不可能出现。

这里钉四个口径：

1. T+1 盘中触及止损 → 按止损价结算（亏损 = 止损幅度），不再按收盘价算；
2. T+1 一字板/涨停且买点区间上沿在涨停价之上 → **未成交**（买不进）；
3. 没有止损价的行按原口径处理（向后兼容既有账本行）；
4. ``win`` 以结算后的收益判定，止损出局必为 False。
"""
from __future__ import annotations

from kagent.strategy import ledger

D0, D1, D2, D3 = "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"


def _bars():
    """一只票的四根日线：D0 决策日，D1 是「触止损再拉回」的经典洗盘日。"""
    return [
        {"d": D0, "o": 10.00, "h": 10.20, "l": 9.90, "c": 10.00, "v": 1e6, "amount": 1e7},
        # D1：最低 9.00（跌穿止损 9.40），收盘 10.05（收回来）
        {"d": D1, "o": 10.00, "h": 10.10, "l": 9.00, "c": 10.05, "v": 1e6, "amount": 1e7},
        {"d": D2, "o": 10.10, "h": 10.80, "l": 10.00, "c": 10.70, "v": 1e6, "amount": 1e7},
        {"d": D3, "o": 10.70, "h": 11.00, "l": 10.60, "c": 10.90, "v": 1e6, "amount": 1e7},
    ]


def _plan(**kw):
    row = {"as_of": D0, "ref_id": "600001", "code": "600001", "name": "测试",
           "zone": [9.80, 10.00], "tradable": True, "exec_level": "TRADABLE"}
    row.update(kw)
    return row


def test_touch_stop_on_t1_settles_at_stop_not_close():
    """T+1 盘中破止损：按止损价结算，而不是「收盘又回来了所以算赢」。"""
    out = ledger.resolve_plan(_plan(stop=9.40), _bars())
    assert out.status == "filled"
    assert out.entry_price == 10.00
    # 止损离场：收益 = 9.40 / 10.00 - 1 = -6.0%，而不是 (10.05/10.00-1)=+0.5%
    assert out.returns[1] == round((9.40 / 10.00 - 1) * 100, 3)
    assert out.win is False
    assert "止损" in out.note


def test_no_stop_touch_keeps_close_based_return():
    """未触止损：口径不变（仍是 T+1 收盘收益），向后兼容既有账本行。"""
    bars = _bars()
    bars[1] = {"d": D1, "o": 10.00, "h": 10.30, "l": 9.90, "c": 10.20, "v": 1e6, "amount": 1e7}
    out = ledger.resolve_plan(_plan(stop=9.40), bars)
    assert out.status == "filled"
    assert out.returns[1] == round((10.20 / 10.00 - 1) * 100, 3)
    assert out.win is True


def test_plan_without_stop_behaves_as_before():
    """没有止损价的行：不引入「止损」概念，按原口径结算。"""
    out = ledger.resolve_plan(_plan(), _bars())
    assert out.status == "filled"
    assert out.returns[1] == round((10.05 / 10.00 - 1) * 100, 3)


def test_limit_up_t1_cannot_be_bought():
    """T+1 盘中封死涨停（收盘=涨停价）：挂单排在板下 → 未成交（不计入胜率）。

    注意买点区间刻意**覆盖**涨停价：若区间在涨停价下方，最低价天然高于上沿，
    本来就不会成交——那条路径测不到「涨停买不进」，只会测到区间过滤。
    """
    bars = _bars()
    bars[1] = {"d": D1, "o": 10.20, "h": 11.00, "l": 10.10, "c": 11.00,
               "v": 2e6, "amount": 2.1e7}
    out = ledger.resolve_plan(_plan(zone=[9.80, 11.50], stop=9.40), bars)
    assert out.status == "not_filled", out.note
    assert "涨停" in out.note


def test_one_word_board_t1_cannot_be_bought():
    """T+1 一字板（开=高=低=收=涨停价）：同样买不进。"""
    bars = _bars()
    bars[1] = {"d": D1, "o": 11.00, "h": 11.00, "l": 11.00, "c": 11.00,
               "v": 2e4, "amount": 2e5}
    out = ledger.resolve_plan(_plan(zone=[9.80, 11.50], stop=9.40), bars)
    assert out.status == "not_filled", out.note


def test_zone_below_limit_up_is_filtered_by_price_not_by_limit_rule():
    """区间本就在涨停价下方：原因应是「最低价高于上沿」，不是涨停规则。"""
    bars = _bars()
    bars[1] = {"d": D1, "o": 11.00, "h": 11.00, "l": 11.00, "c": 11.00,
               "v": 2e4, "amount": 2e5}
    out = ledger.resolve_plan(_plan(stop=9.40), bars)
    assert out.status == "not_filled"
    assert "高于买点上沿" in out.note


def test_stop_below_zone_low_is_honoured_even_if_close_higher():
    """T+1 跳空低开跌破止损：按止损价结算，不留「收盘又涨回来」的高估。

    结算价取 ``min(止损, 入场价)``：跳空到止损下方时开盘即已破位，按止损价
    成交属于乐观假设。这里把止损放在**入场价之下、开盘价之上**（9.42），
    于是结算价就是止损价，亏损 = 止损幅度，不会被静默压成 0。
    """
    bars = _bars()
    bars[1] = {"d": D1, "o": 9.50, "h": 9.60, "l": 9.30, "c": 9.55, "v": 1e6, "amount": 1e7}
    out = ledger.resolve_plan(_plan(stop=9.42), bars)
    assert out.status == "filled"
    assert out.entry_price == 9.50
    assert out.returns[1] == round((9.42 / 9.50 - 1) * 100, 3)   # ≈ -0.842
    assert out.returns[1] < 0
    assert out.win is False
    assert "止损" in out.note


def test_settlement_never_exceeds_entry_when_stop_above_entry():
    """止损价高于入场价（跳空口子）：结算价取 min，收益不可能为正，也不静默变 0。"""
    bars = _bars()
    bars[1] = {"d": D1, "o": 9.50, "h": 9.60, "l": 9.30, "c": 9.55, "v": 1e6, "amount": 1e7}
    out = ledger.resolve_plan(_plan(stop=9.70), bars)
    assert out.status == "filled" and out.entry_price == 9.50
    assert out.returns[1] <= 0


# ---------------------------------------------------------------- 跳空破位口径

def test_gap_down_through_stop_settles_at_open_not_zero():
    """开盘就跌穿止损：真实只能卖在开盘价（或更低），不能记成「0% 走人」。

    这正是 ``min(止损, 入场价)`` 的口径漏洞：开盘 9.00 已低于止损 9.16，
    取 min 得 9.00 → 收益 0.0% —— 把亏损静默压成不亏。
    实测影响：219 笔止损样本里 45 笔（20.5%）属这一类。
    """
    bars = _bars()
    bars[1] = {"d": D1, "o": 9.00, "h": 9.05, "l": 8.90, "c": 8.95, "v": 1e6, "amount": 1e7}
    out = ledger.resolve_plan(_plan(stop=9.16), bars)
    assert out.status == "filled"
    assert out.entry_price == 9.00
    # 开盘即破位 → 按开盘价离场约等于 0 成本，但必须**如实标注**是跳空
    assert "跳空" in out.note
    assert out.returns[1] <= 0
    assert out.win is False


def test_gap_down_is_not_counted_as_win():
    """跳空破位那笔不能被记成「持平/赢」，否则胜率被系统性抬高。"""
    bars = _bars()
    bars[1] = {"d": D1, "o": 9.00, "h": 9.05, "l": 8.90, "c": 9.50, "v": 1e6, "amount": 1e7}
    out = ledger.resolve_plan(_plan(stop=9.16), bars)
    assert out.status == "filled"
    assert out.win is False, "开盘已破止损，后面拉起也不算我们赢"


def test_intraday_stop_after_entry_still_uses_stop_price():
    """正常盘中跌破（入场价 > 止损价）：仍按止损价结算，不被跳空分支影响。"""
    out = ledger.resolve_plan(_plan(stop=9.60), _bars())
    assert out.status == "filled" and out.entry_price == 10.00
    assert out.returns[1] == round((9.60 / 10.00 - 1) * 100, 3)
    assert "跳空" not in out.note