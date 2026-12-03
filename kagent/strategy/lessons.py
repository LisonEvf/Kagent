"""教训（lessons）：把归因结果翻译成「该改什么」，硬性要求「人工确认后才生效」。

## 设计原则（plan §0-5 的落地）

**教训不是参数。**本模块只产出 ``LessonProposal``：陈述、样本数、证据、建议的变更方向，
以及**是否达到样本门槛**。它绝不直接改写 ``regime`` / ``kelly`` / ``actionability``
的阈值——那些改动必须由人确认后走 DECISIONS 记录。

## 门槛（避免「一笔亏钱就改规则」）

| 建议类型 | 触发条件 | 门槛 |
|---|---|---|
| 入场确认收紧 | 被欺骗样本里，同一诱多特征（flag）占比 ≥ 60% | 该类样本 ≥ ``MIN_SAMPLES`` |
| 执行纪律 | 执行偏差 ≥ 1 笔 | 立即提示（纪律问题不需要统计意义） |
| 参数不动 | 模式内亏损占多数 | 模式内样本 ≥ ``MIN_SAMPLES`` |

样本不够时**照常展示但标「证据不足」**，不给「请改参数」的结论——
这是为了防止过拟合到几笔运气。

## 教训的去向

1. 写进历史页/纸面账户面板，供人看；
2. 作为 ``InsightRule`` 的候选（对接既有 ``kagent/rsi/contracts.py``），
   ``requires_human_confirm=True`` 永远为真；
3. **不注入 prompt、不改阈值**——除非人工确认。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.strategy import attribution as attr

MIN_SAMPLES = 5          # 统计类建议的最小样本
FLAG_SHARE = 0.60        # 同一诱多特征在「被欺骗」样本中的占比门槛

KIND_TIGHTEN_ENTRY = "TIGHTEN_ENTRY"
KIND_FIX_DISCIPLINE = "FIX_DISCIPLINE"
KIND_KEEP_PARAMS = "KEEP_PARAMS"
KIND_NEED_MORE_DATA = "NEED_MORE_DATA"

KIND_LABEL = {
    KIND_TIGHTEN_ENTRY: "收紧入场确认",
    KIND_FIX_DISCIPLINE: "修执行纪律",
    KIND_KEEP_PARAMS: "保持参数",
    KIND_NEED_MORE_DATA: "证据不足",
}

FLAG_TEXT = {
    "OPENED_BOARD": "买入当日涨停后开板（触板未封）",
    "EXTENDED": "买入当日已涨到接近涨停（高位延伸）",
    "WEAK_SEAL": "涨停但封单薄弱",
    "LONG_UPPER_SHADOW": "长上影线（冲高回落）",
    "HIGH_TURNOVER_REVERSAL": "放量收阴、振幅过大",
    "SOLD_AT_LOSS_AFTER_GAIN": "持有期曾明显浮盈、最终亏损离场",
    "OFF_PLAYBOOK": "没按剧本动作执行",
    "INSUFFICIENT_DATA": "缺行情，无法归因",
    "ON_PLAYBOOK": "按剧本执行",
}


@dataclass
class LessonProposal:
    kind: str
    label: str
    statement: str
    samples: int
    sufficient: bool
    evidence: list = field(default_factory=list)
    suggestion: str = ""
    requires_human_confirm: bool = True
    applies_to: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "label": self.label, "statement": self.statement,
            "samples": self.samples, "sufficient": self.sufficient,
            "evidence": list(self.evidence), "suggestion": self.suggestion,
            "requires_human_confirm": True, "applies_to": list(self.applies_to),
        }


def _flag_counts(items: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for it in items:
        for f in it.get("flags") or []:
            counts[f] = counts.get(f, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def build_lessons(summary: dict) -> dict:
    """从 ``attribution.summarize`` 的结果生成教训与提案。

    :return: ``{lessons: [LessonProposal...], headline, counts, gates}``
    """
    cats = summary.get("by_category") or {}
    pattern = cats.get(attr.PATTERN_LOSS) or {}
    deception = cats.get(attr.DECEPTION) or {}
    slip = cats.get(attr.EXECUTION_SLIP) or {}
    luck = cats.get(attr.LUCK) or {}

    proposals: list[LessonProposal] = []

    # ---- ① 被欺骗 → 收紧入场确认（需样本 + 特征集中）----
    n_d = int(deception.get("n") or 0)
    if n_d > 0:
        counts = _flag_counts(deception.get("samples") or [])
        top_flag, top_n = (next(iter(counts.items())) if counts else ("", 0))
        share = round(top_n / n_d, 3) if n_d else 0.0
        sufficient = n_d >= MIN_SAMPLES and share >= FLAG_SHARE
        if top_flag:
            statement = (f"{n_d} 笔亏损可归因为被盘中走势欺骗，其中 {top_n} 笔"
                         f"（{share:.0%}）带有「{FLAG_TEXT.get(top_flag, top_flag)}」特征")
            suggestion = {
                "OPENED_BOARD": "开板不追：只在「未开板 + 强度够」时允许入场，开板当日只观察",
                "EXTENDED": "把延伸线从涨停幅 70% 收紧，或要求次日回踩再买",
                "WEAK_SEAL": "把「封单/成交额」纳入入场门槛，弱封不追",
                "LONG_UPPER_SHADOW": "长上影当日不入场，改为等次日不破前低",
                "HIGH_TURNOVER_REVERSAL": "放量收阴不入场，改为缩量回踩才买",
                "SOLD_AT_LOSS_AFTER_GAIN": "加一条「浮盈 ≥3% 后回落 2% 减半」的上移规则",
            }.get(top_flag, "增加一条针对该特征的入场确认")
        else:
            statement = f"{n_d} 笔亏损可归因为被盘中走势欺骗，但没有共性特征"
            suggestion = "样本特征分散，先不做参数调整"
            sufficient = False
        proposals.append(LessonProposal(
            kind=KIND_TIGHTEN_ENTRY, label=KIND_LABEL[KIND_TIGHTEN_ENTRY],
            statement=statement, samples=n_d, sufficient=sufficient,
            evidence=[f"{FLAG_TEXT.get(k, k)} × {v}" for k, v in list(counts.items())[:4]],
            suggestion=suggestion, applies_to=[top_flag] if top_flag else [],
        ))

    # ---- ② 执行偏差 → 纪律（不需要统计意义）----
    n_s = int(slip.get("n") or 0)
    if n_s > 0:
        counts = _flag_counts(slip.get("samples") or [])
        proposals.append(LessonProposal(
            kind=KIND_FIX_DISCIPLINE, label=KIND_LABEL[KIND_FIX_DISCIPLINE],
            statement=f"{n_s} 笔属于执行偏差：系统给出「不可开仓/不可执行」的结论，账户仍然买入",
            samples=n_s, sufficient=True,
            evidence=[f"{FLAG_TEXT.get(k, k)} × {v}" for k, v in counts.items()],
            suggestion="在执行层加硬拦截（不可执行 → 拒绝纸面成交）；这是纪律问题，不是参数问题",
            applies_to=["OFF_PLAYBOOK"],
        ))

    # ---- ③ 模式内亏损占多数 → 明确「不改参数」----
    n_p = int(pattern.get("n") or 0)
    if n_p > 0 and n_p >= n_s + n_d:
        proposals.append(LessonProposal(
            kind=KIND_KEEP_PARAMS, label=KIND_LABEL[KIND_KEEP_PARAMS],
            statement=(f"{n_p} 笔属于模式内盈亏（平均 {pattern.get('avg_ret_pct'):+.2f}%，"
                       f"胜率 {(pattern.get('win_rate') or 0):.0%}）"),
            samples=n_p, sufficient=n_p >= MIN_SAMPLES,
            evidence=["这些亏损是策略成本，换样本仍会发生",
                      "如果据此收紧参数，会把有效信号一起过滤掉"],
            suggestion="不改参数；继续累计样本，直到该类别胜率显著低于盈亏平衡",
            applies_to=["PATTERN_LOSS"],
        ))

    # ---- ④ 样本不足 ----
    all_n = int(summary.get("total") or 0)
    if all_n < MIN_SAMPLES:
        proposals.append(LessonProposal(
            kind=KIND_NEED_MORE_DATA, label=KIND_LABEL[KIND_NEED_MORE_DATA],
            statement=f"已归因 {all_n} 笔，未达 {MIN_SAMPLES} 笔门槛，暂不下结论",
            samples=all_n, sufficient=False,
            evidence=["样本不足时的一切「规律」都可能是运气"],
            suggestion="继续让纸面账户跑，至少积累到门槛笔数",
        ))

    if luck.get("n"):
        proposals.append(LessonProposal(
            kind=KIND_NEED_MORE_DATA, label="剔除无法归因的样本",
            statement=f"{luck.get('n')} 笔缺行情或引用，已从统计中剔除",
            samples=int(luck.get("n") or 0), sufficient=False,
            evidence=["归因需要买入当日行情与剧本引用"],
            suggestion="检查数据链路；这些样本不参与调参",
        ))

    return {
        "lessons": [p.to_dict() for p in proposals],
        "headline": summary.get("headline") or "",
        "gates": {"min_samples": MIN_SAMPLES, "flag_share": FLAG_SHARE},
        "counts": {"pattern": n_p, "deception": n_d, "slip": n_s,
                   "luck": int(luck.get("n") or 0), "total": all_n},
        "auto_applied": False,   # 永远为 False：教训不会自动改成规则
    }