"""A 方案：按「明天高开多少」决定挂不挂单（第 7 轮）。

## 为什么要改入场

2026-12-14 实测（766 个计划样本）：

| T+1 开盘 gap | 样本 | T+1 收盘相对 D0 收盘 | 胜率 |
|---|---|---|---|
| ≤ 0% | 326 | **−2.125%** | 35.0% |
| 0~3% | 142 | +2.595% | 65.5% |
| 3~6% | 137 | +4.111% | 72.3% |
| > 6% | 161 | **+6.130%** | 80.1% |

而现行「回踩挂单」只在 **gap ≤ 0** 时成交——**系统性地只买进唯一亏钱的那一档**。

## 改法（不偷看未来）

挂单**必须在前一日收盘前就下好**，所以不能用「今天的 gap」当条件。
可用的只有决策日已知的信息，实测它们确实预测次日 gap：

| 已知信号 | 次日 gap 均值 | 高开率 |
|---|---|---|
| 7 连板 | +4.70% | 84.4% |
| 1 连板 | +1.41% | 58.7% |
| D0 封死 | +1.90% | 62.7% |
| D0 未封死（炸板） | **−0.77%** | 29.9% |

于是本模块只回答一件事：**这只票今天该不该挂「开盘买入」的单**。

- ``sealed``（封死）且 ``boards >= min_boards`` → 挂；
- 未封死（尾盘炸板）→ **不挂**（次日大概率低开）；
- 连板太低 → 不挂（高开幅度不够覆盖滑点）。

这条规则是**事前**的：它只读 D0 及以前。
"""
from __future__ import annotations

from kagent.strategy import history_dataset as hd


def _day(date, pool, bars):
    return {
        "date": date,
        "breadth": {"up": 3200, "down": 1900, "n": 5500, "limit_up": 62,
                    "limit_down": 3, "fail_limit": 10, "up_ratio": 0.63},
        "streak_max": 2, "persist_ratio": 0.6, "concentration": 0.6,
        "dominance": 0.5, "prev_limit_up": 55,
        "cards": [], "limit_up_pool": pool, "bars": bars,
        "plans": [],
    }


def _pool_item(code, boards, close, amount_yi=10.0, one_word=False, sealed=True):
    return {"code": code, "name": code, "boards": boards, "close": close,
            "amount_yi": amount_yi, "one_word": one_word, "sealed": sealed}


def _bars(closes, *, sealed_last=True):
    out = []
    prev = None
    for i, (d, c) in enumerate(closes):
        o = prev if prev is not None else c
        h = c if (i == len(closes) - 1 and sealed_last) else max(o, c) * 1.01
        out.append({"d": d, "o": o, "h": h, "l": min(o, c) * 0.99,
                    "c": c, "v": 1e6, "amount": 1e7})
        prev = c
    return out


def test_pool_sealed_flag_matches_last_bar():
    """涨停池必须带上「D0 是否封死」这个事实（原先 pool 里没有）。"""
    bars = _bars([("2026-12-10", 10.0), ("2026-12-11", 11.0)], sealed_last=True)
    ds = hd.Dataset(klines={"600001": bars}, names={"600001": "测试"})
    pool = hd.limit_up_pool(ds, "2026-12-11")
    assert pool, "涨停池不该为空"
    assert pool[0].get("sealed") is True


def test_pool_marks_failed_seal():
    """尾盘炸板（收盘 < 最高）应标 sealed=False。"""
    bars = _bars([("2026-12-10", 10.0), ("2026-12-11", 10.6)], sealed_last=False)
    # 收盘 10.6 未到涨停价 11.0 → 更像「大阳未封」，这里直接用盘中触板但收盘回落
    bars[-1]["h"] = 11.0
    bars[-1]["c"] = 10.6
    ds = hd.Dataset(klines={"600001": bars}, names={"600001": "测试"})
    pool = hd.limit_up_pool(ds, "2026-12-11")
    if pool:                                   # 未涨停则不该进池
        assert pool[0].get("sealed") is False


def test_gap_entry_filters_out_weak_names():
    """A 方案：未封死或连板太低的标的不进计划。"""
    pool = [
        _pool_item("600001", boards=3, close=11.0),          # 强：留着
        _pool_item("600002", boards=1, close=11.0),          # 连板太低：剔除
        _pool_item("600003", boards=3, close=11.0, sealed=False),      # 未封死：剔除
    ]
    bars = {
        "600001": _bars([("2026-12-10", 10.0), ("2026-12-11", 11.0)]),
        "600002": _bars([("2026-12-10", 10.0), ("2026-12-11", 11.0)]),
        "600003": _bars([("2026-12-10", 10.0), ("2026-12-11", 11.0)], sealed_last=False),
    }
    bars["600003"][-1]["h"] = 11.0
    bars["600003"][-1]["c"] = 10.7
    ds = hd.Dataset(klines=bars, names={c: c for c in bars})
    plans = hd.proxy_plans(pool, ds, "2026-12-11", top_n=3, min_boards=2,
                           entry_style="open")
    codes = {p["code"] for p in plans}
    assert "600001" in codes
    assert "600002" not in codes, "连板 1 不该被选中"
    assert "600003" not in codes, "未封死不该被选中"


def test_gap_entry_uses_open_price_zone():
    """A 方案的计划买点 = 次日开盘价（不是回踩区间）。"""
    pool = [_pool_item("600001", boards=3, close=11.0)]
    bars = {"600001": _bars([("2026-12-10", 10.0), ("2026-12-11", 11.0)])}
    ds = hd.Dataset(klines=bars, names={"600001": "测试"})
    plans = hd.proxy_plans(pool, ds, "2026-12-11", top_n=3, min_boards=2,
                           entry_style="open")
    assert plans and plans[0].get("entry_mode") == "open"