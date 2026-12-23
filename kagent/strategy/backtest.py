"""历史回测（D11-01）：把「今天用的这套规则」放到过去的每一天重放一遍。

## 为什么必须有它

项目里所有阈值——结构判定的 80/60/3500、regime 的四因子权重、凯利的先验 0.35、
动作分档的 30%/10%——**从来没有在任何历史数据上被验证过**。它们全部是「先验值」，
而它们直接决定仓位。没有回测，「这个参数好不好」就永远是一个无法回答的问题。

## 设计原则（和别处保持一致）

1. **复用生产规则，不另写一套**：``classify_regime`` / ``gating.gate`` /
   ``kelly.compute`` / ``action_of`` 全部直接调用，回测结果才和生产同口径；
2. **不猜成交**：买点是否成交沿用 ``ledger.resolve_plan`` 的口径
   （T+1 最低价 ≤ 买点上沿才算成交），并带出 ``fill_quality``；
3. **不知道就说不知道**：某天因子取不到 → 该天 ``skipped`` 并记原因，
   不拿 0 分冒充；
4. **结果可复现**：纯函数，输入是「按日期排好的日线 + 每日盘面」，输出是
   逐日记录 + 汇总；不读网络、不读全局状态。

## 输入约定

``days``：升序的交易日列表，每项::

    {
      "date": "2026-11-25",
      "breadth": {"up": 3200, "down": 1900, "n": 5500, "limit_up": 62,
                  "limit_down": 3, "fail_limit": 10, "up_ratio": 0.63},
      "persist_ratio": 0.4,        # 可缺省
      "concentration": 0.35,       # 可缺省
      "streak_max": 2,             # 可缺省
      "dominance": 0.3,            # 可缺省
      "prev_limit_up": 55,         # 可缺省
      "cards": [{"id": "J1", "stance": "OBSERVE", "confidence": 0.4, "title": ""}],
      "plans": [{"code": "600519", "name": "X",
                 "entry": {"zone": [10.0, 10.5]}, "stop": {"pct": -6.0}}],
      "bars": {"600519": [{"d": "2026-11-25", "o": 10.2, "h": ..., "l": ...,
                           "c": ..., "v": ...}]},
    }

## 输出

- ``per_day``：每天的 regime 档位、门控结论、建议总仓、逐票是否成交与 T+1/T+3/T+5 收益；
- ``summary``：交易数、胜率、期望（以 R 计）、累计收益、最大回撤、按 regime 分组的胜率；
- ``calibration``：``weight_sensitivity`` 的汇总——哪些权重最该被回测。

**这是「离线研究」工具，不属于实盘链路**：它不下单、不写记忆、不影响任何运行时状态。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.strategy import gating, kelly, ledger, playbook, regime

OFFSETS = (1, 3, 5)
MIN_DAYS = 20            # 少于这么多有效交易日，结论只算「参考」，不冒充统计显著


@dataclass
class DayResult:
    """单个回测日的结果。"""

    date: str
    regime: str = ""
    regime_score: float = 0.0
    gate: str = ""
    max_total: float = 0.0
    action: str = ""
    status: str = "ok"            # ok | skipped
    reason: str = ""
    signals: list = field(default_factory=list)
    #: 当天的标的是谁选的（``proxy`` / ``judgement`` / ``empty``）——D15-01
    source: str = ""
    #: 当日来源给出的计划笔数（``n_judged`` 的分子来源）——D15-14
    n_plans: int = 0

    def to_dict(self) -> dict:
        return {
            "date": self.date, "regime": self.regime, "regime_score": self.regime_score,
            "gate": self.gate, "max_total": self.max_total, "action": self.action,
            "status": self.status, "reason": self.reason, "signals": self.signals,
            "source": self.source, "n_plans": self.n_plans,
        }


def _bars_upto(bars: list[dict], date: str) -> list[dict]:
    """取到 ``date``（含）为止的日线。

    ⚠️ 只用于**决策输入**（算因子、定买点）。判定「T+1 是否成交 / T+N 收益」
    必须用 ``date`` **之后**的真实日线——否则整轮回测永远 ``pending``，
    那才是真正的「看起来跑了、其实什么都没算」。
    """
    return [b for b in (bars or []) if str(b.get("d") or "") <= date]


def _bars_for_resolution(bars: list[dict], date: str) -> list[dict]:
    """用于**兑现判定**的日线：包含 date 之后的真实未来（这是回测的本质）。

    「未来函数」的正确含义是：**决策时**不得看到未来；而兑现判定必须看到未来，
    否则就不是回测，只是把信号原样抄回来。
    """
    return list(bars or [])


def _signal_outcome(plan: dict, bars: list[dict], date: str,
                    hold_days: int = 1, entry_mode: str = "limit") -> dict:
    """按 ledger 口径判定这一笔：是否成交 + 是否止损 + T+1/3/5 收益 + 撮合可信度。

    ⚠️ 止损必须**一起传下去**（P0-1）：只传 ``zone`` 时 ``resolve_plan`` 没有
    止损价，退化成「收盘对收盘」，盘中已经止损出局的票会被记成「拿到收盘」。
    实测 257 个交易日里 219 笔（43.6%）的 T+1 最低价击穿止损，全被这样记成
    胜/负——不传止损，回测的胜率与回撤都不成立。
    """
    zone = ((plan.get("entry") or {}).get("zone") or [])
    try:
        zone = [float(x) for x in zone[:2]]
    except (TypeError, ValueError):
        zone = []
    # 止损价：计划里可能写成 ``stop.price``（行动台契约）或直接 ``stop`` 数值
    stop = plan.get("stop")
    stop_price = 0.0
    if isinstance(stop, dict):
        stop_price = float(stop.get("price") or 0)
        if stop_price <= 0 and zone:
            pct = float(stop.get("pct") or 0)
            if pct < 0:                       # pct 是负数（如 -8.0）
                stop_price = round(zone[1] * (1 + pct / 100), 3)
    elif stop is not None:
        try:
            stop_price = float(stop)
        except (TypeError, ValueError):
            stop_price = 0.0
    row = {
        "as_of": date, "ref_id": f"{plan.get('code')}:{date}",
        "code": plan.get("code"), "name": plan.get("name"),
        "zone": zone or None, "tradable": True,
        "stop": stop_price or None,
        "pre_close": plan.get("close"),      # 判「T+1 是不是涨停」用的昨收
        "exec_level": (plan.get("actionability") or {}).get("level"),
    }
    if len(zone) != 2:
        return {"code": plan.get("code"), "name": plan.get("name"), "status": "skipped",
                "note": "缺买点区间", "fill_quality": "", "returns": {}}
    out = ledger.resolve_plan(row, bars, hold_days=hold_days, entry_mode=entry_mode)
    return {"code": plan.get("code"), "name": plan.get("name"),
            "status": out.status, "note": out.note,
            # 模板类型透传：没有它，回测报告无法回答「这些成交是哪个模板给的」
            "setup_kind": plan.get("kind") or "",
            # D15-16：把模板分（Setup.score，0~100）也带进信号 —— H-007 要验
            # 「score 高的票是不是净 R 更高」。此前 plan 里有，signal 里没存。
            "score": plan.get("score"),
            "fill_quality": out.fill_quality,
            "assumption_gap": out.assumption_gap,
            "returns": {str(k): v for k, v in out.returns.items()},
            "win": out.win,
            "stop_hit": out.stop_hit, "gap_through_stop": out.gap_through_stop,
            "target_hit": out.target_hit,
            "exit_day": out.exit_day, "exit_reason": out.exit_reason}


def run_backtest(
    days: list[dict],
    *,
    prior_win_rate: float = kelly.PRIOR_WIN_RATE,
    b: float = 2.0,
    kelly_fraction: float = kelly.DEFAULT_FRACTION,
    benchmarks: dict[str, dict[str, float]] | None = None,
    hold_days: int = 1,
    entry_mode: str = "limit",
    entry_mode_override: str = "",
    cost_bps: float = 0.0,
    commission_bps: float = 0.0,
    stamp_bps: float = 0.0,
    plan_source: dict | None = None,
) -> dict:
    """逐日重放「regime → 门控 → 凯利 → 动作」并统计兑现。

    :param days: 升序交易日（见模块文档）。
    :param prior_win_rate: 回测里凯利用的胜率（默认保守先验——**故意不用回测自身
        的结果**，否则就是样本内自欺）。
    :param b: 盈亏比假设（目标几倍 R）。
    :param kelly_fraction: 凯利折扣。
    :param benchmarks: ``{date: {code: 次日收益%}}``——对照基准（如涨停池等权、
        全 A 等权）。只统计**策略真的成交了**的那些日子，保证两边同口径。
    :param hold_days: 持有窗口（默认 T+1）。>1 时会用到止损/止盈的逐日判定。
    :param entry_mode: ``limit``（回踩挂单）| ``open``（T+1 开盘价买入）。
    :param cost_bps: **单边**滑点（基点 1/10000）。0 = 不建模（默认，保持历史可比）。
    :param commission_bps: 单边佣金（基点）。
    :param stamp_bps: 卖出印花税（基点）。
    :param plan_source: 口径元信息 ``{kind, label, data_gaps?}``，由调用方
        （``build_days`` 的一方）传入，原样进 ``summary["plan_source"]``。
        不给时从 ``days[0]["source"]`` 推断。
    :return: ``{per_day, summary, calibration}``
    """
    per_day: list[DayResult] = []
    sens_samples: list[dict] = []
    cost = _CostModel(cost_bps=cost_bps, commission_bps=commission_bps,
                      stamp_bps=stamp_bps)

    for day in sorted(days or [], key=lambda d: str(d.get("date") or "")):
        date = str(day.get("date") or "")
        day_source = str(day.get("source") or "")
        breadth = day.get("breadth") or {}
        try:
            rg = regime.classify_regime(
                breadth,
                persist_ratio=day.get("persist_ratio"),
                concentration=day.get("concentration"),
                streak_max=day.get("streak_max"),
                dominance=day.get("dominance"),
                prev_limit_up=day.get("prev_limit_up"),
            )
        except Exception as exc:  # noqa: BLE001 - 单日失败不中断整轮回放
            per_day.append(DayResult(date=date, status="skipped",
                                     reason=f"regime 判定失败：{type(exc).__name__}: {exc}",
                                     source=day_source))
            continue

        sens_samples.append({"date": date, **rg.factors})
        gate_obj = gating.gate(day.get("cards") or [])
        max_total = round(max(0.0, rg.max_total * gate_obj.factor), 3)
        plans = day.get("plans") or []
        action = playbook.action_of(max_total, can_open=rg.can_open_new and gate_obj.factor > 0,
                                    tradable_plans=len(plans))

        dr = DayResult(date=date, regime=rg.state, regime_score=rg.score,
                       gate=gate_obj.verdict, max_total=max_total, action=action,
                       source=day_source, n_plans=len(plans))
        if rg.state == regime.REGIME_DATA_MISSING:
            dr.status = "skipped"
            dr.reason = "证据不足（可用因子 <2），无仓位可分配"
            per_day.append(dr)
            continue

        # 逐票：先按凯利给权重，再按 T+1 判定成交
        caps: list[float] = []
        for p in plans:
            stop_pct = abs(float((p.get("stop") or {}).get("pct") or 0)) / 100.0
            if stop_pct <= 0:
                stop_pct = 0.08
            k = kelly.compute(stop_pct=stop_pct, b=b, p_win=prior_win_rate, samples=0,
                              cap=0.20, regime_budget=rg.max_total,
                              confidence=rg.confidence, fraction=kelly_fraction)
            caps.append(k.pct)
        total_cap = sum(caps) or 1.0
        budget = min(max_total, total_cap)
        for p, cap in zip(plans, caps):
            weight = round(cap / total_cap * budget, 4) if total_cap > 0 else 0.0
            if weight <= 0:
                continue
            # 决策在这天做（只用当日及以前的数据）；兑现判定用之后真实走出的行情
            bars = _bars_for_resolution((day.get("bars") or {}).get(str(p.get("code"))) or [],
                                        date)
            # D15-19：plan 自带 entry_mode（judgement 的 plan 恒为 limit）会盖掉
            # run_backtest 的 entry_mode 参数 —— 所以 H-009 要测「改 open」时
            # 必须有一个显式 override。
            plan_entry_mode = (entry_mode_override
                               or str(p.get("entry_mode") or entry_mode))
            sig = _signal_outcome(p, bars, date, hold_days=hold_days,
                                   entry_mode=plan_entry_mode)
            sig["weight"] = weight
            stop_pct = abs(float((p.get("stop") or {}).get("pct") or 0)) / 100.0 or 0.08
            # ⚠️ 顺序硬要求：**毛 R 必须在扣成本之前算**。
            # ``_CostModel.apply`` 是**原地**改 ``returns`` 的，先扣再算毛 R
            # 会让 r_multiple 与 r_multiple_net 完全相同（实测踩到：335 笔
            # 扣费前后期望都是 −0.0055R，成本看似生效、实则只扣了一次且扣错了口径）。
            r1 = (sig.get("returns") or {}).get("1")
            # D15-14：``r_multiple`` = **逐笔 R**（离场收益 / 止损幅度），不再乘 weight。
            # 此前乘了 weight（均值 0.059）→ 「净 −0.0067R」被拿去和 0.41% 的来回
            # 成本比，两个口径不同尺度（逐笔实际是 −0.10R）。组合贡献另存
            # ``weighted_r``，汇总里两份都给。
            per_trade_r = (float(r1) / 100.0) / stop_pct if r1 is not None else None
            sig["r_multiple"] = round(per_trade_r, 4) if per_trade_r is not None else None
            sig["weighted_r"] = round(weight * per_trade_r, 4) if per_trade_r is not None else None
            # 把**毛**离场收益也存一份：``exit_return`` 读的是 ``returns``，
            # 而 ``apply`` 是原地扣费的 —— 不存这一份，汇总里的「毛均收益」
            # 会等于「净均收益」（实测踩到：per_trade_raw_pct 与 net 全同为 -0.0569）。
            sig["exit_return_gross"] = exit_return(sig)
            # 成本：只对**真成交**的样本扣，且扣在收益上（不是扣在 R 上），
            # 这样「未成交/未平仓」不会被成本误伤。
            sig["cost_pct"] = cost.apply(sig.get("returns") or {})
            # 以 R 计的收益（扣费后）：离场日收益 / 止损幅度
            rc = _net_exit_return(sig)
            per_trade_r_net = (float(rc) / 100.0) / stop_pct if rc is not None else None
            sig["r_multiple_net"] = round(per_trade_r_net, 4) if per_trade_r_net is not None else None
            sig["weighted_r_net"] = (round(weight * per_trade_r_net, 4)
                                     if per_trade_r_net is not None else None)
            dr.signals.append(sig)
        per_day.append(dr)

    src_meta = plan_source or _infer_source(days)
    return {
        "per_day": [d.to_dict() for d in per_day],
        "summary": {**summarize(per_day),
                    "vs_benchmark": compare_benchmark(per_day, benchmarks),
                    "plan_source": {**src_meta,
                                    "cost_model": cost.describe()}},
        "calibration": _summarize_sensitivity(sens_samples),
    }


# ---------------------------------------------------------------- 成本模型（D15-03）


@dataclass(frozen=True)
class _CostModel:
    """来回成本（% 收益口径）。

    不加成本的百分比没有意义：A 股短线来回一次，滑点 + 佣金 + 印花税
    通常吃掉 **0.15%~0.30%**，而本项目的逐笔均收益是在**几个千分点**这个量级。
    所以报告必须能回答「这个数字扣没扣成本」。

    设计取舍：**默认 0 = 不建模**。理由不是偷懒，而是「口径切换必须显式」——
    悄悄把默认改成扣费会让历史报告与新的报告不可比，
    正是复盘里「把假数字换成真负数」那条纪律的反面。
    """

    cost_bps: float = 0.0
    commission_bps: float = 0.0
    stamp_bps: float = 0.0

    @property
    def active(self) -> bool:
        return (self.cost_bps or self.commission_bps or self.stamp_bps) > 0

    @property
    def round_trip_pct(self) -> float:
        """来回一次的总成本（%）：滑点双边 + 佣金双边 + 卖出印花税。"""
        return round((2 * self.cost_bps + 2 * self.commission_bps + self.stamp_bps)
                     / 10000.0 * 100.0, 6)

    def describe(self) -> str:
        if not self.active:
            return "unmodeled"
        return (f"slippage {self.cost_bps:g}bps/side + commission "
                f"{self.commission_bps:g}bps/side + stamp {self.stamp_bps:g}bps "
                f"= {self.round_trip_pct:.4f}%/round-trip")

    def apply(self, returns: dict) -> float:
        """在**成交样本**的每个持有期收益上扣一次来回成本；未成交样本返回 0。"""
        if not self.active or not returns:
            return 0.0
        cost = self.round_trip_pct
        for k, v in list(returns.items()):
            if v is None:
                continue
            returns[k] = round(float(v) - cost, 6)
        return cost


def _net_exit_return(sig: dict) -> float | None:
    """扣成本后的「离场日收益」（%）。口径与 :func:`exit_return` 完全一致。"""
    return exit_return(sig)


def _gross_exit_return(sig: dict) -> float | None:
    """**扣成本前**的离场日收益（%）。

    优先读逐笔时存下的 ``exit_return_gross``（扣费前快照）；
    老数据/未扣费的样本没有这个键时退回 ``exit_return``。
    """
    if "exit_return_gross" in sig:
        v = sig["exit_return_gross"]
        return None if v is None else float(v)
    return exit_return(sig)


def _infer_source(days: list[dict]) -> dict:
    """从逐日记录里推断口径元信息（``build_days`` 会给每天带上 ``source``）。"""
    kinds = {str(d.get("source") or "") for d in (days or [])} - {""}
    if not kinds:
        return {"kind": "unknown", "label": "口径未标注（调用方未提供 plan_source）"}
    kind = kinds.pop() if len(kinds) == 1 else "mixed"
    label = ""
    for d in days or []:
        if d.get("source_label"):
            label = str(d["source_label"])
            break
    return {"kind": kind, "label": label}


def _to_day_results(per_day: list[dict]) -> list[DayResult]:
    """把 ``run_backtest`` 输出的 dict 逐日明细还原成 :class:`DayResult`。

    给「事后拿另一组基准重新对照」用：``compare_benchmark`` 只依赖
    ``date`` 与 ``signals``，不需要重跑整轮回测。
    """
    out: list[DayResult] = []
    for d in per_day or []:
        out.append(DayResult(
            date=str(d.get("date") or ""), regime=str(d.get("regime") or ""),
            regime_score=float(d.get("regime_score") or 0.0),
            gate=str(d.get("gate") or ""), max_total=float(d.get("max_total") or 0.0),
            action=str(d.get("action") or ""), status=str(d.get("status") or "ok"),
            reason=str(d.get("reason") or ""), signals=list(d.get("signals") or []),
            source=str(d.get("source") or ""),
            n_plans=int(d.get("n_plans") or 0),
        ))
    return out


def build_benchmarks(days: list[dict], ds=None) -> dict[str, dict[str, dict[str, float]]]:
    """为每个交易日生成对照基准（第 0c 步）。

    返回 ``{基准名: {date: {code: 次日收益%}}}``：

    | 基准 | 含义 | 回答的问题 |
    |---|---|---|
    | ``plan_equal`` | 当日**计划标的**等权、次日收盘计（不管买不买得到） | 策略的择时/选价有没有加分？ |
    | ``pool_equal`` | 当日**涨停池**全部等权、次日收盘计 | 连「全买」都不如，就说明筛选是负贡献 |
    | ``market_equal`` | 当日**全 A** 等权、次日收盘计 | 相对大盘的超额 |
    | ``oversold_rebound_equal`` | 当日命中超跌反弹参考标准的票等权、次日收盘计 | 只做参考，回答「如果那天买这类样本会怎样」；不是策略 |

    所有组都用**同一个 T+1 收盘窗口**，与策略的默认持有期对齐；策略若带止盈止损，
    那就是「策略 in 真实规则」 vs 「基准 in 朴素持有」，比较意图是明确的。
    ``oversold_rebound_equal`` 只作参考线（reference_only）：它的成员来自
    ``kagent.analysis.oversold_rebound`` 的公开启发式，不进入任何选股/仓位逻辑。

    :param ds: ``history_dataset.Dataset``；给 ``market_equal`` 用（需要全 A 日 K）。
    """
    out: dict[str, dict[str, dict[str, float]]] = {
        "plan_equal": {}, "pool_equal": {}, "market_equal": {},
        "oversold_rebound_equal": {},
    }

    def _ret_map(bars: list[dict]) -> dict[str, float]:
        """一次遍历算出 {date: 次日收盘收益%}。

        D15-14：旧实现每个 (day, code) 都 ``next(i for i,b in enumerate(bars) ...)``
        —— 290 天 × 5582 只 × 245 根 ≈ **4 亿次比较**，benchmark 一开就跑了
        数分钟并导致进程 0xC0000005。这里改成 O(n) 预计算。
        """
        out: dict[str, float] = {}
        for i in range(len(bars) - 1):
            cur, nxt = bars[i], bars[i + 1]
            date = str(cur.get("d") or "")
            if not date:
                continue
            try:
                c0 = float(cur.get("c") or 0)
                c1 = float(nxt.get("c") or 0)
            except (TypeError, ValueError):
                continue
            if c0 > 0 and c1 > 0:
                out[date] = round((c1 / c0 - 1) * 100, 4)
        return out

    # 全 A 的次日收益表只算一次（按 code），避免在日循环里重扫
    mkt_maps: dict[str, dict[str, float]] = {}
    rebound_maps: dict[str, dict[str, float]] = {}
    if ds is not None:
        for code, bars in ds.klines.items():
            mkt_maps[str(code)] = _ret_map(list(bars or []))

        # 参考线不是策略：用同一套公开阈值，在历史日 K 上复算「超跌 + 收阳收回」。
        # 排除 ST / 北交所与 live 参考池对齐；不参与 plans / 成交。
        from kagent.analysis.oversold_rebound import is_oversold_rebound_bar
        from kagent.data.limit_rules import board_of, is_st

        for code, bars in ds.klines.items():
            name = ds.names.get(str(code), "")
            if not bars or is_st(name) or board_of(str(code)) == "BJ":
                continue
            ret_map = mkt_maps.get(str(code)) or {}
            for i in range(20, len(bars) - 1):
                if not is_oversold_rebound_bar(bars, i):
                    continue
                date = str(bars[i].get("d") or "")
                r = ret_map.get(date)
                if date and r is not None:
                    rebound_maps.setdefault(date, {})[str(code)] = r

    for day in days:
        date = str(day.get("date") or "")
        bars_map = day.get("bars") or {}
        plans = day.get("plans") or []
        d_plan = {}
        for p in plans:
            r = _ret_map(list(bars_map.get(str(p.get("code"))) or [])).get(date)
            if r is not None:
                d_plan[str(p.get("code"))] = r
        if d_plan:
            out["plan_equal"][date] = d_plan
        d_pool = {}
        for s in (day.get("limit_up_pool") or []):
            code = str(s.get("code") or "")
            if not code:
                continue
            bars = (ds.klines.get(code) if ds is not None else None) or bars_map.get(code) or []
            r = (_ret_map(list(bars)).get(date) if bars else None)
            if r is not None:
                d_pool[code] = r
        if d_pool:
            out["pool_equal"][date] = d_pool
        if mkt_maps:
            d_mkt = {}
            for code, rm in mkt_maps.items():
                r = rm.get(date)
                if r is not None:
                    d_mkt[code] = r
            if d_mkt:
                out["market_equal"][date] = d_mkt
        d_rebound = rebound_maps.get(date)
        if d_rebound:
            out["oversold_rebound_equal"][date] = d_rebound
    return out


def compare_benchmark(per_day: list[DayResult],
                      benchmarks: dict[str, dict[str, float]] | None) -> dict:
    """策略 vs 对照基准（第 0c 步）。

    为什么要这一栏：``summary`` 只给绝对收益，**没有对照就无法判断好坏**——
    同期全 A 等权可能是 −9%、涨停池等权可能是 +50%。同一份回测里
    「−6.77%」既可以是灾难也可以是跑赢大市。

    口径（必须同口径，否则比较的是两件事）：
    - 只取**策略当日有成交**的交易日；
    - 基准取当日计划标的的等权次日收益（``benchmarks[date][code]``），
      与策略吃的是同一批票、同一个 T+1 窗口；
    - 策略侧用「逐笔收益的等权」（不加仓位权重），避免杠杆把结论带偏。
    """
    if not benchmarks:
        return {"available": False, "note": "未提供基准（benchmarks=None），无法判断相对好坏"}
    strat_vals: list[float] = []
    bench_vals: list[float] = []
    for d in per_day:
        filled = [s for s in d.signals if s.get("status") == "filled"]
        if not filled:
            continue
        day_bench = benchmarks.get(d.date) or {}
        if not day_bench:
            continue
        # 策略侧也必须是「离场日收益」，否则 hold_days>1 时是在拿 T+3 和 T+1 比
        rets = [exit_return(s) for s in filled]
        rets = [float(r) for r in rets if r is not None]
        bvals = [float(v) for c, v in day_bench.items() if v is not None]
        if not rets or not bvals:
            continue
        strat_vals.append(sum(rets) / len(rets))
        bench_vals.append(sum(bvals) / len(bvals))
    if not strat_vals:
        return {"available": False, "note": "策略与基准没有重叠的成交日"}
    n = len(strat_vals)
    sp = round(sum(strat_vals) / n, 4)
    bp = round(sum(bench_vals) / n, 4)
    return {
        "available": True,
        "days": n,
        "strategy_pct": sp,
        "benchmark_pct": bp,
        "excess_pct": round(sp - bp, 4),
        "strategy_win_rate": round(sum(1 for x in strat_vals if x > 0) / n, 4),
        "benchmark_win_rate": round(sum(1 for x in bench_vals if x > 0) / n, 4),
        "note": "等权口径；同一批成交日、同一个 T+1 窗口",
    }


def exit_return(sig: dict) -> float | None:
    """这一笔**实际离场那天**的收益（%）。

    统一口径的关键：旧实现到处写死 ``returns["1"]``，于是 ``hold_days`` 只改了
    逐笔明细、汇总却仍读 T+1——T+2/T+3/T+5 跑出来与 T+1 完全一样（胜率、期望、
    累计全相同），看上去「持有更久没用」，实际是压根没被计入。

    取法：``returns`` 的键是**持有期第 n 个交易日**，取其中最大的一根
    （= 离场日；止损/止盈会提前离场，后续键已被裁掉）。
    """
    rets = (sig.get("returns") or {})
    if not rets:
        return None
    try:
        last_key = max(int(k) for k in rets.keys())
    except (TypeError, ValueError):
        return None
    v = rets.get(str(last_key), rets.get(last_key))
    return None if v is None else float(v)


def summarize(per_day: list[DayResult]) -> dict:
    """汇总：交易数 / 胜率 / 期望 / 累计 / 回撤 / 按 regime 分组。

    所有收益口径都走 :func:`exit_return`（离场日收益），不再硬编码 T+1。
    """
    filled = [s for d in per_day for s in d.signals if s.get("status") == "filled"]
    skipped = [d for d in per_day if d.status == "skipped"]
    wins = [s for s in filled if s.get("win")]
    losses = [s for s in filled if s.get("win") is False]
    # D15-14：``pending_n`` 此前拿「filled 里 win 为 None」来数 —— 实测恒为 0，
    # 而 signals 里明确有 3 条 ``status="pending"``。改为按 status 数。
    pending = [s for d in per_day for s in d.signals if s.get("status") == "pending"]
    unfilled = [s for d in per_day for s in d.signals if s.get("status") == "not_filled"]

    # 按 regime 分组胜率（回测的核心产出：哪类市场里这套规则有效）
    by_regime: dict[str, dict] = {}
    for d in per_day:
        bucket = by_regime.setdefault(d.regime or "UNKNOWN",
                                      {"days": 0, "trades": 0, "wins": 0, "losses": 0})
        bucket["days"] += 1
        for s in d.signals:
            if s.get("status") != "filled":
                continue
            bucket["trades"] += 1
            if s.get("win") is True:
                bucket["wins"] += 1
            elif s.get("win") is False:
                bucket["losses"] += 1
    for b_ in by_regime.values():
        decided = b_["wins"] + b_["losses"]
        b_["win_rate"] = round(b_["wins"] / decided, 4) if decided else None

    # 权益曲线（按 T+1 收益累乘，**仓位加权**；只看形状，不代表可实现的复利）
    #
    # D11-25 修：旧实现 ``(s.get("returns") or {}).get("1", 0)`` 在 T+1 缺失时返回
    # **0**，于是「没有兑现数据」被当成「收益为 0」计入曲线；而随后的
    # ``is not None`` 过滤写在生成器内层，实际挡不住这种情况
    # （``0 is not None`` 为真）。结果 257 天累乘出 +41.94%，而逐笔期望只有
    # +0.0116R —— 两者自相矛盾，正是这个假 0 收益撑起来的。
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    days_with_return = 0
    for d in per_day:
        day_ret = 0.0
        touched = False
        for s in d.signals:
            if s.get("status") != "filled":
                continue
            r1 = exit_return(s)
            if r1 is None:          # 缺兑现数据 → 该笔不计入当天权益，不冒充 0 收益
                continue
            day_ret += float(s["weight"]) * float(r1) / 100.0
            touched = True
        if not touched:
            continue                # 当天没有可用兑现数据 → 权益不变
        days_with_return += 1
        equity *= (1 + day_ret)
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak if peak > 0 else 0.0)

    decided = len(wins) + len(losses)
    r_multiples = [s["r_multiple"] for s in filled if s.get("r_multiple") is not None]
    quality: dict[str, int] = {}
    for s in filled:
        q = s.get("fill_quality") or "unknown"
        quality[q] = quality.get(q, 0) + 1

    # 离场原因直方图：把「怎么出来的」摆出来（止盈/止损/跳空/到期/数据不够）。
    # 没有它，「持有更久有没有用」只能靠猜。
    exit_hist: dict[str, int] = {}
    for s in filled:
        k = str(s.get("exit_reason") or "")
        exit_hist[k] = exit_hist.get(k, 0) + 1

    # 模板归因：哪一类入场模板真的产出了成交样本（口径为 judgement 时才有意义）。
    # 没有它，"489 笔到底是谁给的" 只能靠猜——这正是 P0-1a 排查时踩过的坑。
    by_kind: dict[str, dict] = {}
    for s in filled:
        k = str(s.get("setup_kind") or "unknown")
        b = by_kind.setdefault(k, {"trades": 0, "wins": 0, "losses": 0})
        b["trades"] += 1
        if s.get("win") is True:
            b["wins"] += 1
        elif s.get("win") is False:
            b["losses"] += 1
    for k, b in by_kind.items():
        dec = b["wins"] + b["losses"]
        b["win_rate"] = round(b["wins"] / dec, 4) if dec else None
        # D15-14：模板归因不能只有胜率 —— 没有 R 就回答不了「哪个模板给的正期望」。
        rows_k = [s for s in filled if str(s.get("setup_kind") or "unknown") == k]
        rg = [s["r_multiple"] for s in rows_k if s.get("r_multiple") is not None]
        rn = [s["r_multiple_net"] for s in rows_k if s.get("r_multiple_net") is not None]
        b["expectancy_r"] = round(sum(rg) / len(rg), 4) if rg else None
        b["expectancy_r_net"] = round(sum(rn) / len(rn), 4) if rn else None
        b["net_win_rate"] = (round(sum(1 for x in rn if x > 0) / len(rn), 4)
                             if rn else None)

    # D11-25：**逐笔口径**（不累乘、不假设天天满仓），与上面的权益曲线互为对照。
    # 权益曲线按「每天 3 只 × 仓位权重」连续复利，隐含「天天都有 3 个可成交标的」；
    # 真实交易里连续空仓与集中出手交替出现，所以逐笔期望更保守、也更能用于决策。
    # 毛口径必须读 ``exit_return_gross``（扣费前的快照），不能读 ``exit_return``
    # ——后者读的是已被原地扣过成本的 ``returns``。
    per_trade_ret = [_gross_exit_return(s) for s in filled]
    per_trade_vals = [float(x) * float(s["weight"]) / 100.0
                      for s, x in zip(filled, per_trade_ret) if x is not None]
    per_trade_mean = (sum(per_trade_vals) / len(per_trade_vals)) if per_trade_vals else None
    # 不加权的逐笔均值：方便直接和「基准」的等权口径对齐（第 0c 步的 vs_benchmark 用这个）
    raw_rets = [float(x) for x in per_trade_ret if x is not None]
    per_trade_raw = (sum(raw_rets) / len(raw_rets)) if raw_rets else None

    # 成本：只要有任何一笔扣过成本，就把「净」口径一起给出（不覆盖毛口径，
    # 两者并列——覆盖掉等于把历史数字悄悄改掉，D15-03）
    cost_hits = [s for s in filled if float(s.get("cost_pct") or 0) > 0]
    net_multiples = [s["r_multiple_net"] for s in filled
                     if s.get("r_multiple_net") is not None]
    net_expectancy = (round(sum(net_multiples) / len(net_multiples), 4)
                      if net_multiples else None)
    # 组合贡献口径（weight × 逐笔 R）：与 total_return_pct 同尺度
    weighted_multiples = [s.get("weighted_r", s.get("r_multiple"))
                          for s in filled
                          if s.get("weighted_r", s.get("r_multiple")) is not None]
    weighted_net = [s.get("weighted_r_net", s.get("r_multiple_net"))
                    for s in filled
                    if s.get("weighted_r_net", s.get("r_multiple_net")) is not None]
    weighted_exp = (round(sum(weighted_multiples) / len(weighted_multiples), 4)
                    if weighted_multiples else None)
    weighted_exp_net = (round(sum(weighted_net) / len(weighted_net), 4)
                        if weighted_net else None)
    # 净胜率：扣费后仍为正的占比（毛胜率会把成本赚回来的输单算成赢）
    net_win_rate = (round(sum(1 for x in net_multiples if x > 0) / len(net_multiples), 4)
                    if net_multiples else None)
    n_judged = sum(int(getattr(d, "n_plans", 0) or 0) for d in per_day)
    net_raw = None
    if cost_hits:
        nr = [exit_return(s) for s in filled]      # 扣费后（原地改过的 returns）
        nr = [float(x) for x in nr if x is not None]
        net_raw = round(sum(nr) / len(nr), 4) if nr else None

    # ------------------------------------------------------------ D15-16 统计闸门
    # 前沿的硬约束：均值要带**按日聚类**的 CI（同日 3 笔同涨同跌，逐笔 IID 会
    # 低估方差）；并给成本×1.5 / 只留 solid / 去掉最好 5% 的敏感性——
    # 这些是「这个数字有多可靠」的最低配置。
    from kagent.strategy import backtest_stats as _bstats

    by_day_net: dict[str, list[float]] = {}
    by_day_gross: dict[str, list[float]] = {}
    for i, d in enumerate(per_day):
        vn = [s["r_multiple_net"] for s in d.signals
              if s.get("status") == "filled" and s.get("r_multiple_net") is not None]
        vg = [s["r_multiple"] for s in d.signals
              if s.get("status") == "filled" and s.get("r_multiple") is not None]
        key = str(getattr(d, "date", "") or i)
        if vn:
            by_day_net[key] = vn
        if vg:
            by_day_gross[key] = vg
    ci_net = _bstats.cluster_bootstrap_ci(by_day_net)
    ci_gross = _bstats.cluster_bootstrap_ci(by_day_gross)
    mt = _bstats.mean_and_t(net_multiples)
    gross_mean = (sum(r_multiples) / len(r_multiples)) if r_multiples else None
    cost_r = (gross_mean - net_expectancy) if (gross_mean is not None
                                                and net_expectancy is not None) else None
    s_net = sorted(net_multiples)
    k5 = int(len(s_net) * 0.05)
    solid_net = [s["r_multiple_net"] for s in filled
                 if s.get("fill_quality") == "solid"
                 and s.get("r_multiple_net") is not None]

    def _mean_or_none(vals: list[float]):
        return round(sum(vals) / len(vals), 4) if vals else None

    robustness = {
        "ci_level": 0.95,
        "ci_net_r": [ci_net.get("lo"), ci_net.get("hi")],
        "ci_gross_r": [ci_gross.get("lo"), ci_gross.get("hi")],
        "clusters": ci_net.get("clusters", 0),
        "n": ci_net.get("n", 0),
        "t_net": mt.get("t"),
        "sd_net": mt.get("sd"),
        "cost_r_per_trade": round(cost_r, 4) if cost_r is not None else None,
        "solid_only_net_r": _mean_or_none(solid_net),
        "cost_x1_5_net_r": (round(gross_mean - 1.5 * cost_r, 4)
                            if cost_r is not None else None),
        "drop_top5_net_r": _mean_or_none(s_net[:len(s_net) - k5]) if k5 else None,
        "drop_worst5_net_r": _mean_or_none(s_net[k5:]) if k5 else None,
    }

    return {
        "days_total": len(per_day),
        "days_skipped": len(skipped),
        "days_skipped_reason": sorted({d.reason for d in skipped if d.reason}),
        "filled_n": len(filled),
        "pending_n": len(pending),
        "unfilled_n": len(unfilled),
        "n_judged": n_judged,
        "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / decided, 4) if decided else None,
        "expectancy_r": round(sum(r_multiples) / len(r_multiples), 4) if r_multiples else None,
        "total_return_pct": round((equity - 1) * 100, 3),
        "max_drawdown": round(max_dd, 4),
        # 有多少个交易日真正产生了权益变化（其余多是「无兑现数据」）
        "days_with_return": days_with_return,
        # 逐笔口径：单笔（仓位加权后）的平均收益，**不假设天天满仓**
        "per_trade_mean_pct": round(per_trade_mean * 100, 4) if per_trade_mean is not None else None,
        # 等权口径（不加仓位权重）：与基准的等权口径直接可比
        "per_trade_raw_pct": round(per_trade_raw, 4) if per_trade_raw is not None else None,
        # 扣费口径（只有传了 --cost-bps/--commission-bps/--stamp-bps 才不同）
        "cost_applied_n": len(cost_hits),
        "expectancy_r_net": net_expectancy,
        "net_win_rate": net_win_rate,
        "expectancy_weighted_r": weighted_exp,
        "expectancy_weighted_r_net": weighted_exp_net,
        "per_trade_raw_pct_net": net_raw,
        "exit_histogram": exit_hist,
        "by_setup_kind": by_kind,
        "by_regime": by_regime,
        "fill_quality": quality,
        "robustness": robustness,
        "sufficient": len(per_day) >= MIN_DAYS,
        "min_days": MIN_DAYS,
        "caveats": [
            ("胜率以 T+1 收盘判定、毛口径（net_win_rate 为扣费后）；成本 "
             f"{cost_hits[0].get('cost_pct')}%/round-trip")
            if cost_hits else
            "胜率以 T+1 收盘判定；未计手续费与滑点（cost_model=unmodeled）",
            "凯利使用保守先验胜率（不是回测结果），避免样本内自欺",
            "total_return_pct 按「每天 3 只 × 仓位权重」连续复利，隐含「天天满仓」；"
            "真实交易中空仓与出手交替，请以 per_trade_mean_pct 作为更保守的参照",
            "fill_quality=optimistic 的成交在真实盘中可能排不到，胜率需相应打折",
            "r_multiple 为逐笔 R（收益/止损幅度）；weighted_r 为组合贡献口径（× weight），两者不可混比",
        ],
    }


def _summarize_sensitivity(samples: list[dict]) -> dict:
    """把逐日的 ``weight_sensitivity`` 汇总：哪些因子权重最常翻转结论。"""
    if not samples:
        return {"days": 0, "fragile_factors": {}, "verdict": "无可用样本"}
    counts: dict[str, int] = {}
    for f in samples:
        sens = regime.weight_sensitivity(f)
        for name in sens.get("fragile") or []:
            counts[name] = counts.get(name, 0) + 1
    n = len(samples)
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    if ranked:
        a, c = ranked[0]
        verdict = (f"{n} 个交易日中，{c} 天（{c / n:.0%}）的结论会因 {a} 的权重 ±0.10 而翻转——"
                   f"这个权重最该优先用历史数据校准")
    else:
        verdict = f"{n} 个交易日里，四因子权重在 ±0.10 内均未改变结论档位"
    return {
        "days": n,
        "fragile_factors": {k: {"days": v, "share": round(v / n, 3)} for k, v in ranked},
        "verdict": verdict,
    }
