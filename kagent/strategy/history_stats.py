"""历史成交统计（凯利的数据源）：把「成交回单 + 已发生行情」变成胜率 p 与盈亏比 b。

## 为什么放在策略层

凯利公式需要两个数：``p``（胜率）和 ``b``（盈亏比）。旧实现只有一个「卖出价 >
买入均价算赢」的代理口径，存在三个问题：

1. **按代码 FIFO 配对**：同一只票分几次买、几次卖时，简单均价会把不同批次的
   盈亏揉在一起（A 批赚、B 批亏，平均下来看不出真实分布）；
2. **没有盈亏比**：``b`` 只能写死 2.0，等于假设「每笔都 2R」——而凯利对 ``b`` 很敏感；
3. **没有 T+N 口径**：用户在收盘后看数据，买入后第 1/3/5 个交易日的收益才是
   「这笔交易的机会成本」，也是策略层回测的统一口径。

本模块提供同一个配对引擎（**按时间 FIFO 逐笔配对**）的两个消费方：
``trade_stats`` 用真实成交回单算胜率/盈亏比；``backtest`` 用它的配对函数回放计划。

## 口径

- 买入 → 卖出按**时间顺序 FIFO** 配对，部分成交按数量比例拆分；
- 单笔收益 ``r = (卖出价 / 买入价 − 1) × 100%``；
- **胜** = ``r > 0``（含手续费之前的口径，手续费未接）；
- 盈亏比 ``b = 平均盈利 r / 平均亏损 |r|``；没有亏损样本时 ``b`` 记为 ``None``；
- 样本不足（< ``MIN_PAIRED`` 笔已平仓）时**不输出结论**，由凯利向先验收缩。
"""

from __future__ import annotations

from dataclasses import dataclass, field

MIN_PAIRED = 10          # 已平仓笔数下限（低于此值只给参考值，不参与结论）
PRIOR_B = 2.0            # 没有亏损样本时的兜底盈亏比


@dataclass
class Trade:
    """一笔已平仓交易（FIFO 配对结果）。"""

    code: str
    name: str
    buy_date: str
    sell_date: str
    buy_price: float
    sell_price: float
    shares: float
    ret_pct: float

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name,
            "buy_date": self.buy_date, "sell_date": self.sell_date,
            "buy_price": self.buy_price, "sell_price": self.sell_price,
            "shares": self.shares, "ret_pct": self.ret_pct,
        }


@dataclass
class TradeStats:
    paired: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float | None = None
    avg_win_pct: float | None = None
    avg_loss_pct: float | None = None
    payoff_b: float | None = None
    open_buys: int = 0                  # 尚未平仓的买入笔数
    suff: bool = False                  # 样本是否足够下结论
    trades: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "paired": self.paired, "wins": self.wins, "losses": self.losses,
            "win_rate": self.win_rate, "avg_win_pct": self.avg_win_pct,
            "avg_loss_pct": self.avg_loss_pct, "payoff_b": self.payoff_b,
            "open_buys": self.open_buys, "sufficient": self.suff,
            "min_paired": MIN_PAIRED,
            "trades": [t.to_dict() for t in self.trades[-50:]],
        }


def pair_fifo(fills: list[dict]) -> tuple[list[Trade], int]:
    """按时间 FIFO 配对买卖，返回 ``(已平仓交易, 未平仓买入笔数)``。

    部分成交按数量拆分；卖出数量超过已买入数量时，超出部分忽略（回单不完整，
    不猜它对应哪笔买入）。
    """
    ordered = sorted(
        [f for f in (fills or []) if f.get("side") in ("buy", "sell")],
        key=lambda f: (str(f.get("date") or ""), str(f.get("time") or "")),
    )
    lots: dict[str, list[dict]] = {}
    trades: list[Trade] = []
    for f in ordered:
        code = str(f.get("code") or "")
        if not code:
            continue
        try:
            price = float(f.get("price") or 0)
            shares = float(f.get("shares") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0 or shares <= 0:
            continue
        if f.get("side") == "buy":
            lots.setdefault(code, []).append({
                "date": str(f.get("date") or ""), "price": price, "shares": shares,
                "name": str(f.get("name") or ""),
            })
            continue
        remaining = shares
        queue = lots.setdefault(code, [])
        while remaining > 1e-9 and queue:
            lot = queue[0]
            take = min(lot["shares"], remaining)
            trades.append(Trade(
                code=code, name=lot["name"] or str(f.get("name") or ""),
                buy_date=lot["date"], sell_date=str(f.get("date") or ""),
                buy_price=round(lot["price"], 3), sell_price=round(price, 3),
                shares=round(take, 2),
                ret_pct=round((price / lot["price"] - 1) * 100, 3),
            ))
            lot["shares"] -= take
            remaining -= take
            if lot["shares"] <= 1e-9:
                queue.pop(0)
    open_buys = sum(1 for q in lots.values() for lot in q if lot["shares"] > 1e-9)
    return trades, open_buys


def trade_stats(fills: list[dict], *, min_paired: int = MIN_PAIRED) -> TradeStats:
    """从成交回单统计胜率 / 平均盈亏 / 盈亏比。"""
    trades, open_buys = pair_fifo(fills)
    st = TradeStats(paired=len(trades), open_buys=open_buys, trades=trades)
    if not trades:
        return st
    wins = [t.ret_pct for t in trades if t.ret_pct > 0]
    losses = [t.ret_pct for t in trades if t.ret_pct <= 0]
    st.wins, st.losses = len(wins), len(losses)
    st.win_rate = round(len(wins) / len(trades), 4)
    if wins:
        st.avg_win_pct = round(sum(wins) / len(wins), 3)
    if losses:
        st.avg_loss_pct = round(sum(losses) / len(losses), 3)
    if wins and losses:
        st.payoff_b = round(st.avg_win_pct / abs(st.avg_loss_pct), 3) if st.avg_loss_pct else None
    st.suff = len(trades) >= min_paired
    return st


def kelly_inputs(fills: list[dict], *, min_paired: int = MIN_PAIRED) -> dict:
    """给 ``kelly.compute`` 用的输入：``{win_rate, samples, b}``。

    - ``win_rate`` / ``samples``：FIFO 配对后的胜率与已平仓笔数；
    - ``b``：盈亏比；无亏损样本或样本不足时返回 ``PRIOR_B``（2.0）。

    样本不足时不返回 ``None``——交给 ``kelly.compute`` 向先验收缩（它会标注
    ``sample=insufficient``），这样凯利仍然有数可算，但**不会装作有历史胜率**。
    """
    st = trade_stats(fills, min_paired=min_paired)
    if st.paired == 0:
        return {"win_rate": None, "samples": 0, "b": PRIOR_B}
    b = st.payoff_b if (st.suff and st.payoff_b) else PRIOR_B
    return {"win_rate": st.win_rate, "samples": st.paired, "b": round(float(b), 3)}