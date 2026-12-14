"""候选池字段完整性（P0-3a 回归）。

## 为什么会「全灭」

``live/api._setups_for`` 要用市值做「中军」判定（``entry_setups.ZJ_MIN_MV_YI``），
但它的入参来自 ``snap["_candidates"]``——而 ``service._build_snapshot`` 组装候选池时
**只挑了一部分键**，``mv_yi`` 不在其中（全 A 行 ``rows`` 里是有的）。

于是 ``entry_setups.evaluate_setup`` 读到 ``mv_yi = 0``，每一只都判
「市值 0 亿 < 30 亿（不是中军）」。2026-12-14 收盘快照实测：
4 个热概念的 24 只预筛候选 **24/24 全被这条淘汰**，入场模板在生产里从未通过过一只。

这里钉三件事：

1. 快照的候选池必须带 ``mv_yi``（与 ``rows`` 同源同值）；
2. 候选池的每一行都能被 ``evaluate_setup`` 读到市值（不是「键在但值为空」）；
3. 「缺市值」与「市值 0」必须是两种不同的淘汰理由——前者是没数据，后者是真的很小。
"""
from __future__ import annotations

from kagent.live import api as api_mod
from kagent.strategy import entry_setups as es

_ROW = {
    "code": "600001", "name": "大票", "chg": 3.0, "close": 10.5, "pre_close": 10.0,
    "open": 10.1, "high": 10.6, "low": 9.8, "amount": 1e9, "amount_yi": 10.0,
    "vol_ratio": 1.5, "turnover": 5.0, "main_net": 1e7, "main_net_yi": 0.5, "mv_yi": 320.0,
    # 交易所涨停价离得足够远，让「最近阻力」由 20 日高点决定（见下方用例注释）；
    # 行里只有这一列 limit 字段，正是生产行（``rows``）的真实形态。
    "limit_up_price": 13.0,
}


def test_candidate_pool_carries_market_cap():
    """候选池必须带市值：否则入场模板读到的永远是 0。"""
    cands = api_mod.candidate_rows([dict(_ROW)])
    assert cands, "候选池不该为空"
    assert cands[0].get("mv_yi") == 320.0, "候选池丢了 mv_yi——入场模板会判成市值 0 亿"
    assert cands[0].get("main_net_yi") == 0.5, "候选池丢了主力净流入（亿）——会判成「主力净流出 0」"


def test_candidate_row_is_accepted_by_entry_setup():
    """候选池行 + 日 K 补全后，能真正被模板选中。

    两层「能不能买」在这只票上都已满足（未涨停、成交额够、放量、主力流入、
    市值够、赔率 ≥2）；门槛里**唯一不可用**的输入就是市值与主力净流入——
    所以这条用例只在「候选池漏字段」时才会红，这正是 P0-3a 的形态。
    """
    row = dict(api_mod.candidate_rows([dict(_ROW)])[0])
    row = es.enrich_with_kline(row, [
        {"datetime": "2026-12-10 00:00:00", "high": 10.3},
        {"datetime": "2026-12-11 00:00:00", "high": 10.4},
        {"datetime": "2026-12-14 00:00:00", "high": 10.6},
    ], today="2026-12-14")
    row["low"] = 9.8          # 当日最低：止损取「6% 或当日最低」中更远者
    s, why = es.evaluate_setup(row)
    assert "市值" not in why, f"候选池行不该再被判「市值不足」：{why}"
    assert "主力净流出" not in why, f"主力净流入不该被读成 0：{why}"
    assert s is not None, why
    assert s.kind == es.ZHONGJUN


def test_setup_kline_stop_and_target_from_low_and_high_20d():
    """止损取更远者、目标取更近者的口径不受本修复影响（防回归）。"""
    row = dict(api_mod.candidate_rows([dict(_ROW)])[0])
    row.update({"high_20d": 10.3, "dd_20d": 1.9})
    s, _why = es.evaluate_setup(row)
    assert s is not None, _why
    assert s.stop <= round(10.5 * 0.94, 2)      # 至少覆盖 6% 波动
    assert s.target == 13.0                     # 前高已在现价下方 → 取涨停价


def test_missing_market_cap_is_not_reported_as_tiny_cap():
    """缺市值 ≠ 市值 0：必须说「缺数据」，不能说「市值 0 亿」。"""
    row = {
        "code": "600001", "name": "无市值字段", "pre_close": 10.0, "close": 10.5,
        "high": 10.6, "low": 10.2, "amount_yi": 10.0, "vol_ratio": 1.5,
        "main_net_yi": 0.5, "buy_price_limit": 11.0,
    }
    s, why = es.evaluate_setup(row)
    assert s is None
    assert "缺" in why and "市值" in why, f"应如实报告缺市值，实得：{why}"
    assert "市值 0 亿" not in why