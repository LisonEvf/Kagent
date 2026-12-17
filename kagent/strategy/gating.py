"""判断门控（gating）：五张判断卡里，今天到底哪一张说了算。

## 为什么需要这一层

2026-12-02 18:00 的实测盘面（真实快照）：

| 卡 | 立场 | 置信度 |
|---|---|---|
| J1 主线方向 | OBSERVE 0.37 | 震荡 |
| J2 情绪位置 | OBSERVE 0.38 | 不温不火 |
| J3 流动性 | OBSERVE 0.36 | 存量博弈 |
| J4 大小盘风格 | OBSERVE 0.43 | 小盘略强 |
| **J5 板块轮动** | **ATTACK 0.90** | 数据中心喂资金 |

四张卡都在观望、唯独轮动卡高分看多，而行动台**照旧给 3 个买入计划**。
问题很清楚：每张卡独立发言，没有一个地方回答「**结论由谁决定**」。
用户因此只能自己把 5 张卡「逻辑地组合」起来——这正是他说做不到的事。

## 规则（纯规则，LLM 不参与，plan §0）

- **否决优先**：任一张卡立场为 ``DEFEND`` 且置信度 ≥ ``VETO_CONF``（0.60），
  该卡就拥有**否决权**，今天不开新仓（对应 plan §3 风控 Agent 否决权，但这里是
  判断层否决，不需要等 RiskAgent 单独点头）；
- **多数观望 = 不行动**：观望（OBSERVE）卡占比 ≥ ``OBSERVE_DOMINANT``（60%）时，
  无论有没有一张高分 ATTACK，都只允许「只做确认」——因为高分的那一张在
  「四张都没方向」的背景下大概率是噪音；
- **无分歧才给方向**：如果 ATTACK 与 DEFEND 同时存在且都够确定性，输出
  ``CONFLICT``（分歧），仓位打 ``CONFLICT_DISCOUNT`` 折，并列出双方；
- 最终 ``verdict`` 四档：``OPEN``（可开新仓）/ ``CONFIRM_ONLY``（只做确认）/
  ``HOLD_ONLY``（只处理持仓）/ ``CONFLICT``（分歧，降档）；
- 每一条判定都附 ``reason`` 与 ``cited``（引用了哪几张卡），UI 可以直接展示
  「今天听谁的、为什么」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

VETO_CONF = 0.60            # DEFEND 卡达到此置信度即拥有否决权
OBSERVE_DOMINANT = 0.60     # 观望卡占比 ≥ 此值 → 只做确认
ATTACK_CONF = 0.60          # ATTACK 卡够确定性才参与「方向」判定
CONFLICT_DISCOUNT = 0.5     # 分歧时的仓位折扣

# 「看空」与「否决」是两回事：
# - DEFEND 卡置信度 ≥ VETO_CONF 且很高（≥ 看多卡）→ 直接否决，只处理持仓；
# - DEFEND 卡置信度 ≥ ATTACK_CONF 但与看多卡**同场**、且没到否决线 → 分歧（CONFLICT），
#   仓位打 CONFLICT_DISCOUNT 折。
# 旧实现把 CONFLICT 判定放在否决之后，导致「否决」永远先命中、CONFLICT 成了死代码。

VERDICT_OPEN = "OPEN"
VERDICT_CONFIRM_ONLY = "CONFIRM_ONLY"
VERDICT_HOLD_ONLY = "HOLD_ONLY"
VERDICT_CONFLICT = "CONFLICT"

VERDICT_LABEL = {
    VERDICT_OPEN: "可以开新仓",
    VERDICT_CONFIRM_ONLY: "只做确认，不开新仓",
    VERDICT_HOLD_ONLY: "只处理持仓，不开新仓",
    VERDICT_CONFLICT: "判断分歧，降档行事",
}

# 各 verdict 的仓位系数（在 regime 预算之上再乘）
VERDICT_FACTOR = {
    VERDICT_OPEN: 1.0,
    VERDICT_CONFIRM_ONLY: 0.35,
    VERDICT_HOLD_ONLY: 0.0,
    VERDICT_CONFLICT: CONFLICT_DISCOUNT,
}


@dataclass
class Gate:
    verdict: str
    label: str
    factor: float                 # 仓位系数
    reason: str
    cited: list = field(default_factory=list)      # [(card_id, title, stance, evidence)]
    veto_card: str | None = None
    #: W4：这是风险偏好规则（否决优先/观望降档），不是统计概率或独立投票。
    rule_nature: str = "risk_preference_rule"
    statistical_probability: bool = False
    note: str = "否决/观望是多张相关卡的规则加权，不是独立投票、不是胜率。"

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "label": self.label,
            "factor": self.factor,
            "reason": self.reason,
            "cited": list(self.cited),
            "veto_card": self.veto_card,
            "rule_nature": self.rule_nature,
            "statistical_probability": self.statistical_probability,
            "note": self.note,
        }


def _stance(card: dict) -> str:
    return str(card.get("stance") or "OBSERVE").upper()


def _conf(card: dict) -> float:
    """取证据强度（兼容旧字段 confidence；两者都非概率）。"""
    try:
        value = card.get("evidence_strength")
        if value is None:
            value = card.get("confidence")
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _cite(card: dict) -> tuple:
    return (card.get("id"), card.get("title"), _stance(card), round(_conf(card), 3))


def gate(cards: list[dict]) -> Gate:
    """根据判断卡给出门控结论。``cards`` 为空时返回「只做确认」。"""
    cards = [c for c in (cards or []) if isinstance(c, dict)]
    if not cards:
        return Gate(VERDICT_CONFIRM_ONLY, VERDICT_LABEL[VERDICT_CONFIRM_ONLY],
                    VERDICT_FACTOR[VERDICT_CONFIRM_ONLY], "没有可用的判断卡 → 只做确认")

    n = len(cards)
    observes = [c for c in cards if _stance(c) == "OBSERVE"]
    defends = [c for c in cards if _stance(c) == "DEFEND"]
    attacks = [c for c in cards if _stance(c) == "ATTACK"]

    # ① 否决权：最强的 DEFEND 卡，且它比任何看多卡都更确定
    vetoes = sorted(defends, key=_conf, reverse=True)
    top_attack = max((_conf(c) for c in attacks), default=0.0)
    if vetoes and _conf(vetoes[0]) >= VETO_CONF and _conf(vetoes[0]) >= top_attack:
        v = vetoes[0]
        return Gate(
            VERDICT_HOLD_ONLY, VERDICT_LABEL[VERDICT_HOLD_ONLY], VERDICT_FACTOR[VERDICT_HOLD_ONLY],
            f"{v.get('id')}「{v.get('title')}」立场 DEFEND、证据分 {_conf(v):.2f} ≥ {VETO_CONF:.2f} "
            f"且不弱于看多卡（{top_attack:.2f}）→ 否决开新仓",
            cited=[_cite(v)] + [_cite(c) for c in defends[1:3]],
            veto_card=v.get("id"),
        )

    strong_attacks = [c for c in attacks if _conf(c) >= ATTACK_CONF]
    strong_defends = [c for c in defends if _conf(c) >= ATTACK_CONF]

    # ② 分歧：两边都有高确定性，且看空侧没到「压倒性」否决（见 ①）
    if strong_attacks and strong_defends:
        a = max(strong_attacks, key=_conf)
        d = max(strong_defends, key=_conf)
        return Gate(
            VERDICT_CONFLICT, VERDICT_LABEL[VERDICT_CONFLICT], VERDICT_FACTOR[VERDICT_CONFLICT],
            f"{a.get('id')} 看多（{_conf(a):.2f}）与 {d.get('id')} 看空（{_conf(d):.2f}）冲突 → 仓位打 "
            f"{CONFLICT_DISCOUNT:.0%} 折",
            cited=[_cite(a), _cite(d)],
        )

    # ③ 单边看空（无看多对手）→ 只处理持仓
    if strong_defends and not strong_attacks:
        d = max(strong_defends, key=_conf)
        return Gate(
            VERDICT_HOLD_ONLY, VERDICT_LABEL[VERDICT_HOLD_ONLY], VERDICT_FACTOR[VERDICT_HOLD_ONLY],
            f"{d.get('id')}「{d.get('title')}」DEFEND {_conf(d):.2f}（无看多卡对抗）→ 只处理持仓",
            cited=[_cite(d)],
        )

    # ③ 多数观望 → 只做确认（哪怕有一张高分 ATTACK）
    obs_ratio = len(observes) / n
    if obs_ratio >= OBSERVE_DOMINANT:
        extra = ""
        if strong_attacks:
            a = max(strong_attacks, key=_conf)
            extra = (f"；{a.get('id')} 虽 ATTACK {_conf(a):.2f}，但另 "
                     f"{len(observes)}/{n} 张卡在观望，单独一张看多不构成开仓理由")
        return Gate(
            VERDICT_CONFIRM_ONLY, VERDICT_LABEL[VERDICT_CONFIRM_ONLY],
            VERDICT_FACTOR[VERDICT_CONFIRM_ONLY],
            f"观望卡 {len(observes)}/{n}（{obs_ratio:.0%} ≥ {OBSERVE_DOMINANT:.0%}）→ 只做确认" + extra,
            cited=[_cite(c) for c in sorted(cards, key=_conf, reverse=True)[:3]],
        )

    # ④ 有明确方向且不冲突
    if strong_attacks:
        a = max(strong_attacks, key=_conf)
        return Gate(
            VERDICT_OPEN, VERDICT_LABEL[VERDICT_OPEN], VERDICT_FACTOR[VERDICT_OPEN],
            f"{a.get('id')}「{a.get('title')}」ATTACK {_conf(a):.2f}，且无否决、无分歧 → 可开新仓",
            cited=[_cite(c) for c in strong_attacks[:2]],
        )

    # ⑤ 全是弱信号
    return Gate(
        VERDICT_CONFIRM_ONLY, VERDICT_LABEL[VERDICT_CONFIRM_ONLY], VERDICT_FACTOR[VERDICT_CONFIRM_ONLY],
            f"没有任何卡达到 {ATTACK_CONF:.2f} 的证据分 → 只做确认",
        cited=[_cite(c) for c in sorted(cards, key=_conf, reverse=True)[:3]],
    )
