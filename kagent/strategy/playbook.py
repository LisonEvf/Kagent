"""剧本（playbook）：把「市场状态 + 判断门控 + 可执行性 + 凯利」合成一张今日决策卡。

旧行动台回答的是「这个标的长什么样」，于是给出：

    summary.stance = "按计划执行"
    3 个买入计划（全部是今天收盘涨停的票）

用户的真实反应是「都是涨停票，无法买入」——**计划本身没错，错在没人先说
「今天该不该开仓、能开多少、能买什么」**。本模块就是那句开场白，产出：

| 字段 | 回答的问题 |
|---|---|
| ``action`` | 今天到底做什么（五档：开仓 / 小仓试错 / 只做确认 / 只处理持仓 / 不开新仓） |
| ``mode`` | 用哪种打法（主线低吸 / 确认后低吸 / 防守） |
| ``max_total`` | 总仓上限（状态预算 × 门控系数） |
| ``new_positions`` | 今天最多开几只、单票最多几成 |
| ``next_day_plan`` | 明天的具体动作清单（把「该看什么」变成「做什么」） |
| ``blocked`` | 为什么不做：逐条列出被拦的标的与理由 |
| ``alternatives`` | 龙头买不到时，同主线里可以做什么（可购买候选） |
| ``checklist`` | 开盘前 5 条自检（全部可勾选、绑定具体阈值） |

组合公式（全部可复算）：

    max_total      = regime.max_total × gate.factor
    can_open_new   = regime.can_open_new and gate.factor > 0 and 有可执行的计划标的
    mode           = f(regime.state)
    action         = f(max_total, 可执行标的数, 是否有持仓)

边界：只输出建议，不下单；LLM 不参与（叙述可选，由上层 narrator 负责措辞）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.strategy import gating, portfolio, regime

# ---------------------------------------------------------------- 打法与动作

MODE_MAINLINE = "MAINLINE"        # 主线低吸
MODE_CONFIRM = "CONFIRM"          # 确认后低吸
MODE_DEFENSE = "DEFENSE"          # 防守

MODE_LABEL = {
    MODE_MAINLINE: "围绕主线低吸",
    MODE_CONFIRM: "只做确认后的低吸",
    MODE_DEFENSE: "防守 · 只处理持仓",
}

ACTION_OPEN = "OPEN"              # 开仓
ACTION_SMALL = "SMALL"            # 小仓试错
ACTION_CONFIRM = "CONFIRM_ONLY"   # 只做确认
ACTION_HOLD = "HOLD_ONLY"         # 只处理持仓
ACTION_NONE = "NO_TRADE"          # 不开新仓

ACTION_LABEL = {
    ACTION_OPEN: "开仓",
    ACTION_SMALL: "小仓试错",
    ACTION_CONFIRM: "只做确认",
    ACTION_HOLD: "只处理持仓",
    ACTION_NONE: "不开新仓",
}

# 总仓 → 动作的分档（与 regime 预算 × 门控系数相乘后的结果比较）
BAND_OPEN = 0.30        # ≥30% → 开仓
BAND_SMALL = 0.10       # ≥10% → 小仓试错
BAND_CONFIRM = 0.03     # ≥3%  → 只做确认
# D11-10：档位滞回带宽。升档需越过 BAND×(1+H)，降档需跌破 BAND×(1−H)，
# 避免 max_total 在边界附近抖动时「今天做什么」一天内翻来覆去。
# 12% 对应 30%↔33.6%、10%↔11.2% 等，量级上与一次常规数据刷新相当。
HYSTERESIS = 0.12

SINGLE_CAP_BY_MODE = {MODE_MAINLINE: 0.20, MODE_CONFIRM: 0.10, MODE_DEFENSE: 0.0}
MAX_NEW_BY_MODE = {MODE_MAINLINE: 2, MODE_CONFIRM: 1, MODE_DEFENSE: 0}

MODE_OF_REGIME = {
    regime.REGIME_STRUCTURE: MODE_MAINLINE,
    regime.REGIME_ROTATION: MODE_CONFIRM,
    regime.REGIME_TREND: MODE_CONFIRM,
    regime.REGIME_DEFENSE: MODE_DEFENSE,
    regime.REGIME_DATA_MISSING: MODE_CONFIRM,
}


@dataclass
class Playbook:
    action: str
    action_label: str
    mode: str
    mode_label: str
    can_open_new: bool
    max_total: float
    new_positions: dict            # {count, single_cap, single_pct}
    headline: str
    why: list = field(default_factory=list)
    next_day_plan: list = field(default_factory=list)
    checklist: list = field(default_factory=list)
    blocked: list = field(default_factory=list)
    alternatives: dict = field(default_factory=dict)
    regime: dict = field(default_factory=dict)
    gate: dict = field(default_factory=dict)
    gaps: list = field(default_factory=list)
    # D11-10：本次动作是否由滞回带「保持」而来（UI 可标注「档位维持」）
    hysteresis_held: bool = False
    # D11-09：凯利归一化后的逐票权重（[{"code","name","kelly_pct","weight","reason"}]）
    allocations: list = field(default_factory=list)
    # D11-08：板块暴露上限触发的裁剪记录 + 按主线的暴露汇总
    sector_trims: list = field(default_factory=list)
    sector_exposure: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "action_label": self.action_label,
            "mode": self.mode,
            "mode_label": self.mode_label,
            "can_open_new": self.can_open_new,
            "max_total": self.max_total,
            "new_positions": dict(self.new_positions),
            "headline": self.headline,
            "why": list(self.why),
            "next_day_plan": list(self.next_day_plan),
            "checklist": list(self.checklist),
            "blocked": list(self.blocked),
            "alternatives": dict(self.alternatives),
            "regime": dict(self.regime),
            "gate": dict(self.gate),
            "gaps": list(self.gaps),
            "hysteresis_held": self.hysteresis_held,
            "allocations": list(self.allocations),
            "sector_trims": list(self.sector_trims),
            "sector_exposure": list(self.sector_exposure),
        }


def action_of(max_total: float, *, can_open: bool, tradable_plans: int,
              previous: str | None = None) -> str:
    """总仓上限 → 动作档位（可复算，D11-10：带滞回）。

    括号里的交易时段：动作描述的是「**下一次开仓**」的指令，不是「此刻能不能下单」。
    收盘后（``trading=False``）所有「最多开 N 只 / 今天可买 X 只」的文案都要加时段限定，
    否则 23:00 看到「今天最多开 1 只」会被误读成「现在还能买」——实测踩过这个坑。

    D11-10 滞回（hysteresis）：旧实现是纯阈值分档，``max_total`` 在边界附近
    抖动会让动作在「开仓 ↔ 小仓试错」之间来回跳（当天两个不同的「今天做什么」）。
    现在：

    - **升档要越过 ``BAND × (1 + HYSTERESIS)``**（要求更足的理由才升级）；
    - **降档要跌破 ``BAND × (1 − HYSTERESIS)``**（小回落不降级）；
    - 处于边界带内时**保持上一次档位**（``previous``），没有 history 时按裸阈值。

    :param previous: 上一次给出的动作档位（``ACTION_*``）；缺省无滞回。
    """
    if not can_open or tradable_plans <= 0:
        return ACTION_CONFIRM

    # 裸阈值分档（无 history 时的行为，保持向后兼容）
    def raw(v: float) -> str:
        if v >= BAND_OPEN:
            return ACTION_OPEN
        if v >= BAND_SMALL:
            return ACTION_SMALL
        if v >= BAND_CONFIRM:
            return ACTION_CONFIRM
        return ACTION_NONE

    target = raw(max_total)
    if previous not in ACTION_LABEL or previous == target:
        return target

    # 只在「相邻档」之间做滞回；跨越多档（如 HOLD → OPEN）直接按裸阈值
    order = [ACTION_NONE, ACTION_CONFIRM, ACTION_SMALL, ACTION_OPEN]
    try:
        i_prev, i_tgt = order.index(previous), order.index(target)
    except ValueError:
        return target
    if abs(i_prev - i_tgt) > 1:
        return target

    bands = {ACTION_OPEN: BAND_OPEN, ACTION_SMALL: BAND_SMALL,
             ACTION_CONFIRM: BAND_CONFIRM, ACTION_NONE: 0.0}
    if i_tgt > i_prev:          # 升档：必须越过「上沿」
        need = bands[target] * (1 + HYSTERESIS)
        return target if max_total >= need else previous
    # 降档：必须跌破「下沿」
    held = bands[previous] * (1 - HYSTERESIS)
    return previous if max_total >= held else target


def _when(trading: bool | None) -> str:
    if trading is None:
        return ""
    return "盘中" if trading else "收盘后"


def _band_text(max_total: float) -> str:
    return f"总仓上限 {max_total:.0%}"


BINDING_TEXT = {
    "kelly": "凯利决定",
    "cap": "被上限/预算截断",
    "untradable": "买不到，不参与",
    "none": "负期望，不做",
}


def _binding_note(kelly_dict: dict, single_pct: float) -> str:
    """把凯利的 ``binding`` 翻译成人话，并标出与「单票预算」的冲突。"""
    binding = str(kelly_dict.get("binding") or "")
    text = BINDING_TEXT.get(binding, binding or "—")
    pct = float(kelly_dict.get("pct") or 0.0)
    if single_pct > 0 and pct > single_pct + 1e-9:
        text += f"，高于单票预算 {single_pct:.0%}，按预算执行"
    return text


def build_playbook(
    *,
    regime_obj: regime.Regime,
    gate_obj: gating.Gate,
    plans: list[dict] | None = None,
    holdings: list[dict] | None = None,
    alternatives: dict | None = None,
    next_trading_day: str = "",
    phases: list[dict] | None = None,
    trading: bool | None = None,
    blocked_by: str = "",
    previous_action: str | None = None,
    hot: list[dict] | None = None,
) -> Playbook:
    """合成今日决策卡。

    :param plans: 行动台标的计划列表（含 ``execution`` / ``actionability`` / ``kelly``）。
    :param holdings: 持仓卖出侧列表。
    :param alternatives: ``selection.build_candidates`` 的结果。
    :param phases: 竞价/开盘的读数（用于把清单里的阈值写成真实数字），可选。
    :param trading: 当前是否在连续竞价（``market_open_now()``）。``True`` 时动作是
        「现在就能执行」，``False``（收盘后/盘前/午休）时动作是「**下一次开仓**的计划」，
        所有文案都会带时段限定，避免把明日计划读成今日可买。
    :param blocked_by: 动作被降档的**首要原因**（门控/市场状态/标的不可执行），
        写进 ``why``，让「为什么没开仓」一句话可读。
    """
    plans = plans or []
    holdings = holdings or []
    alternatives = dict(alternatives or {})
    when = _when(trading)
    scope = "现在（盘中）" if trading else "下一次开盘"

    mode = MODE_OF_REGIME.get(regime_obj.state, MODE_CONFIRM)
    max_total = round(max(0.0, regime_obj.max_total * gate_obj.factor), 3)
    single_cap = SINGLE_CAP_BY_MODE.get(mode, 0.10)
    max_new = MAX_NEW_BY_MODE.get(mode, 1)

    # 可执行 = 没有「买不到」的硬拦截（SEALED / ONE_WORD / entry_unreachable）
    tradable = []
    blocked = []
    for p in plans:
        ex = p.get("actionability") or {}
        level = ex.get("level")
        if ex.get("tradable") and not ex.get("entry_unreachable"):
            tradable.append(p)
            continue
        blocked.append({
            "code": p.get("code"),
            "name": p.get("name"),
            "level": level,
            "label": ex.get("label") or "不可执行",
            "reason": (ex.get("reasons") or ["买不到"])[0],
            "next_day_note": ex.get("next_day_note") or "",
        })

    can_open = bool(regime_obj.can_open_new and gate_obj.factor > 0 and tradable)
    action = action_of(max_total, can_open=can_open, tradable_plans=len(tradable),
                       previous=previous_action)
    hysteresis_held = bool(previous_action and action != action_of(
        max_total, can_open=can_open, tradable_plans=len(tradable)))
    if action == ACTION_CONFIRM and not tradable:
        # 一只都买不到：如果市场本身允许开仓，那是「等机会」而不是「被 rule 拦」
        action = ACTION_CONFIRM
    if max_total <= 0:
        action = ACTION_HOLD if holdings else ACTION_NONE

    single_pct = round(min(0.10, max_total / max(max_new, 1)) if max_total > 0 else 0.0, 3)

    # D11-09：**凯利归一化分配**（原先这里是等权 max_total/new_max，凯利只是参考值）
    #
    #     w_i = 单票上限 × [ kelly_i / Σ kelly_j ]  （只在前 max_new 只可执行标的上归一）
    #
    # 这样「凯利给了 18% / 4%」不会被摊平成「各 11%」。总权重仍受
    # ``min(max_total, Σ kelly_i)`` 约束——**凯利只能在预算之内分配，不能突破预算**。
    # 全部 kelly 为 0 或缺失时，退回等权（保证老行为可用）。
    allocations: list[dict] = []
    trims: list[dict] = []
    if tradable and max_total > 0:
        picks = tradable[:max_new]
        kellys = [max(0.0, float((p.get("kelly") or {}).get("pct") or 0.0)) for p in picks]
        total_kelly = sum(kellys)
        if total_kelly <= 0:
            equal = max_total / max(len(picks), 1)
            caps = [min(equal, 0.10)] * len(picks)
            method = "equal"
        else:
            budget = min(max_total, total_kelly)
            caps = [round(c / total_kelly * budget, 4) for c in kellys]
            method = "kelly_normalized"
        for p, k, c in zip(picks, kellys, caps):
            allocations.append({
                "code": p.get("code"), "name": p.get("name"),
                "kelly_pct": round(k, 4), "weight": c,
                "reason": ("按凯利占比分配" if method == "kelly_normalized"
                           else "凯利均不可用，按等权分配"),
            })
        # D11-08：组合层板块暴露上限——3 只同主线各 20% 等于一次 60% 的方向性下注
        allocations, trims = portfolio.apply_sector_cap(
            allocations, max_total=max_total, hot=hot, plans=plans)
        if allocations:
            single_pct = round(max(a["weight"] for a in allocations), 4)

    # ---------------- 文案 ----------------
    why = [
        # 综合分为 None = 证据不足、分数无意义（D12-14），不能格式化成方向
        f"市场状态：{regime_obj.label}（综合分 "
        f"{f'{regime_obj.score:+.2f}' if regime_obj.score is not None else '不可用'}，"
        f"证据分 {regime_obj.confidence:.2f}，不是概率）",
        f"判断门控：{gate_obj.label}——{gate_obj.reason}",
        f"{_band_text(max_total)} = 状态预算 {regime_obj.max_total:.0%} × 门控系数 {gate_obj.factor:.2f}",
    ]
    if blocked:
        names = "、".join(f"{b['name']}({b['label']})" for b in blocked[:3])
        why.append(f"计划标的 {len(plans)} 只中有 {len(blocked)} 只此刻买不到：{names}")
    if blocked_by:
        why.append(f"动作被降档的首要原因：{blocked_by}")

    # 时段前缀：收盘后看到的不是「现在能买什么」，而是「下一次开盘做什么」
    prefix = "" if trading else f"【{next_trading_day or '下一交易日'} 计划】"

    if action == ACTION_OPEN:
        headline = (f"{prefix}{regime_obj.label}：{when or ''}可执行开仓，总仓 ≤{max_total:.0%}，"
                    f"{scope}最多开 {max_new} 只")
    elif action == ACTION_SMALL:
        headline = (f"{prefix}{regime_obj.label}：{when or ''}小仓试错，总仓 ≤{max_total:.0%}，"
                    f"单票 ≤{single_pct:.0%}")
    elif action == ACTION_HOLD:
        headline = f"{prefix}{regime_obj.label}：暂停开新仓，只处理现有持仓"
    elif action == ACTION_NONE:
        headline = f"{prefix}{regime_obj.label}：不开新仓（市场状态或门控不允许）"
    else:
        if blocked and alternatives.get("items"):
            headline = (f"{prefix}{regime_obj.label}：{scope}最多开 {max_new} 只（≤{single_pct:.0%}/只），"
                        f"计划标的买不到 → 改看同主线可购买候选")
        elif blocked:
            headline = (f"{prefix}{regime_obj.label}：计划标的全部买不到 → 空仓等待，"
                        f"等回踩或等新主线")
        else:
            headline = f"{prefix}{regime_obj.label}：只做确认，等竞价给答案"

    # ---------------- 明天做什么 ----------------
    plan: list[str] = []
    if action in (ACTION_OPEN, ACTION_SMALL, ACTION_CONFIRM):
        if tradable:
            for p in tradable[:max_new]:
                k = p.get("kelly") or {}
                note = _binding_note(k, single_pct)
                plan.append(
                    f"{p.get('name')}：买点 {p['entry']['zone'][0]:.2f}–{p['entry']['zone'][1]:.2f}，"
                    f"止损 {p['stop']['price']:.2f}，"
                    f"仓位 ≤{k.get('pct', 0):.0%}（凯利 {k.get('kelly_raw', 0):.0%}，{note}）"
                )
        if alternatives.get("items"):
            alt = alternatives["items"][:2]
            plan.append(
                "龙头封死时的替代：" + "、".join(
                    f"{a['name']}（{a['chg']:+.1f}%，量比 {a['vol_ratio']:.1f}）" for a in alt
                )
            )
        if blocked:
            plan.append("已封死的标的**不挂单、不追一字**；只在开板回踩到前一日买点区间时才看")
    if holdings:
        stop_n = sum(1 for h in holdings if "止损" in str(h.get("action") or ""))
        plan.append(
            f"持仓 {len(holdings)} 笔：{stop_n} 笔触发止损条件 → 开盘优先处理卖出侧"
            if stop_n else f"持仓 {len(holdings)} 笔：全部未破止损，按 MA20 管理"
        )
    if not plan:
        plan.append("空仓等待：不因为「没事做」而下单，等主线或回踩机会出现")

    # ---------------- 开盘前自检清单 ----------------
    checklist = []
    for ph in (phases or []):
        for item in (ph.get("look") or [])[:2]:
            checklist.append({
                "phase": ph.get("label"),
                "item": item.get("k"),
                "value": item.get("v"),
                "target": item.get("target"),
                "state": item.get("state"),
            })
    if not checklist:
        checklist = [
            {"phase": "竞价", "item": "主线高开家数", "value": "待采集", "target": "≥50% 才有主线", "state": "pending"},
            {"phase": "竞价", "item": "龙头高开", "value": "待采集", "target": "0~+3%，量比 ≥1.2", "state": "pending"},
        ]
    checklist.append({
        "phase": "盘中", "item": "总仓是否越线", "value": f"上限 {max_total:.0%}",
        "target": f"单票 ≤{single_pct:.0%}", "state": "rule",
    })

    gaps = []
    if trading is False:
        gaps.append(
            f"当前非盘中：以上是 {next_trading_day or '下一交易日'} 的计划，"
            "不是「现在还能买」——盘中数据变化后动作会重新判定"
        )
    if regime_obj.fallback:
        gaps.append("市场状态使用了回落判据（部分因子取不到），证据分已下调、仓位已降档")
    if gate_obj.verdict == gating.VERDICT_CONFLICT:
        gaps.append("判断卡之间存在分歧，仓位已按 50% 折扣处理")
    if not alternatives.get("items") and blocked:
        gaps.append("同主线可购买候选为空——可能是主线内全部封板，也可能是取数失败")

    # D15-30：「同主线可购买候选」只在剧本真的允许开仓且预算>0 时才成立；
    # HOLD_ONLY / NO_TRADE / 预算 0 时它们只是观察池，不能叫「可购买」。
    # 前端与调用方以该字段决定文案；不改任何选股/仓位阈值。
    alternatives["watch_only"] = bool(
        (not can_open) or max_total <= 0 or action in (ACTION_HOLD, ACTION_NONE)
    )

    return Playbook(
        action=action,
        action_label=ACTION_LABEL[action],
        mode=mode,
        mode_label=MODE_LABEL[mode],
        can_open_new=can_open,
        max_total=max_total,
        new_positions={"count": max_new if max_total > 0 else 0,
                       "single_cap": single_cap, "single_pct": single_pct},
        headline=headline,
        why=why,
        next_day_plan=plan,
        checklist=checklist,
        blocked=blocked,
        alternatives=alternatives,
        regime=regime_obj.to_dict(),
        gate=gate_obj.to_dict(),
        gaps=gaps,
        hysteresis_held=hysteresis_held,
        allocations=allocations,
        sector_trims=trims,
        sector_exposure=portfolio.summarize_groups(allocations),
    )
