"""市场状态（regime）：先回答「今天是哪一类市场」，再谈怎么打。

## 为什么需要这一层

旧的结构判定（``service.classify_structure``，plan §6.1）只用**宽度口径**
（涨停家数 / 上涨占比）切四档：情绪高潮、普涨、撤退、混沌。它的上限在 2026-12-02
那天暴露得很清楚：涨停 107 家、上涨占比 68%、量能 1.02x → 落进「混沌」，
而「混沌」在代码里等价于**什么都不说**——行动台照旧给出 3 个买入计划。

可是那天并不是「没东西做」，而是两种完全不同的市场被同一个词吞掉了：

- **结构市**：有主线、有梯队、有接力。该做的是「围绕主线低吸、做龙头」；
- **无主线轮动**：概念每天换人（实测 2026-12-02 前 8 强榜：D-5 钴金属/中特估、
  D-4 短剧游戏/元宇宙、D-3 鸡肉/猪肉、D-2 种业/预制菜、D-1 外骨骼机器人/DRG、
  D-0 存储芯片/光刻机，跨日重合 0~2 个）。谁追谁套，该做的是「只做首板确认后的
  低吸 / 干脆不做」，**仓位压到很低**。

把这两者当成同一个「混沌」，就是「消息很全、但不知道做什么」的根源之一。

## 判据（全部用 opentdx 已有数据，不新增数据源）

| 维度 | 因子 | 数据来源 | 含义 |
|---|---|---|---|
| 持续度 | ``persistence`` | 概念板块日 K | 今日前 N 强概念在过去 5 日进入当日前 20% 的天数占比 |
| 集中度 | ``concentration`` | 涨停池 + 概念成分 | 涨停股落在同一概念并集内的比例 |
| 高度 | ``streak_max`` | 涨停股日 K | 最高连板数；无连板 = 今天涨的与昨天无关 |
| 龙头 | ``dominance`` | 龙头成交额 | 前 3 名成交额占候选池比例，资金是否有归属 |

四因子加权合成 ``structure_score ∈ [−1, +1]``：越正越像结构市，越负越像轮动。
中间带（``|score| < 0.25``）交给宽度维度定性（趋势/震荡/防守）。

## 缺数据时（重要）

``persistence`` / ``concentration`` 需要额外取数。取不到时该因子**不参与**加权
（不会被当成 0 分悄悄拉低分数），同时：置信度被压低、``warnings`` 写明缺什么、
``fallback=True``；可用因子 < 2 直接判 ``DATA_MISSING`` 且不许开新仓。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 状态定义

REGIME_STRUCTURE = "STRUCTURE"         # 结构市：有主线、有梯队
REGIME_ROTATION = "ROTATION"           # 无主线轮动：每天换题材
REGIME_TREND = "TREND"                 # 趋势/震荡：板块同步，方向看宽度
REGIME_DEFENSE = "DEFENSE"             # 防御：赚钱效应消失
REGIME_DATA_MISSING = "DATA_MISSING"   # 证据不足

REGIME_LABEL = {
    REGIME_STRUCTURE: "结构市 · 有主线",
    REGIME_ROTATION: "无主线轮动",
    REGIME_TREND: "震荡 · 同步性居中",
    REGIME_DEFENSE: "防御 · 赚钱效应消失",
    REGIME_DATA_MISSING: "证据不足 · 待补充",
}

REGIME_DESC = {
    REGIME_STRUCTURE: "有主线、有梯队、能接力——可以围绕主线做低吸，仓位正常。",
    REGIME_ROTATION: "题材一天一换、没有梯队——追热点只会被套，只做确认后的低吸，仓位压到很低。",
    REGIME_TREND: "板块同步但方向不明——降低仓位、只做已确认的方向。",
    REGIME_DEFENSE: "涨停萎缩、赚钱效应消失——不开新仓，只处理持仓。",
    REGIME_DATA_MISSING: "关键因子取不到，系统不知道现在是哪一类市场——按最小仓位处理。",
}

# ---------------------------------------------------------------- 阈值（模块级常量，便于人工复核）
# plan §0-5：阈值变更需人工确认；这里是**默认值**，改动须走 DECISIONS 记录。

PERSIST_TOP_N = 8            # 取今日涨幅前 N 的概念
PERSIST_DAYS = 5            # 回看天数
PERSIST_TOP_PCT = 0.2       # 当日涨幅前 20% 算「强」
PERSIST_STRONG = 0.55       # 持续度 ≥55% → 偏结构
PERSIST_WEAK = 0.25         # ≤25% → 偏轮动

CONCENTRATION_STRUCT = 0.5      # 涨停 ≥50% 挤在同一批概念 → 结构
CONCENTRATION_ROTATION = 0.3    # <30% → 分散/轮动

DOMINANCE_STRUCT = 0.35
DOMINANCE_WEAK = 0.20

STREAK_STRUCT = 3           # 最高连板 ≥3 → 有梯队
STREAK_FLAT = 2             # ≤2 → 没有接力高度

W_PERSIST, W_CONC, W_STREAK, W_DOM = 0.40, 0.30, 0.20, 0.10

SCORE_STRUCT = 0.25
SCORE_ROTATION = -0.25

_MIN_FACTORS = 2            # 可用因子 < 2 → DATA_MISSING

# 各状态的默认总仓上限（后由 playbook 按「判断确定性」再打折）
REGIME_MAX_TOTAL = {
    REGIME_STRUCTURE: 0.60,
    REGIME_ROTATION: 0.20,
    REGIME_TREND: 0.25,
    REGIME_DEFENSE: 0.0,
    REGIME_DATA_MISSING: 0.15,
}


@dataclass
class Regime:
    """市场状态判定结果（纯数据，可直接 JSON 序列化）。"""

    state: str
    label: str
    desc: str
    # −1~+1，正 = 结构市；``None`` = 分数无意义（证据不足，见 D12-14）
    score: float | None
    confidence: float                    # 0~1
    factors: dict = field(default_factory=dict)
    evidence: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    fallback: bool = False
    can_open_new: bool = True
    max_total: float = 0.6
    #: W2：因子口径版本。live/backtest 比对时先看是不是同一版。
    method_version: str = "regime-v2.0"

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "label": self.label,
            "desc": self.desc,
            "score": self.score,
            "confidence": self.confidence,
            # W4：confidence 是公式证据分，不是概率；新读取方用这个字段。
            "evidence_strength": self.confidence,
            "factors": self.factors,
            "evidence": list(self.evidence),
            "warnings": list(self.warnings),
            "fallback": self.fallback,
            "can_open_new": self.can_open_new,
            "max_total": self.max_total,
            "method_version": self.method_version,
        }

    @property
    def evidence_strength(self) -> float:
        """兼容旧 ``confidence`` 字段的语义正名：证据分，不是胜率。"""
        return self.confidence


# ---------------------------------------------------------------- 小工具

def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _tri(value: float, hi: float, lo: float) -> float:
    """「越大越偏结构」的线性映射：``hi`` → +1，``lo`` → −1，中点 → 0。"""
    if hi <= lo:
        return 0.0
    mid = (hi + lo) / 2.0
    half = (hi - lo) / 2.0
    return _clamp((value - mid) / half)


def factor_persistence(persist_ratio: float | None) -> float:
    """持续度因子：今日强概念在过去几日是否也强（``None`` → 不参与）。"""
    if persist_ratio is None:
        return 0.0
    return _tri(persist_ratio, PERSIST_STRONG, PERSIST_WEAK)


def factor_concentration(concentration: float | None) -> float:
    """集中度因子：涨停是否挤在同一批概念里（分散 = 轮动）。"""
    if concentration is None:
        return 0.0
    return _tri(concentration, CONCENTRATION_STRUCT, CONCENTRATION_ROTATION)


def factor_streak(streak_max: int | None) -> float:
    """梯队高度因子。

    W2：``streak_max`` 统一为**实际连板数**（1 基）：0 = 无涨停、1 = 首板、
    2 = 二连板，依此类推。同样一份历史数据在 live 与回测必须传同一数值。
    ``None`` = 取数失败（中性、不参与），不能与 0 混。
    """
    if streak_max is None:
        return 0.0
    if streak_max >= STREAK_STRUCT + 1:
        return 1.0
    if streak_max >= STREAK_STRUCT:
        return 0.6
    if streak_max == STREAK_FLAT:
        return 0.0
    if streak_max == 1:
        return -0.4
    return -0.8


def factor_dominance(dominance: float | None) -> float:
    """龙头集中度因子：前 3 名成交额占比。"""
    if dominance is None:
        return 0.0
    return _tri(dominance, DOMINANCE_STRUCT, DOMINANCE_WEAK)


def breadth_state_of(breadth: dict) -> str | None:
    """宽度定性：``UP`` / ``DOWN`` / ``FLAT``；数据不可用 → ``None``。"""
    n = int(breadth.get("n") or 0)
    up = int(breadth.get("up") or 0)
    down = int(breadth.get("down") or 0)
    if n <= 0 and (up + down) <= 0:
        return None
    up_ratio = float(breadth.get("up_ratio") or (up / max(n, 1)))
    if up_ratio >= 0.70:
        return "UP"
    if up_ratio <= 0.35:
        return "DOWN"
    return "FLAT"


def _defense_check(breadth: dict, prev_limit_up: int | None,
                   index_drop: float | None = None) -> list[str]:
    """防御判据：赚钱效应消失或指数破位。命中任一条即防御（空列表 = 不防御）。

    D12-03（2026-12-07 实测）：旧判据同样被「涨停家数」挡住——
    ``上涨占比<35% 且涨停<40`` 这条，在涨停 55 家、跌停 50 家、下跌 3678 家的
    日子进不来，于是「告警喊了创业板 −2%」而「仓位纪律不动」两件事同时发生。
    现在：

    - 宽度崩塌与跌停家数解耦（不再要求涨停 <40）；
    - 增加**指数破位**判据（``index_drop`` = 创业板或主要指数当日跌幅），
      让「14:11 已发 INDEX_DROP 告警」这件事能真正压低仓位。
    """
    reasons: list[str] = []
    limit_up = int(breadth.get("limit_up") or 0)
    up_ratio = float(breadth.get("up_ratio") or 0.0)
    limit_down = int(breadth.get("limit_down") or 0)
    # D12-14：先确认宽度本身有数据。横截面为空时 ``up_ratio``/``limit_up``/
    # ``limit_down`` 全是 0，会让下面每条判据都「碰巧成立」——
    # 尤其 ``limit_down >= limit_up`` 在 0>=0 时恒真。空数据不是撤退的证据。
    n_total = int(breadth.get("n") or 0) or (
        int(breadth.get("up") or 0) + int(breadth.get("down") or 0)
        + int(breadth.get("flat") or 0))
    has_breadth = n_total > 0
    if has_breadth and up_ratio < 0.35 and (
            limit_down >= 40 or limit_down >= limit_up or limit_up < 40):
        reasons.append(
            f"上涨占比 {up_ratio:.0%} <35% 且跌停 {limit_down} 家 / 涨停 {limit_up} 家")
    if has_breadth and limit_down >= 20 and limit_down > limit_up:
        reasons.append(f"跌停 {limit_down} 家 > 涨停 {limit_up} 家")
    if prev_limit_up is not None and prev_limit_up >= 60 and limit_up <= prev_limit_up * 0.4:
        reasons.append(f"涨停由 {prev_limit_up} 家腰斩至 {limit_up} 家")
    if index_drop is not None and index_drop <= -2.0:
        reasons.append(f"主要指数当日 {index_drop:+.2f}% ≤−2%（指数破位，与告警联动）")
    return reasons


# ---------------------------------------------------------------- 主入口

def classify_regime(
    breadth: dict,
    *,
    persist_ratio: float | None = None,
    concentration: float | None = None,
    streak_max: int | None = None,
    dominance: float | None = None,
    prev_limit_up: int | None = None,
    structure_type: str | None = None,
    concentration_basis: str = "",
    index_drop: float | None = None,
    streak_coverage: dict | None = None,
) -> Regime:
    """判定今天的市场状态。

    :param breadth: 快照 ``breadth``。
    :param persist_ratio: 概念持续度（0~1），``None`` = 取不到。
    :param concentration: 涨停概念集中度（0~1），``None`` = 取不到。
    :param streak_max: 涨停池最高连板口径（见 ``factor_streak``）。
    :param dominance: 前 3 名龙头成交额占候选池比例（0~1）。
    :param prev_limit_up: 上一交易日涨停家数。
    :param structure_type: 旧结构判定，仅作证据展示，不参与计算。
    :param concentration_basis: 集中度的口径说明（概念并集 vs 单一主线），
        写进证据里防止把「重叠概念的并集」读成「单一主线」。
    :param index_drop: 主要指数当日跌幅（%，取最小值），用于把盘中
        「指数破位告警」联动成防御态（D12-03）。
    :param streak_coverage: 连板取数的 total/fetched/coverage；仅作证据，
        不改变因子分。覆盖不全时保留值并在 warnings 明示。
    """
    raw = {
        "persistence": persist_ratio,
        "concentration": concentration,
        "streak_max": streak_max,
        "dominance": dominance,
    }
    ok = {k: v is not None for k, v in raw.items()}
    n_avail = sum(ok.values())

    warnings = [f"{k} 取不到，该因子不参与判定" for k, v in ok.items() if not v]
    if (streak_coverage and int(streak_coverage.get("total") or 0) > 0
            and streak_coverage.get("coverage") not in (None, 1.0)):
        warnings.append(
            f"连板样本覆盖 {streak_coverage.get('fetched', 0)}/"
            f"{streak_coverage.get('total', 0)}（{streak_coverage.get('coverage', 0):.0%}）"
        )
    evidence: list[str] = []
    if persist_ratio is not None:
        evidence.append(
            f"今日前 {PERSIST_TOP_N} 强概念在过去 {PERSIST_DAYS} 日进入当日前 "
            f"{PERSIST_TOP_PCT:.0%} 的天数占比 {persist_ratio:.0%}"
        )
    if concentration is not None:
        evidence.append(f"涨停股落在同一批概念并集内的比例 {concentration:.0%}")
        if concentration_basis:
            evidence.append(concentration_basis)
    if streak_max is not None:
        evidence.append(
            "涨停池无涨停" if streak_max <= 0
            else f"涨停池最高 {streak_max} 连板"
        )
    if dominance is not None:
        evidence.append(f"前 3 名龙头成交额占候选池 {dominance:.0%}")

    # ---- 加权合成（只用可用因子，缺的因子不拖分也不提分）----
    # 权重来源三层，逐层叠加：
    #   ① 代码基线常量（W_*）—— 兜底
    #   ② factor_weights：复盘学习到的可调权重（有界、留痕、可回滚）
    #   ③ advisors：当前挂载顾问的偏好乘数（预置参数包，不生成代码）
    # 任何一层异常都退回上一层，绝不阻断判定。
    try:
        from kagent.strategy import factor_weights as fw

        w = fw.current()
        try:
            from kagent.agents import advisors as adv

            w = adv.apply_weight_bias(w)
        except Exception as exc:  # noqa: BLE001 - 顾问异常不影响权重本体
            from kagent.runtime import faults as _faults
            _faults.record('silent.strategy.regime:337', exc, kind="degraded")
    except Exception:  # noqa: BLE001 - 权重模块异常时退回代码基线，绝不阻断判定
        w = {"persist_ratio": W_PERSIST, "concentration": W_CONC,
             "streak_max": W_STREAK, "dominance": W_DOM}
    pairs = [
        (w.get("persist_ratio", W_PERSIST), factor_persistence(persist_ratio), ok["persistence"]),
        (w.get("concentration", W_CONC), factor_concentration(concentration), ok["concentration"]),
        (w.get("streak_max", W_STREAK), factor_streak(streak_max), ok["streak_max"]),
        (w.get("dominance", W_DOM), factor_dominance(dominance), ok["dominance"]),
    ]
    active_w = sum(w for w, _, use in pairs if use)
    score = round(_clamp(sum(w * f for w, f, use in pairs if use) / active_w), 3) if active_w else 0.0

    breadth_state = breadth_state_of(breadth)
    factors = {
        "persistence": persist_ratio,
        "persistence_factor": round(factor_persistence(persist_ratio), 3),
        "concentration": concentration,
        "concentration_factor": round(factor_concentration(concentration), 3),
        "streak_max": streak_max,
        "streak_factor": round(factor_streak(streak_max), 3),
        "dominance": dominance,
        "dominance_factor": round(factor_dominance(dominance), 3),
        "available_factors": n_avail,
        "breadth_state": breadth_state,
        "structure_type": structure_type,
        "prev_limit_up": prev_limit_up,
        "score": score,
        "input_digest": hashlib.sha1(json.dumps(
            raw, sort_keys=True, ensure_ascii=False, default=str
        ).encode("utf-8")).hexdigest()[:16],
        "streak_coverage": dict(streak_coverage or {}),
    }

    # 置信度 = 覆盖率 ×（基础 + 信号强度）。四个因子齐全且信号强烈才接近 0.9。
    coverage = n_avail / 4.0
    signal = min(1.0, abs(score) / 0.5)
    confidence = round(min(0.9, 0.15 + 0.75 * coverage * (0.5 + 0.5 * signal)), 3)

    def make(state: str, desc: str | None = None, *, can_open: bool,
             max_total: float, conf: float | None = None, ev: list[str] | None = None,
             fb: bool | None = None, score_override: float | None | str = "") -> Regime:
        """``score_override`` 传 ``None`` 表示「分数无意义」（如证据不足），
        缺省哨兵 ``""`` 表示沿用 ``score``。"""
        _score = score if score_override == "" else score_override
        return Regime(
            state=state,
            label=REGIME_LABEL[state],
            desc=desc or REGIME_DESC[state],
            score=_score,
            confidence=confidence if conf is None else round(conf, 3),
            factors=factors,
            evidence=evidence + (ev or []),
            warnings=list(warnings),
            fallback=(n_avail < 4) if fb is None else fb,
            can_open_new=can_open,
            max_total=max_total,
        )

    # ---- ① 防御优先：赚钱效应消失时，不谈结构 ----
    #
    # D12-14（实盘复现）：防御判据曾把「没有数据」误判成「市场在撤退」。
    # 盘前全A横截面还没就绪时 ``up_ratio=0/limit_up=0/limit_down=0``，
    # 命中 ``limit_down >= limit_up``（0>=0 恒真），于是每轮盘前都判 DEFENSE。
    # 现在 ``_defense_check`` 内部要求宽度非空（见该函数），
    # 空数据不再产生防御理由。
    #
    # 注意防御**不看因子数量**：指数破位/跌停成片是直接观测到的事实，
    # 不需要概念持续度之类的因子来佐证（见 test_regime_defense_on_index_breakdown）。
    defense = _defense_check(breadth, prev_limit_up, index_drop)
    if defense:
        return make(REGIME_DEFENSE, can_open=False, max_total=0.0,
                    conf=max(confidence, 0.6), ev=defense)

    # ---- ② 证据不足：只拦「结构市/轮动」这类需要因子支撑的结论 ----
    if n_avail < _MIN_FACTORS:
        # D12-14：``score`` 是「结构市程度」的合成分，因子不足时它主要由
        # 缺失因子按 0 参与算出，本身没有意义。留着 −1.0 会被界面读成
        # 「强烈看空」，与「证据不足」自相矛盾——这里显式置为 None，
        # 让下游只能读到「不知道」，读不到一个假的方向。
        return make(
            REGIME_DATA_MISSING, can_open=False, max_total=REGIME_MAX_TOTAL[REGIME_DATA_MISSING],
            fb=True,
            ev=[f"可用因子仅 {n_avail} 个（<{_MIN_FACTORS}），不足以判定市场状态"],
            score_override=None,
        )

    # ---- ③ 结构 / 轮动 ----
    if score >= SCORE_STRUCT:
        return make(REGIME_STRUCTURE, can_open=True, max_total=REGIME_MAX_TOTAL[REGIME_STRUCTURE],
                    ev=[f"综合分 {score:+.2f} ≥ {SCORE_STRUCT}：板块同步、持续、有梯队"])

    if score <= SCORE_ROTATION:
        ev = [f"综合分 {score:+.2f} ≤ {SCORE_ROTATION}：题材换手快、无梯队"]
        if breadth_state == "FLAT":
            ev.append("上涨占比中性、赚钱效应一般 → 只做确认后的低吸，不追")
        return make(REGIME_ROTATION, can_open=True, max_total=REGIME_MAX_TOTAL[REGIME_ROTATION], ev=ev)

    # ---- ④ 中间带：交给宽度定性 ----
    if breadth_state == "DOWN":
        return make(REGIME_TREND, "板块同步性弱、宽度向下——顺势防守，不开新仓。",
                    can_open=False, max_total=0.15,
                    ev=[f"综合分 {score:+.2f} 居中，且上涨占比偏低"])
    if breadth_state == "UP":
        return make(REGIME_TREND, "板块同步、宽度向上——顺势做，别在分歧日加仓。",
                    can_open=True, max_total=0.50,
                    ev=[f"综合分 {score:+.2f} 居中，但宽度向上"])
    return make(REGIME_TREND, can_open=True, max_total=REGIME_MAX_TOTAL[REGIME_TREND],
                ev=[f"综合分 {score:+.2f} 居中、宽度中性 → 震荡降仓"])


# ---------------------------------------------------------------- D11-05 权重敏感性

# 敏感性分析用的扰动幅度（每个因子单独 ±0.10，其余按原权重重归一）
_SENSITIVITY_WIGGLE = (-0.10, +0.10)


def weight_sensitivity(factors: dict) -> dict:
    """当前判定对**因子权重**有多敏感（D11-05）。

    背景：``W_PERSIST/CONC/STREAK/DOM = 0.40/0.30/0.20/0.10`` 这组权重在代码里
    没有说明来源，也无回测依据——而权重直接决定 ``state``，``state`` 又直接决定
    仓位上限 ``REGIME_MAX_TOTAL``。**等于「拍出来的权重直接等于仓位」。**

    这里不改权重，只如实量化：把每个因子的权重分别 ±0.10（其余重归一），
    看综合分与结论档位会不会翻转。**翻转越多的因子，就是越该去回测的那一个。**

    :param factors: ``classify_regime`` 结果里的 ``regime.factors``。
    :return: ``{base_score, base_band, weights, items, fragile, verdict}``
    """
    raw = {
        "persistence": factors.get("persistence"),
        "concentration": factors.get("concentration"),
        "streak_max": factors.get("streak_max"),
        "dominance": factors.get("dominance"),
    }
    fv = {
        "persistence": factors.get("persistence_factor", 0.0),
        "concentration": factors.get("concentration_factor", 0.0),
        "streak_max": factors.get("streak_factor", 0.0),
        "dominance": factors.get("dominance_factor", 0.0),
    }
    available = {k: (raw[k] is not None) for k in raw}
    base_weights = {"persistence": W_PERSIST, "concentration": W_CONC,
                    "streak_max": W_STREAK, "dominance": W_DOM}
    base_score = factors.get("score", 0.0)
    if not any(available.values()):
        return {"base_score": 0.0, "base_band": None, "weights": base_weights,
                "items": [], "fragile": [], "verdict": "无可用因子，无法评估敏感性"}

    def band(score: float) -> str:
        if score >= SCORE_STRUCT:
            return REGIME_STRUCTURE
        if score <= SCORE_ROTATION:
            return REGIME_ROTATION
        return REGIME_TREND

    base_band = band(base_score)
    items: list[dict] = []
    fragile: list[str] = []
    for k in base_weights:
        if not available[k]:
            continue
        for delta in _SENSITIVITY_WIGGLE:
            w = dict(base_weights)
            w[k] = max(0.01, w[k] + delta)
            active_w = sum(w[i] for i in w if available[i])
            if active_w <= 0:
                continue
            score = round(_clamp(sum(w[i] * fv[i] for i in w if available[i]) / active_w), 3)
            b = band(score)
            flips = b != base_band
            items.append({"factor": k, "delta": delta, "score": score, "band": b, "flips": flips})
            if flips:
                fragile.append(k)

    fragile = sorted(set(fragile))
    if fragile:
        verdict = (f"结论对 {'、'.join(fragile)} 的权重敏感（±0.10 即翻转档位）——"
                   f"这几个权重应当优先用历史数据回测，而不是沿用当前先验值")
    else:
        verdict = "结论对四因子权重不敏感（±0.10 内档位稳定）"
    return {
        "base_score": base_score,
        "base_band": base_band,
        "weights": base_weights,
        "items": items,
        "fragile": fragile,
        "verdict": verdict,
    }
