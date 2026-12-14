"""持有期与止盈（第 0b 步）：**买进去之后怎么退出**。

## 为什么必须加

``resolve_plan`` 原来只有「T+1 收盘」一个出口：
- **没有目标位**：``Plan`` 上明明有 ``target1``，回放完全不用；
- **没有持仓窗口**：想看「拿到 T+3/T+5」的效果，只能自己再写一套回放；
- 因此「止盈该设多少」「持有几天」这两个问题在项目里**从未被回答过**——
  而它们对短线策略的期望值影响比入场还大。

这里钉的口径：

1. ``hold_days=N``：最多持有 N 个交易日，逐个交易日判定；
2. **先判止盈再判止损**（保守假设分开说明，见用例注释）；
3. 触达目标位 → 按目标价结算，记 ``target_hit``；
4. 未触目标也未触止损 → 第 N 日收盘平仓；
5. 逐日收益写入 ``returns[{n}]``，``exit_reason`` 说明怎么出来的。
"""
from __future__ import annotations

from kagent.strategy import ledger

D0 = "2026-12-08"
D1, D2, D3, D4 = "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14"


def _bar(d, o, h, l, c):
    return {"d": d, "o": o, "h": h, "l": l, "c": c, "v": 1e6, "amount": 1e7}


def _plan(**kw):
    row = {"as_of": D0, "ref_id": "600001", "code": "600001", "name": "测试",
           "zone": [9.90, 10.00], "tradable": True, "close": 10.0}
    row.update(kw)
    return row


# ---------------------------------------------------------------- 止盈

def test_target_hit_settles_at_target():
    """入场 10.00、目标 10.50：T+1 最高 10.60 ≥ 目标 → 按目标价结算。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.60, 9.95, 10.40),
        _bar(D2, 10.4, 11.0, 10.3, 10.9),
    ]
    out = ledger.resolve_plan(_plan(target=10.50, stop=9.60), bars)
    assert out.status == "filled" and out.entry_price == 10.00
    assert out.target_hit is True
    assert out.returns[1] == round((10.50 / 10.00 - 1) * 100, 3)
    assert out.exit_reason == "target"
    assert out.win is True
    # 目标已兑现后，D2 的继续上涨不该再被计入
    assert 2 not in out.returns


def test_without_target_behaves_like_before():
    """没有目标位：退化为「按持有期收盘结算」，与旧口径一致。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.60, 9.95, 10.40),
    ]
    out = ledger.resolve_plan(_plan(stop=9.60), bars)
    assert out.target_hit is False
    assert out.returns[1] == round((10.40 / 10.00 - 1) * 100, 3)
    assert out.exit_reason == "close"


def test_stop_wins_when_both_touched_same_day():
    """同一天同时触到目标与止损：按**先止损**处理（对结论更不利的假设）。

    日线只有 OHLC，看不出先后顺序。选择「先止损」意味着这类样本一律记亏，
    回测结果只会偏低不会偏高——这是我们宁可选的那一侧。
    """
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.60, 9.50, 10.0),     # 高低点同时越过目标与止损
    ]
    out = ledger.resolve_plan(_plan(target=10.50, stop=9.60), bars)
    assert out.stop_hit is True
    assert "止损" in (out.note or "")
    assert out.win is False


# ---------------------------------------------------------------- 持仓窗口

def test_hold_days_three_holds_through_t3():
    """``hold_days=3``：T+1 不结算，一直持到 T+3 收盘。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
        _bar(D2, 10.1, 10.3, 10.0, 10.2),
        _bar(D3, 10.2, 10.4, 10.1, 10.35),
    ]
    out = ledger.resolve_plan(_plan(stop=9.60, hold_days=3), bars)
    assert out.status == "filled"
    assert out.exit_day == D3
    assert out.returns[3] == round((10.35 / 10.00 - 1) * 100, 3)
    assert out.exit_reason == "close"


def test_hold_days_still_respects_stop_early():
    """持有期内任何一天破止损 → 当日在止损价离场，不等满持有期。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
        _bar(D2, 10.1, 10.2, 9.40, 9.50),      # 第 2 天破止损 9.60
        _bar(D3, 9.5, 11.0, 9.4, 10.9),        # 第 3 天又拉回去，但已经离场
    ]
    out = ledger.resolve_plan(_plan(stop=9.60, hold_days=3), bars)
    assert out.stop_hit is True
    assert out.exit_day == D2
    assert out.returns[2] == round((9.60 / 10.00 - 1) * 100, 3)


def test_hold_days_target_early_exit():
    """持有期内触目标 → 当日按目标价离场。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
        _bar(D2, 10.1, 10.80, 10.0, 10.6),
        _bar(D3, 10.6, 11.5, 10.5, 11.4),
    ]
    out = ledger.resolve_plan(_plan(target=10.50, stop=9.60, hold_days=3), bars)
    assert out.target_hit is True
    assert out.exit_day == D2
    assert out.returns[2] == round((10.50 / 10.00 - 1) * 100, 3)


def test_hold_days_truncated_by_data_end():
    """数据不够长：不假装持有到期，如实标注实际持有的最后一根。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
    ]
    out = ledger.resolve_plan(_plan(stop=9.60, hold_days=5), bars)
    assert out.status == "filled"
    assert out.exit_day == D1
    assert out.exit_reason == "data_end"


def test_target_from_dict_plan():
    """计划里的目标位可能写成 ``{"price": x}``（行动台契约）。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.60, 9.95, 10.40),
    ]
    out = ledger.resolve_plan(_plan(target={"price": 10.50}, stop=9.60), bars)
    assert out.target_hit is True
    assert out.exit_reason == "target"


# ---------------------------------------------------------------- 入场方式（第 1 步）

def test_open_entry_takes_every_trade():
    """``entry_mode="open"``：按 T+1 开盘价成交，不再等回踩。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.30, 10.60, 10.20, 10.50),   # 开盘 10.30 远高于回踩区间上沿 10.00
    ]
    miss = ledger.resolve_plan(_plan(stop=9.60), bars)
    hit = ledger.resolve_plan(_plan(stop=9.60), bars, entry_mode="open")
    assert miss.status == "not_filled"          # 回踩口径：买不到
    assert hit.status == "filled"               # 开盘口径：买得到
    assert hit.entry_price == 10.30
    assert hit.returns[1] == round((10.50 / 10.30 - 1) * 100, 3)


def test_open_entry_still_blocks_limit_up():
    """开盘口径也不能在涨停板上买入。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 11.00, 11.00, 11.00, 11.00),   # 一字板
    ]
    out = ledger.resolve_plan(_plan(stop=9.60), bars, entry_mode="open")
    assert out.status == "not_filled"


def test_open_entry_respects_intraday_stop():
    """开盘买入后盘中破止损 → 按止损价结算（止损已按入场价重算）。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.30, 10.40, 9.50, 10.00),
    ]
    out = ledger.resolve_plan(_plan(stop=9.60), bars, entry_mode="open")
    assert out.status == "filled" and out.entry_price == 10.30
    assert out.stop_hit is True
    # 止损换成以入场价为基准：9.60/10.00 = 0.96 → 10.30 × 0.96 = 9.888
    assert out.stop_price == 9.888
    assert out.returns[1] == round((9.888 / 10.30 - 1) * 100, 3)


# ---------------------------------------------------------------- 停牌 / 日线不连续

def test_hold_days_tolerates_gaps_in_bars():
    """个股停牌导致日线缺根：不能越界崩溃，按实际有的那几根判定。

    实测触发：``days`` 来自 ``trading_days(bars)``（只有该股自己的交易日），
    而循环却用 ``bars_list[i0 + n]`` 取值——一旦该股在持有期内停牌，
    两者下标就对不上，直接 IndexError，整轮回测中断。
    """
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
        # D2 停牌，没有日线
        _bar(D3, 10.2, 10.4, 10.1, 10.35),
    ]
    out = ledger.resolve_plan(_plan(stop=9.60, hold_days=3), bars)
    assert out.status == "filled"
    assert out.exit_day == D3
    # ``returns`` 的键是**持有期第 n 个交易日**（不是日历序号）：该股只有 3 根日线，
    # 所以复牌那天是第 2 个持有日
    assert out.returns[2] == round((10.35 / 10.00 - 1) * 100, 3)
    assert out.exit_reason == "data_end"      # 只有 3 根日线，拿不满 3 天持有期


def test_hold_days_gap_stop_in_partial_bars():
    """日线缺根时，止损判定仍落在真实存在的那一根上。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.95, 10.1),
        _bar(D3, 10.0, 10.1, 9.40, 9.5),      # 停牌后复牌当天破止损
    ]
    out = ledger.resolve_plan(_plan(stop=9.60, hold_days=3), bars)
    assert out.stop_hit is True
    assert out.exit_day == D3
    assert out.returns[2] == round((9.60 / 10.00 - 1) * 100, 3)


# ---------------------------------------------------------------- 止损基准价（A 方案暴露）

def test_stop_pct_is_rebased_on_open_entry():
    """开盘价买入时，止损价必须**按实际入场价**重算，不能沿用前收基准。

    实测事故：止损是 ``close × (1-6%)``（D0 收盘为基准）。高开 6% 买入时，
    开盘价就已经在止损价之上，任何回落都立刻打掉止损——
    gap 3~6% 那一档胜率只剩 **12.7%**、均值 −3.33%，而同一批票「按前收买入」
    本该是 +4.11%。这不是市场问题，是止损基准与入场基准不一致。
    """
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),      # 前收 10.00
        _bar(D1, 10.60, 10.70, 10.55, 10.65),  # 高开 6%，全天在高位
    ]
    # 旧口径：止损 = 10.00 × 0.94 = 9.40 → 与 10.60 入场无关，风险被放大到 11%
    # 新口径：止损应当基于 10.60 算
    out = ledger.resolve_plan(_plan(stop=9.40), bars, entry_mode="open")
    assert out.status == "filled" and out.entry_price == 10.60
    assert out.stop_hit is False, "全天在高位，不该被 9.40 的止损打掉"
    assert out.returns[1] == round((10.65 / 10.60 - 1) * 100, 3)


def test_stop_pct_from_plan_rebases_on_entry():
    """计划里只给了止损**幅度**（pct）时，也要按入场价换算成价位。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.60, 10.62, 9.95, 10.5),   # 高开后回落 6% 到 9.96
    ]
    row = _plan(stop={"price": 9.40, "pct": -6.0})
    out = ledger.resolve_plan(row, bars, entry_mode="open")
    assert out.status == "filled" and out.entry_price == 10.60
    # 入场 10.60 的 −6% = 9.96；最低 9.95 ≤ 9.96 → 触发，按入场价基准结算
    assert out.stop_hit is True
    assert out.returns[1] == round((9.964 / 10.60 - 1) * 100, 3)


def test_pullback_entry_keeps_original_stop():
    """回踩买入的口径不变：止损仍是前一日收盘价下方那档（避免改动已冻结的账本）。"""
    bars = [
        _bar(D0, 10.0, 10.1, 9.9, 10.0),
        _bar(D1, 10.0, 10.2, 9.50, 9.6),
    ]
    out = ledger.resolve_plan(_plan(stop=9.40), bars)     # 默认 limit 口径
    assert out.status == "filled" and out.entry_price == 10.00
    assert out.stop_hit is False, "最低 9.50 未破 9.40"