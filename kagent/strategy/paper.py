"""纸面账户（paper account）：让系统按自己的剧本模拟成交，拿真实样本学教训。

## 为什么要有它

「凯利需要胜率」这件事卡了两轮：用户还没有足够的真实成交，账本回放也要等行情走出来。
纸面账户把「按剧本执行」变成可累积的记录——每一笔都记下**当时是哪条规则让你买的**，
这样事后的亏损才能区分成：

- **模式内亏损**：规则内允许的止损，换一个样本大概率仍会发生 → 不该改规则；
- **被盘中走势欺骗**：规则给了信号，但骗线/开板/冲高回落 → 该收紧入场或加确认；
- **执行偏差**：系统说了但没按剧本做（超仓、追高、不止损）→ 该管执行；
- **运气**：信号与走势无关 → 两边都不该因此调参。

**这是本模块存在的唯一理由**：只记盈亏的话，「正确方法 + 坏样本」会被误判为「方法错了」。

## 硬边界（沿用 plan §0）

1. **不下单**：纸面账户只在本地模拟簿记，任何券商接口都不调用；
2. **T+1 规则与实盘一致**：当日买入的股份当日不可卖（复用 ``live/t1.py`` 的口径）；
3. **成本真实**：佣金（含最低 5 元）、印花税（卖出）、过户费、滑点全部计入，
   避免纸面收益虚高导致凯利把仓位放大；
4. **每一笔都带引用**：成交记录 ``plan_ref`` / ``playbook_action`` / ``regime``，
   没有引用的成交一律标 ``unattributed``，单独统计、不混进策略样本。

## 口径

- 现金 / 持仓 / 已实现盈亏 / 未实现盈亏 / 权益，逐笔结转；
- ``equity_curve`` 按交易日记录权益，供回撤与「教训」使用；
- 清仓（shares=0）时才实现盈亏并落一笔 ``ClosedTrade``——这是胜率与盈亏比的样本单元。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

# ---------------------------------------------------------------- 成本模型（A 股现状，默认值）
COMMISSION_RATE = 0.00025      # 佣金万 2.5
COMMISSION_MIN = 5.0           # 单笔最低 5 元
STAMP_DUTY_RATE = 0.0005       # 印花税（仅卖出）
TRANSFER_FEE_RATE = 0.00001    # 过户费（沪深两市均双边）
SLIPPAGE_BPS = 2.0             # 滑点（万分之一，按成交额）
LOT = 100                      # 一手 100 股

INITIAL_CASH = 1_000_000.0     # 默认初始资金（研究用整数，便于心算）

BUY = "buy"
SELL = "sell"


def fee_of(amount: float, side: str) -> float:
    """单笔交易成本（元）：佣金（含最低额）+ 印花税（卖出）+ 过户费。"""
    commission = max(amount * COMMISSION_RATE, COMMISSION_MIN)
    stamp = amount * STAMP_DUTY_RATE if side == SELL else 0.0
    transfer = amount * TRANSFER_FEE_RATE
    return round(commission + stamp + transfer, 2)


def lots_of(shares_affordable: float) -> int:
    """把「能买多少股」向下取整到整手。

    ⚠️ 不能用 ``n // LOT * LOT``：``9995/100.02`` 的商是 99.93，``99.93 // 100``
    直接是 0——只要现金买不满 100 手就会被误判成「一手都买不了」。
    正确做法是先对**股数**取整，再按整手截断。
    """
    n = int(max(0.0, shares_affordable))
    return n // LOT * LOT


@dataclass
class Position:
    code: str
    name: str
    shares: int = 0
    cost: float = 0.0            # 摊薄成本价（含买入费用）
    opened_at: str = ""          # 建仓日期（T+1 门控用）
    last_price: float = 0.0
    # 本轮持仓的累计卖出：部分止盈仍留在持仓里，清仓时聚合成一条 ClosedTrade。
    sold_shares: int = 0
    sold_cost: float = 0.0
    sold_pnl: float = 0.0
    sold_amount: float = 0.0
    # 一次性止盈档：T1 减半 / 破 MA5 减半确认过就不再重复卖出。
    t1_done: bool = False
    ma5_done: bool = False

    def market_value(self) -> float:
        return round(self.shares * (self.last_price or self.cost), 2)

    def unrealized_pnl(self) -> float:
        if self.shares <= 0:
            return 0.0
        return round((self.last_price or self.cost) * self.shares - self.cost * self.shares, 2)

    def to_dict(self) -> dict:
        return {"code": self.code, "name": self.name, "shares": self.shares,
                "cost": round(self.cost, 3), "opened_at": self.opened_at,
                "last_price": round(self.last_price, 3), "market_value": self.market_value(),
                "unrealized_pnl": self.unrealized_pnl()}


@dataclass
class Fill:
    """一笔纸面成交（带**归因引用**：这笔交易是由哪条规则/哪个计划触发的）。"""

    id: str
    date: str
    ts: str
    code: str
    name: str
    side: str
    price: float
    shares: int
    amount: float
    fee: float
    reason: str
    # 归因引用（缺一不可的上下文：没有引用就无法区分「模式内」与「被欺骗」）
    plan_ref: str = ""             # 计划标识 f"{code}:{date}"
    playbook_action: str = ""      # 当时的剧本动作（OPEN/SMALL/CONFIRM_ONLY...）
    regime: str = ""               # 当时的市场状态（STRUCTURE/ROTATION/...）
    signal_kind: str = ""          # 触发信号（PLAN_ENTRY / manual / stop / target ...）
    kelly_pct: float = 0.0         # 当时的凯利建议仓位（用于执行偏差比对）
    # D11-03：本次买入后该票持仓占权益的比例。归因用它判断仓位是否超出剧本预算
    # （SIZE_TOLERANCE）；旧实现让此字段恒为空，那条规则从未生效过。
    position_pct: float | None = None
    equity_before: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id, "date": self.date, "ts": self.ts, "code": self.code,
            "name": self.name, "side": self.side, "price": round(self.price, 3),
            "shares": self.shares, "amount": round(self.amount, 2), "fee": self.fee,
            "reason": self.reason, "plan_ref": self.plan_ref,
            "playbook_action": self.playbook_action, "regime": self.regime,
            "signal_kind": self.signal_kind, "kelly_pct": self.kelly_pct,
            "position_pct": self.position_pct,
            "equity_before": round(self.equity_before, 2),
        }


@dataclass
class ClosedTrade:
    """一次完整的买入→清仓（胜率与盈亏比的样本单元）。"""

    code: str
    name: str
    open_date: str
    close_date: str
    open_price: float
    close_price: float
    shares: int
    pnl: float                 # 已实现盈亏（扣费）
    ret_pct: float             # 相对成本的收益率（%）
    win: bool
    reason_open: str = ""
    reason_close: str = ""
    # 归因需要的上下文
    plan_ref: str = ""
    playbook_action: str = ""
    regime: str = ""
    kelly_pct: float = 0.0
    # D11-03：开仓时该票持仓占权益比例（执行偏差判定用）
    position_pct: float | None = None
    bars_held: int = 0

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "open_date": self.open_date,
            "close_date": self.close_date, "open_price": round(self.open_price, 3),
            "close_price": round(self.close_price, 3), "shares": self.shares,
            "pnl": round(self.pnl, 2), "ret_pct": round(self.ret_pct, 2), "win": self.win,
            "reason_open": self.reason_open, "reason_close": self.reason_close,
            "plan_ref": self.plan_ref, "playbook_action": self.playbook_action,
            "regime": self.regime, "kelly_pct": self.kelly_pct,
            "position_pct": self.position_pct, "bars_held": self.bars_held,
        }


class PaperAccount:
    """纸面账户：进程内状态 + 逐笔结转。线程安全的调用由上层（engine）负责。"""

    def __init__(self, initial_cash: float = INITIAL_CASH, *, name: str = "paper") -> None:
        self.name = name
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.positions: dict[str, Position] = {}
        self.fills: list[Fill] = []
        self.closed: list[ClosedTrade] = []
        self.equity_curve: list[dict] = []      # [{date, equity, cash, market_value}]
        self.realized_pnl = 0.0
        self._seq = 0
        self.created_at = datetime.now().isoformat(timespec="seconds")
        self.last_marks: dict[str, float] = {}

    # ---------------------------------------------------------------- 状态
    def equity(self) -> float:
        return round(self.cash + sum(p.market_value() for p in self.positions.values()), 2)

    def market_value(self) -> float:
        return round(sum(p.market_value() for p in self.positions.values()), 2)

    def position_pct(self, code: str) -> float:
        eq = self.equity()
        p = self.positions.get(code)
        return round(p.market_value() / eq, 4) if p and eq > 0 else 0.0

    def _next_id(self) -> str:
        self._seq += 1
        return f"PF-{datetime.now().strftime('%Y%m%d')}-{self._seq:04d}"

    # ---------------------------------------------------------------- 成交
    def buy(self, *, code: str, name: str, price: float, shares: int, date: str,
            reason: str = "", plan_ref: str = "", playbook_action: str = "",
            regime: str = "", signal_kind: str = "", kelly_pct: float = 0.0,
            position_pct: float | None = None,
            slippage_bps: float = SLIPPAGE_BPS) -> Fill | None:
        """买入（含滑点与费用）。资金不足或数量非法 → 返回 ``None``，绝不透支。

        :param position_pct: 本次买入后的**持仓占权益比例**（D11-03）。
            归因要用它来判断「仓位是否超出剧本给的预算」（``SIZE_TOLERANCE``）；
            旧实现让这个字段一直为空，导致那条判断规则从未生效。
        """
        shares = lots_of(shares)
        if shares <= 0 or price <= 0:
            return None
        exec_price = round(price * (1 + slippage_bps / 10000.0), 3)
        amount = round(exec_price * shares, 2)
        fee = fee_of(amount, BUY)
        total = round(amount + fee, 2)
        if total > self.cash + 1e-6:
            # 按可用资金缩减到整手，仍不足则放弃
            affordable = lots_of((self.cash - COMMISSION_MIN) / exec_price)
            if affordable <= 0:
                return None
            shares = affordable
            amount = round(exec_price * shares, 2)
            fee = fee_of(amount, BUY)
            total = round(amount + fee, 2)
            if total > self.cash + 1e-6:
                return None

        eq_before = self.equity()
        pos = self.positions.get(code)
        if pos is None:
            pos = Position(code=code, name=name, opened_at=date)
            self.positions[code] = pos
        new_cost = round((pos.cost * pos.shares + amount + fee) / (pos.shares + shares), 4)
        pos.shares += shares
        pos.cost = new_cost
        pos.last_price = exec_price
        pos.name = pos.name or name
        self.cash = round(self.cash - total, 2)

        f = Fill(id=self._next_id(), date=date, ts=datetime.now().isoformat(timespec="seconds"),
                 code=code, name=name, side=BUY, price=exec_price, shares=shares,
                 amount=amount, fee=fee, reason=reason, plan_ref=plan_ref,
                 playbook_action=playbook_action, regime=regime,
                 signal_kind=signal_kind, kelly_pct=kelly_pct, equity_before=eq_before,
                 position_pct=position_pct)
        self.fills.append(f)
        return f

    def sell(self, *, code: str, price: float, shares: int | None = None, date: str,
             reason: str = "", signal_kind: str = "", slippage_bps: float = SLIPPAGE_BPS,
             bars_held: int = 0) -> Fill | None:
        """卖出（含滑点与费用）。**调用方必须自行做 T+1 门控**（当日买入不可卖）。

        ``shares=None`` 表示清仓。
        """
        pos = self.positions.get(code)
        if pos is None or pos.shares <= 0 or price <= 0:
            return None
        n = pos.shares if shares is None else int(shares)
        n = min(n, pos.shares)
        n = lots_of(n) if n < pos.shares else pos.shares
        if n <= 0:
            return None
        exec_price = round(price * (1 - slippage_bps / 10000.0), 3)
        amount = round(exec_price * n, 2)
        fee = fee_of(amount, SELL)
        proceeds = round(amount - fee, 2)
        eq_before = self.equity()

        cost_basis = round(pos.cost * n, 2)
        pnl = round(proceeds - cost_basis, 2)
        self.cash = round(self.cash + proceeds, 2)
        self.realized_pnl = round(self.realized_pnl + pnl, 2)
        pos.sold_shares += n
        pos.sold_cost = round(pos.sold_cost + cost_basis, 2)
        pos.sold_pnl = round(pos.sold_pnl + pnl, 2)
        pos.sold_amount = round(pos.sold_amount + amount, 2)

        f = Fill(id=self._next_id(), date=date, ts=datetime.now().isoformat(timespec="seconds"),
                 code=code, name=pos.name, side=SELL, price=exec_price, shares=n,
                 amount=amount, fee=fee, reason=reason, plan_ref=f"{code}:{pos.opened_at}",
                 playbook_action="", regime="", signal_kind=signal_kind,
                 equity_before=eq_before)
        self.fills.append(f)

        remaining = pos.shares - n
        if remaining <= 0:
            # 部分止盈后清仓：用整轮持仓的累计成本 / 盈亏出一条 ClosedTrade，
            # 否则胜率、盈亏比和归因都只看最后一次卖出的那一小段。
            total_cost = pos.sold_cost
            total_pnl = pos.sold_pnl
            ret = (total_pnl / total_cost * 100) if total_cost else 0.0
            avg_close = round(pos.sold_amount / pos.sold_shares, 3) if pos.sold_shares else exec_price
            self.closed.append(ClosedTrade(
                code=code, name=pos.name, open_date=pos.opened_at, close_date=date,
                open_price=round(pos.cost, 3), close_price=avg_close, shares=pos.sold_shares,
                pnl=total_pnl, ret_pct=round(ret, 3), win=total_pnl > 0,
                reason_open=self._open_reason(code),
                reason_close=reason,
                plan_ref=f"{code}:{pos.opened_at}",
                playbook_action=self._open_action(code),
                regime=self._open_regime(code),
                kelly_pct=self._open_kelly(code),
                position_pct=self._open_position_pct(code),
                bars_held=bars_held,
            ))
            del self.positions[code]
        else:
            pos.shares = remaining
            pos.last_price = exec_price
        return f

    # ---- 开仓时的上下文（从买入成交里取，供归因使用） ----
    def _entry_buy(self, code: str) -> Fill | None:
        """当前这轮持仓的开仓成交（最近一笔买入）。

        一只票清仓后可能再次建仓；旧实现固定取第一笔买入，导致第二轮亏损
        却被归到第一轮的剧本 / 凯利 / 仓位。当前持仓永远由最近一笔买入建立。
        """
        for f in reversed(self.fills):
            if f.code == code and f.side == BUY:
                return f
        return None

    def _open_reason(self, code: str) -> str:
        f = self._entry_buy(code)
        return f.reason if f else ""

    def _open_action(self, code: str) -> str:
        f = self._entry_buy(code)
        return f.playbook_action if f else ""

    def _open_regime(self, code: str) -> str:
        f = self._entry_buy(code)
        return f.regime if f else ""

    def _open_kelly(self, code: str) -> float:
        f = self._entry_buy(code)
        return f.kelly_pct if f else 0.0

    def _open_position_pct(self, code: str) -> float | None:
        """首次买入时记录的持仓占比（D11-03）。"""
        f = self._entry_buy(code)
        return f.position_pct if f else None

    # ---------------------------------------------------------------- 盯市
    def mark(self, prices: dict[str, float]) -> None:
        """用最新价盯市（未实现盈亏随之变化）。"""
        for code, price in (prices or {}).items():
            pos = self.positions.get(code)
            if pos is not None and price and price > 0:
                pos.last_price = float(price)
                self.last_marks[code] = float(price)

    def snapshot_equity(self, date: str) -> dict:
        """记一条权益曲线点（同一天只保留最后一条）。"""
        row = {"date": date, "equity": self.equity(), "cash": round(self.cash, 2),
               "market_value": self.market_value(),
               "realized_pnl": round(self.realized_pnl, 2)}
        if self.equity_curve and self.equity_curve[-1]["date"] == date:
            self.equity_curve[-1] = row
        else:
            self.equity_curve.append(row)
        return row

    # ---------------------------------------------------------------- 汇总
    def max_drawdown(self) -> float:
        """权益曲线最大回撤（正数，0.12 = 12%）。"""
        peak, worst = 0.0, 0.0
        for row in self.equity_curve:
            eq = float(row.get("equity") or 0)
            peak = max(peak, eq)
            if peak > 0:
                worst = max(worst, (peak - eq) / peak)
        return round(worst, 4)

    def stats(self) -> dict:
        """统计口径：**始终基于全部已平仓样本**（D11-11）。

        与 :meth:`to_dict` 的展示截断无关——那边截的是「给人看的列表」，
        这里算的是「喂给凯利的样本」。两者混用会让胜率随展示窗口漂移。
        """
        closed = self.closed
        wins = [t for t in closed if t.win]
        losses = [t for t in closed if not t.win]
        win_rate = round(len(wins) / len(closed), 4) if closed else None
        avg_win = round(sum(t.ret_pct for t in wins) / len(wins), 3) if wins else None
        avg_loss = round(sum(t.ret_pct for t in losses) / len(losses), 3) if losses else None
        payoff = (round(avg_win / abs(avg_loss), 3)
                  if avg_win is not None and avg_loss not in (None, 0) else None)
        return {
            "initial_cash": self.initial_cash,
            "cash": round(self.cash, 2),
            "equity": self.equity(),
            "market_value": self.market_value(),
            "realized_pnl": round(self.realized_pnl, 2),
            "unrealized_pnl": round(sum(p.unrealized_pnl() for p in self.positions.values()), 2),
            "total_return_pct": round((self.equity() / self.initial_cash - 1) * 100, 2)
            if self.initial_cash else 0.0,
            "max_drawdown": self.max_drawdown(),
            "fills_n": len(self.fills),
            "closed_n": len(closed),
            "win_rate": win_rate,
            "avg_win_pct": avg_win,
            "avg_loss_pct": avg_loss,
            "payoff_b": payoff,
            "open_positions": [p.to_dict() for p in self.positions.values()],
        }

    def to_dict(self, *, fills_limit: int = 200, closed_limit: int = 100) -> dict:
        """可序列化视图（D11-11：展示截断与统计全量分离）。

        旧实现只截断列表、不告知截断——下游拿 ``closed``（最近 100 笔）去算
        胜率，就会在**统计时**把早期样本静默丢掉，凯利的样本永远只在最近
        100~200 笔的窗口里滚动。

        现在：

        - ``stats`` 始终基于**全部** ``self.closed`` / ``self.fills`` 计算；
        - ``*_truncated`` 与 ``total_*`` 明确标注列表是视图、总量是多少；
        - 需要全量时传 ``closed_limit=-1`` / ``fills_limit=-1``。
        """

        def _view(items: list, limit: int) -> list:
            return list(items) if limit is None or limit < 0 else items[-limit:]

        return {
            "name": self.name, "created_at": self.created_at,
            "stats": self.stats(),
            "positions": [p.to_dict() for p in self.positions.values()],
            "fills": [f.to_dict() for f in _view(self.fills, fills_limit)],
            "closed": [t.to_dict() for t in _view(self.closed, closed_limit)],
            "equity_curve": _view(self.equity_curve, 120),
            # 截断元数据：下游据此判断「看到的是视图还是全量」
            "total_fills": len(self.fills),
            "total_closed": len(self.closed),
            "closed_truncated": closed_limit is not None and closed_limit >= 0
            and len(self.closed) > closed_limit,
            "fills_truncated": fills_limit is not None and fills_limit >= 0
            and len(self.fills) > fills_limit,
            "stats_basis": "all",
        }

    def reset(self) -> None:
        self.__init__(self.initial_cash, name=self.name)
