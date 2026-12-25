"""纸面执行引擎（paper engine）：把「剧本」翻译成纸面成交，并把教训挂回策略层。

## 它做什么 / 不做什么

| 做 | 不做 |
|---|---|
| 按剧本动作决定「今天能不能买」 | 不下单、不接券商（plan §0-1） |
| 用可执行力 + 凯利仓位决定「买哪只、买多少」 | 不因纸面亏损自动改参数（lessons 只出提案） |
| 用日 K 触发止损/目标/破 MA5 等卖出规则 | 不做盘中逐笔撮合（不需要，日线已够归因） |
| 记 T+1 门控（当日买入当日不可卖） | 不碰真实账户的任何状态 |

## 买入判定（顺序即优先级）

1. 剧本动作是 ``HOLD_ONLY`` / ``NO_TRADE`` → 一律不买（**这是执行纪律，不是建议**）；
2. 计划 ``actionability.tradable == False`` 或 ``entry_unreachable`` → 不买（买不到/买到了也没赔率）；
3. 截至当日已持有该标的 → 不重复建仓（纸面账户每个标的最多一档仓）；
4. 当日买入数量受剧本预算约束：
   - ``OPEN``：最多 ``new_positions.count`` 只；
   - ``SMALL`` / ``CONFIRM_ONLY``：最多 1 只，且单票 ≤ ``single_pct``；
5. 单票金额 = ``凯利仓位 × 权益``，再被 ``single_pct`` 与现金双重截断；
6. 成交价用**当日收盘价**（收盘后执行；不假装能拿到盘中价）。

## 卖出判定（每交易日一次，T+1 门控后）

- 现价 ≤ 计划止损 → 清仓（``stop``）；
- 现价 ≥ T1 目标 → 减半（``target1``），T2 → 清仓；
- 收盘跌破 MA5 且浮盈 → 减半（``ma5``）；
- 剧本转为 ``HOLD_ONLY`` → 清仓（剧本说「只处理持仓」，纸面账户就不留新仓）。

## 与历史记录的关系

每次成交/平仓都会由 ``strategy.ledger`` 的快照与 ``memory.history`` 的回放一起参与统计——
纸面账户是**产生真实样本**的机器，而不是脱离系统独立跑的回测。
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime

from kagent.strategy import attribution as attr
from kagent.strategy import lessons as lesson_mod
from kagent.strategy import paper as paper_mod
from kagent.strategy import paper_store

_LOCK = threading.RLock()


def _ma5(bars: list[dict]) -> float:
    closes = [float(b.get("c") or 0) for b in bars[-5:]]
    closes = [c for c in closes if c > 0]
    return sum(closes) / len(closes) if closes else 0.0


@dataclass
class Engine:
    """纸面执行引擎（持有账户 + 当日已执行标记）。"""

    account: paper_mod.PaperAccount = field(default_factory=paper_mod.PaperAccount)
    last_run: str = ""
    last_action: str = ""
    # 最近一次执行的「为什么没买 / 买了什么」一句话解释（UI 直接显示）
    last_why: dict = field(default_factory=dict)
    runs: int = 0
    log: list = field(default_factory=list)     # 每次执行的决策摘要（可回查）
    memory: dict = field(default_factory=dict)   # 每只票的计划引用（止损/目标）
    # 当前交易日的累加状态：{as_of, action, buys, sells}。
    # 盘中价格会变，所以**同一天允许多次执行**（幂等的是「每天最多买一只」，
    # 不是「当天只跑一次」）；跨日后重置。
    _day: dict = field(default_factory=dict)

    def explain_idle(self, playbook: dict | None, plans: list[dict] | None = None) -> dict:
        """解释「为什么今天一笔没买」——而不是让用户自己从规则里反推。

        按买入判定的**同一优先级**给出首要原因，便于 UI 直接显示一句话。

        注意措辞要指向明确：**「可买」指剧本允许开仓 + 有可执行标的**，
        与决策卡里的「计划标的买不到」并不矛盾（后者说的是那几只龙头）。
        所以这里会点名替代候选，避免用户把「计划标的买不到」读成「今天不能买」。
        """
        pb = playbook or {}
        action = str(pb.get("action") or "")
        plans = plans or []
        alts = [a for a in ((pb.get("alternatives") or {}).get("items") or [])
                if float(a.get("score") or 0) > 0]
        alt_txt = ""
        if alts:
            names = "、".join(str(a.get("name") or a.get("code")) for a in alts[:2])
            alt_txt = f"同主线有 {len(alts)} 只候选（{names}{'等' if len(alts) > 2 else ''}）"

        if action in ("HOLD_ONLY", "NO_TRADE"):
            return {"code": "PLAYBOOK_FORBID", "blocked": True,
                    "text": f"剧本动作「{pb.get('action_label') or action}」明确不开新仓 → 纸面账户一笔不买"}
        tradable = [p for p in plans if (p.get("actionability") or {}).get("tradable")
                    and not (p.get("actionability") or {}).get("entry_unreachable")]
        if not tradable:
            return {"code": "NOTHING_TRADABLE", "blocked": True,
                    "text": "没有可执行的标的（全部封死涨停或买点区间不可达）→ 不假装买到"}
        if all(str(p.get("code")) in self.account.positions for p in tradable):
            return {"code": "ALREADY_HELD", "blocked": True,
                    "text": "可执行标的都已持有 → 不重复建仓"}
        sold_today = set(self._day.get("sold_codes") or [])
        if all(str(p.get("code")) in sold_today for p in tradable):
            names = "、".join(str(p.get("name")) for p in tradable[:2])
            return {"code": "SOLD_TODAY", "blocked": True,
                    "text": f"今天已卖出 {names} → 同日不反手买回，等下一交易日再判断"}
        budget = dict(pb.get("new_positions") or {})
        remaining = int(budget.get("count") or 0) - int(self._day.get("buys") or 0)
        if remaining <= 0:
            return {"code": "BUDGET_USED", "blocked": True,
                    "text": f"今天的开仓预算（{budget.get('count')} 只）已用完"}
        if float(budget.get("single_pct") or 0) <= 0:
            return {"code": "ZERO_BUDGET", "blocked": True,
                    "text": "剧本给的单票预算为 0（市场状态或门控把仓位压到了 0）"}

        # 可买：说清「买什么」——计划标的 vs 替代候选，别让用户以为两边打架
        blocked_plans = [p.get("name") for p in plans
                         if not (p.get("actionability") or {}).get("tradable")
                         or (p.get("actionability") or {}).get("entry_unreachable")]
        names = "、".join(str(p.get("name")) for p in tradable[:2])
        if blocked_plans:
            text = (f"计划标的{'、'.join(str(x) for x in blocked_plans[:2])}买不到；"
                    f"但{alt_txt or f'{names} 可执行'}"
                    f" → 下一次执行会按剧本开 1 只")
            tag = "计划标的买不到，但可买替代"
        else:
            text = f"{names} 可执行 → 下一次执行会按剧本开仓"
            tag = "当前可买"
        return {"code": "READY", "blocked": False, "text": text, "tag": tag}

    # ---------------------------------------------------------------- 主流程
    def run_day(self, *, as_of: str, prices: dict[str, float],
                plans: list[dict], playbook: dict | None, bars_fn,
                positions_meta: dict | None = None) -> dict:
        """执行一个交易日（幂等：同日重复调用只记一次）。

        :param prices: ``{code: 现价}``
        :param plans: 行动台的标的计划（含 actionability / kelly / entry / stop / target）
        :param playbook: 今日决策卡（action / new_positions / single_pct）
        :param bars_fn: ``code -> 升序日 K``（含 as_of 当日）
        """
        with _LOCK:
            if self._day.get("as_of") != as_of:
                self._day = {"as_of": as_of, "buys": 0, "sells": 0, "sold_codes": []}
            action = str((playbook or {}).get("action") or "")
            sells = self._sell_pass(as_of=as_of, prices=prices, plans=plans, bars_fn=bars_fn,
                                    action=action)
            buys = self._buy_pass(as_of=as_of, prices=prices, plans=plans,
                                  playbook=playbook or {})
            self.account.mark(prices)
            equity = self.account.snapshot_equity(as_of)
            for p in plans:
                # 合并而非覆盖：买入时记下的 budget_pct 不能被计划元数据冲掉
                self.memory.setdefault(str(p.get("code")), {}).update({
                    "stop": (p.get("stop") or {}).get("price"),
                    "t1": (p.get("target") or {}).get("t1"),
                    "t2": (p.get("target") or {}).get("t2"),
                    "plan_ref": f"{p.get('code')}:{as_of}",
                    "regime": ((playbook or {}).get("regime") or {}).get("state"),
                    "action": action,
                })
            self.last_run = as_of
            self.last_action = action
            if buys:
                self.last_why = {"code": "BOUGHT", "blocked": False,
                                 "text": f"按剧本 {action} 买入 {len(buys)} 只：" +
                                         "、".join(f.name for f in buys)}
            else:
                self.last_why = self.explain_idle(playbook, plans)
            self.runs += 1
            self._day["buys"] += len(buys)
            self._day["sells"] += len(sells)
            entry = {"as_of": as_of, "action": action, "buys": len(buys), "sells": len(sells),
                     "equity": equity["equity"], "at": datetime.now().isoformat(timespec="seconds")}
            self.log = (self.log + [entry])[-120:]
            return {"ok": True, "as_of": as_of, "action": action,
                    "buys": [f.to_dict() for f in buys],
                    "sells": [f.to_dict() for f in sells], "equity": equity}

    # ---------------------------------------------------------------- 卖
    def _sell_pass(self, *, as_of: str, prices: dict[str, float], plans: list[dict],
                   bars_fn, action: str) -> list:
        out = []
        plan_by = {str(p.get("code")): p for p in plans or []}
        for code, pos in list(self.account.positions.items()):
            # T+1：当日买入当日不可卖（与 live/t1.py 同口径）
            if pos.opened_at == as_of:
                continue
            price = float(prices.get(code) or pos.last_price or 0)
            if price <= 0:
                continue
            # 计划是「昨天定的」，今天的 plans 里可能已经没有它 → 用建仓时记下的引用
            meta = {"stop": None, "t1": None, "t2": None, **dict(self.memory.get(code) or {})}
            plan = plan_by.get(code) or {}
            stop = (plan.get("stop") or {}).get("price") or meta.get("stop")
            t1 = (plan.get("target") or {}).get("t1") or meta.get("t1")
            t2 = (plan.get("target") or {}).get("t2") or meta.get("t2")
            reason = ""
            shares = None
            rule = ""
            if stop and price <= float(stop):
                reason = f"跌破计划止损 {float(stop):.2f}"
                rule = "stop"
            elif t2 and price >= float(t2):
                reason = f"触及 T2 目标 {float(t2):.2f}，清仓"
                rule = "t2"
            elif t1 and price >= float(t1) and not pos.t1_done:
                rule = "t1"
                half = max(paper_mod.LOT, paper_mod.lots_of(pos.shares / 2))
                if half >= pos.shares:
                    reason = f"触及 T1 目标 {float(t1):.2f}，清仓（一手无法再拆半）"
                else:
                    reason = f"触及 T1 目标 {float(t1):.2f}，减半"
                    shares = half
            elif action == "HOLD_ONLY":
                reason = "剧本转为「只处理持仓」，不留新仓"
                rule = "hold_only"
            else:
                bars = bars_fn(code) or []
                ma5 = _ma5(bars)
                if ma5 and price < ma5 and price > pos.cost and not pos.ma5_done:
                    rule = "ma5"
                    half = max(paper_mod.LOT, paper_mod.lots_of(pos.shares / 2))
                    if half >= pos.shares:
                        reason = f"收盘跌破 MA5 {ma5:.2f} 且仍有浮盈，清仓（一手无法再拆半）"
                    else:
                        reason = f"收盘跌破 MA5 {ma5:.2f} 且仍有浮盈，减半"
                        shares = half
            if not reason:
                continue
            f = self.account.sell(code=code, price=price, shares=shares, date=as_of,
                                  reason=reason, signal_kind="rule_exit")
            if f:
                out.append(f)
                # 同一档位只确认一次：同一天多轮执行、以及后续交易日都不因
                # 「价格仍 ≥ T1 / 仍 < MA5」反复减半直至清仓。
                if rule == "t1":
                    pos.t1_done = True
                elif rule == "ma5":
                    pos.ma5_done = True
                sold_codes = self._day.setdefault("sold_codes", [])
                if code not in sold_codes:
                    sold_codes.append(code)
        return out

    # ---------------------------------------------------------------- 买
    def _buy_pass(self, *, as_of: str, prices: dict[str, float], plans: list[dict],
                  playbook: dict) -> list:
        action = str(playbook.get("action") or "")
        if action in ("HOLD_ONLY", "NO_TRADE"):
            return []    # 执行纪律：剧本说别开仓，就一笔都不买
        budget = dict(playbook.get("new_positions") or {})
        max_n = int(budget.get("count") or 0)
        # 今天已经买过几只：跨「当天多次执行」累计，保证「每天最多买 N 只」
        max_n -= int(self._day.get("buys") or 0)
        single_pct = float(budget.get("single_pct") or 0.0)
        if action == "CONFIRM_ONLY":
            max_n = min(max_n, 1) if max_n else 0
        if max_n <= 0:
            return []
        equity = self.account.equity()
        sold_today = set(self._day.get("sold_codes") or [])
        out = []
        for p in plans or []:
            if len(out) >= max_n:
                break
            code = str(p.get("code") or "")
            if not code or code in self.account.positions or code in sold_today:
                continue
            ex = p.get("actionability") or {}
            if not ex.get("tradable") or ex.get("entry_unreachable"):
                continue      # 买不到 / 区间不可达 → 不假装买到
            price = float(prices.get(code) or p.get("close") or 0)
            if price <= 0:
                continue
            kelly_pct = float((p.get("kelly") or {}).get("pct") or 0.0)
            target_pct = min(kelly_pct, single_pct) if single_pct > 0 else 0.0
            if target_pct <= 0:
                continue
            cash_budget = min(self.account.cash, equity * target_pct)
            shares = paper_mod.lots_of(cash_budget / price)
            if shares <= 0:
                continue
            # D11-03：记录**实际**持仓占比（成交额 / 权益），供归因判断是否超预算。
            # 用 shares×price 而非 cash_budget：整手截断后实际占比可能明显低于预算。
            actual_pct = round(shares * price / equity, 4) if equity > 0 else None
            f = self.account.buy(
                code=code, name=str(p.get("name") or ""), price=price, shares=shares,
                date=as_of,
                reason=f"剧本 {action}：{p.get('stance') or ''}｜凯利 {kelly_pct:.0%}",
                plan_ref=f"{code}:{as_of}", playbook_action=action,
                regime=str((playbook.get("regime") or {}).get("state") or ""),
                signal_kind="plan_entry", kelly_pct=kelly_pct,
                position_pct=actual_pct,
            )
            # 剧本预算随成交一起记下：归因时需要「当时的预算」才能判超仓
            self.memory.setdefault(code, {})["budget_pct"] = single_pct
            if f:
                out.append(f)
        return out

    # ---------------------------------------------------------------- 归因与教训
    def review(self, *, plans_history: dict | None = None, bars_fn=None,
               limit_pct_fn=None) -> dict:
        """对全部已平仓交易做归因，并生成教训提案。"""
        plans_history = plans_history or {}
        verdicts: list[attr.TradeVerdict] = []
        for t in self.account.closed:
            d = t.to_dict()
            plan = plans_history.get(d.get("plan_ref") or "")
            bars = (bars_fn(t.code) if bars_fn else []) or []
            entry_bar = None
            after: list[dict] = []
            for i, b in enumerate(bars):
                if str(b.get("d")) == t.open_date:
                    entry_bar = b
                    after = bars[i:]
                    break
            limit_pct = limit_pct_fn(t.code, t.name) if limit_pct_fn else 10.0
            # D11-03：把当年该票的剧本预算传给归因，SIZE_TOLERANCE 才真正生效
            budget_pct = float((self.memory.get(t.code) or {}).get("budget_pct") or 0) or None
            verdicts.append(attr.judge(d, plan=plan, entry_bar=entry_bar,
                                       bars_after=after, limit_pct=limit_pct,
                                       budget_pct=budget_pct))
        summary = attr.summarize(verdicts)
        return {"summary": summary, "lessons": lesson_mod.build_lessons(summary)}


# ---------------------------------------------------------------- 进程级单例
_engine: Engine | None = None
_load_warning = ""
_save_warning = ""


def _dc_from(cls, raw):
    """只取 dataclass 字段，忽略展示视图带来的派生字段。"""
    if not isinstance(raw, dict):
        raise paper_store.PaperStateError(f"{cls.__name__} 不是对象")
    allowed = {f.name for f in fields(cls)}
    try:
        return cls(**{k: raw[k] for k in allowed if k in raw})
    except (TypeError, ValueError) as exc:
        raise paper_store.PaperStateError(f"{cls.__name__} 状态非法：{exc}") from exc


def engine_to_state(eng: Engine) -> dict:
    """完整快照（不能用 PaperAccount.to_dict：那是截断后的展示视图）。"""
    acct = eng.account
    return {
        "schema": paper_store.SCHEMA,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "account": {
            "name": acct.name,
            "created_at": acct.created_at,
            "initial_cash": acct.initial_cash,
            "cash": acct.cash,
            "realized_pnl": acct.realized_pnl,
            "seq": acct._seq,
            "last_marks": dict(acct.last_marks),
            "equity_curve": list(acct.equity_curve),
            "positions": {code: asdict(pos) for code, pos in acct.positions.items()},
            "fills": [asdict(f) for f in acct.fills],
            "closed": [asdict(t) for t in acct.closed],
        },
        "engine": {
            "last_run": eng.last_run,
            "last_action": eng.last_action,
            "last_why": dict(eng.last_why),
            "runs": eng.runs,
            "log": list(eng.log),
            "memory": dict(eng.memory),
            "day": dict(eng._day),
        },
    }


def engine_from_state(doc: dict) -> Engine:
    """从完整快照恢复；结构不完整就抛 PaperStateError，绝不静默归零。"""
    raw = doc.get("account") if isinstance(doc, dict) else None
    if not isinstance(raw, dict):
        raise paper_store.PaperStateError("状态文件缺少 account")
    if "cash" not in raw or "initial_cash" not in raw:
        raise paper_store.PaperStateError("账户缺少 cash / initial_cash")
    try:
        acct = paper_mod.PaperAccount(
            float(raw["initial_cash"]), name=str(raw.get("name") or "paper")
        )
        acct.cash = float(raw["cash"])
        acct.created_at = str(raw.get("created_at") or acct.created_at)
        acct.realized_pnl = float(raw.get("realized_pnl") or 0.0)
        acct._seq = int(raw.get("seq") or 0)
        acct.equity_curve = list(raw.get("equity_curve") or [])
        acct.last_marks = {str(k): float(v) for k, v in (raw.get("last_marks") or {}).items()}
        acct.positions = {
            str(code): _dc_from(paper_mod.Position, pos)
            for code, pos in (raw.get("positions") or {}).items()
        }
        acct.fills = [_dc_from(paper_mod.Fill, f) for f in (raw.get("fills") or [])]
        acct.closed = [_dc_from(paper_mod.ClosedTrade, t) for t in (raw.get("closed") or [])]
    except paper_store.PaperStateError:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise paper_store.PaperStateError(f"账户状态非法：{exc}") from exc
    meta = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    return Engine(
        account=acct,
        last_run=str(meta.get("last_run") or ""),
        last_action=str(meta.get("last_action") or ""),
        last_why=dict(meta.get("last_why") or {}),
        runs=int(meta.get("runs") or 0),
        log=list(meta.get("log") or []),
        memory=dict(meta.get("memory") or {}),
        _day=dict(meta.get("day") or {}),
    )


def persist_engine(eng: Engine | None = None) -> bool:
    """原子保存单例（或指定 Engine）；失败不抛，留 warning 给 /paper 展示。"""
    global _save_warning
    target = eng if eng is not None else _engine
    if target is None:
        return False
    try:
        with _LOCK:
            paper_store.save_state(engine_to_state(target))
        _save_warning = ""
        return True
    except Exception as exc:  # noqa: BLE001 - 纸面执行不应因落盘失败而中断
        _save_warning = f"纸面账户保存失败：{type(exc).__name__}: {exc}"
        return False


def state_warning() -> str | None:
    return _load_warning or _save_warning or None


def _load_engine() -> Engine:
    global _load_warning
    try:
        doc = paper_store.load_state()
        if doc is None:
            return Engine()
        return engine_from_state(doc)
    except Exception as exc:  # noqa: BLE001 - 损坏隔离后继续可用，但必须可见
        _load_warning = f"纸面账户状态不可读：{exc}"
        try:
            q = paper_store.quarantine()
            if q:
                _load_warning += f"（已隔离为 {q}）"
        except OSError as q_exc:
            _load_warning += f"（隔离失败：{q_exc}）"
        return Engine()


def get_engine() -> Engine:
    global _engine
    with _LOCK:
        if _engine is None:
            _engine = _load_engine()
        return _engine


def reset_engine(initial_cash: float = paper_mod.INITIAL_CASH) -> Engine:
    """重置纸面账户（保留当前资金规模）。"""
    global _engine, _load_warning
    with _LOCK:
        _engine = Engine(account=paper_mod.PaperAccount(initial_cash))
        _load_warning = ""
        saved = _engine
    persist_engine(saved)
    return saved


def _reset_for_tests() -> None:
    global _engine, _load_warning, _save_warning
    with _LOCK:
        _engine = None
        _load_warning = ""
        _save_warning = ""
        paper_store.remove()


__all__ = [
    "Engine", "engine_to_state", "engine_from_state", "persist_engine",
    "state_warning", "get_engine", "reset_engine",
]
