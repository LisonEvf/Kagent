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

    def to_dict(self) -> dict:
        return {
            "date": self.date, "regime": self.regime, "regime_score": self.regime_score,
            "gate": self.gate, "max_total": self.max_total, "action": self.action,
            "status": self.status, "reason": self.reason, "signals": self.signals,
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


def _signal_outcome(plan: dict, bars: list[dict], date: str) -> dict:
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
    out = ledger.resolve_plan(row, bars)
    return {"code": plan.get("code"), "name": plan.get("name"),
            "status": out.status, "note": out.note,
            "fill_quality": out.fill_quality,
            "assumption_gap": out.assumption_gap,
            "returns": {str(k): v for k, v in out.returns.items()},
            "win": out.win}


def run_backtest(
    days: list[dict],
    *,
    prior_win_rate: float = kelly.PRIOR_WIN_RATE,
    b: float = 2.0,
    kelly_fraction: float = kelly.DEFAULT_FRACTION,
) -> dict:
    """逐日重放「regime → 门控 → 凯利 → 动作」并统计兑现。

    :param days: 升序交易日（见模块文档）。
    :param prior_win_rate: 回测里凯利用的胜率（默认保守先验——**故意不用回测自身
        的结果**，否则就是样本内自欺）。
    :param b: 盈亏比假设（目标几倍 R）。
    :param kelly_fraction: 凯利折扣。
    :return: ``{per_day, summary, calibration}``
    """
    per_day: list[DayResult] = []
    sens_samples: list[dict] = []

    for day in sorted(days or [], key=lambda d: str(d.get("date") or "")):
        date = str(day.get("date") or "")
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
                                     reason=f"regime 判定失败：{type(exc).__name__}: {exc}"))
            continue

        sens_samples.append({"date": date, **rg.factors})
        gate_obj = gating.gate(day.get("cards") or [])
        max_total = round(max(0.0, rg.max_total * gate_obj.factor), 3)
        plans = day.get("plans") or []
        action = playbook.action_of(max_total, can_open=rg.can_open_new and gate_obj.factor > 0,
                                    tradable_plans=len(plans))

        dr = DayResult(date=date, regime=rg.state, regime_score=rg.score,
                       gate=gate_obj.verdict, max_total=max_total, action=action)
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
            sig = _signal_outcome(p, bars, date)
            sig["weight"] = weight
            # 以 R 计的收益：总权重 × 收益率 / 止损幅度
            stop_pct = abs(float((p.get("stop") or {}).get("pct") or 0)) / 100.0 or 0.08
            r1 = (sig.get("returns") or {}).get("1")
            sig["r_multiple"] = round(weight * (float(r1) / 100.0) / stop_pct, 4) if r1 is not None else None
            dr.signals.append(sig)
        per_day.append(dr)

    return {
        "per_day": [d.to_dict() for d in per_day],
        "summary": summarize(per_day),
        "calibration": _summarize_sensitivity(sens_samples),
    }


def summarize(per_day: list[DayResult]) -> dict:
    """汇总：交易数 / 胜率 / 期望 / 累计 / 回撤 / 按 regime 分组。"""
    filled = [s for d in per_day for s in d.signals if s.get("status") == "filled"]
    skipped = [d for d in per_day if d.status == "skipped"]
    wins = [s for s in filled if s.get("win")]
    losses = [s for s in filled if s.get("win") is False]
    pending = [s for s in filled if s.get("win") is None]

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
            r1 = (s.get("returns") or {}).get("1")
            if r1 is None:          # 缺 T+1 数据 → 该笔不计入当天权益，不冒充 0 收益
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

    # D11-25：**逐笔口径**（不累乘、不假设天天满仓），与上面的权益曲线互为对照。
    # 权益曲线按「每天 3 只 × 仓位权重」连续复利，隐含「天天都有 3 个可成交标的」；
    # 真实交易里连续空仓与集中出手交替出现，所以逐笔期望更保守、也更能用于决策。
    per_trade_ret = [(s.get("returns") or {}).get("1") for s in filled]
    per_trade_vals = [float(x) * float(s["weight"]) / 100.0
                      for s, x in zip(filled, per_trade_ret) if x is not None]
    per_trade_mean = (sum(per_trade_vals) / len(per_trade_vals)) if per_trade_vals else None

    return {
        "days_total": len(per_day),
        "days_skipped": len(skipped),
        "days_skipped_reason": sorted({d.reason for d in skipped if d.reason}),
        "filled_n": len(filled),
        "pending_n": len(pending),
        "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / decided, 4) if decided else None,
        "expectancy_r": round(sum(r_multiples) / len(r_multiples), 4) if r_multiples else None,
        "total_return_pct": round((equity - 1) * 100, 3),
        "max_drawdown": round(max_dd, 4),
        # 有多少个交易日真正产生了权益变化（其余多是「无兑现数据」）
        "days_with_return": days_with_return,
        # 逐笔口径：单笔（仓位加权后）的平均收益，**不假设天天满仓**
        "per_trade_mean_pct": round(per_trade_mean * 100, 4) if per_trade_mean is not None else None,
        "by_regime": by_regime,
        "fill_quality": quality,
        "sufficient": len(per_day) >= MIN_DAYS,
        "min_days": MIN_DAYS,
        "caveats": [
            "胜率以 T+1 收盘判定；未计手续费与滑点（成交假设沿用 ledger 口径）",
            "凯利使用保守先验胜率（不是回测结果），避免样本内自欺",
            "total_return_pct 按「每天 3 只 × 仓位权重」连续复利，隐含「天天满仓」；"
            "真实交易中空仓与出手交替，请以 per_trade_mean_pct 作为更保守的参照",
            "fill_quality=optimistic 的成交在真实盘中可能排不到，胜率需相应打折",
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