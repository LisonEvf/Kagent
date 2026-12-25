"""收盘复盘：从证伪档案里归因，给出**因子权重的调整建议**（不自动生效）。

## 为什么建议与执行分开

用户要求"权重有界浮动 + 全留痕可回滚"，并且**建议不自动生效**。这条约束是对的：
自动调权会让系统在几次判断错之后越来越自信地错下去，而没有人能追责——
"为什么今天仓位是 30%" 会变成一句"模型自己调的"。

所以这里只做**归因 → 建议**：算出"哪个因子的判断反复错、应该往哪边调、调多少"，
把建议连同证据摆出来，等你确认。

## 归因口径（决定能不能调权）

默认只用**不可变 prediction ledger** 里冻结并到期的预测：
``confirmed`` 与 ``falsified`` 对称进入对/错统计，不再用“cause 必须等于
wrong_judgement”过滤掉自动证伪。后者是旧 ``verdict_log`` 的迁移口径：
同 ID 反复重建 + 同日封盘，导致它不能证明“昨天的判断对不对”。需要复核
旧账时显式设置 ``KAGENT_ALLOW_LEGACY_WEIGHTS=1``。

## 调整规则（每次都很克制）

- 某因子关联的判断错得越多 → 权重下调；对得越多 → 上调；
- 单次幅度受 ``factor_weights.MAX_STEP`` 限制（相对当前值 ±25%）；
- 总权重永远归一化到 1，且每个因子被夹在基线的 ``[0.5x, 2.0x]`` 内。
"""

from __future__ import annotations

import os
from typing import Any

from kagent.strategy import factor_weights as fw

# 判断卡主题 → 主要依赖的因子
#
# 5 张判断卡各自吃不同的因子（见 judgements_parts）：这张表把"哪张卡错了"
# 翻译成"哪个因子该为它负责"。一个主题可以对应多个因子，按 ``WEIGHTS`` 分摊。
THEME_FACTORS: dict[int, dict[str, float]] = {
    1: {"dominance": 0.5, "persist_ratio": 0.5},   # 主线方向
    2: {"streak_max": 0.6, "dominance": 0.4},      # 情绪位
    3: {"persist_ratio": 1.0},                     # 持续性
    4: {"concentration": 0.6, "dominance": 0.4},   # 大小盘 / 风格
    5: {"concentration": 1.0},                     # 板块轮动
}

# 只有这些归因才进入权重调整
ADJUSTABLE_CAUSES = {"wrong_judgement"}

# 学习率：每单位「净错误率」对应多少权重变化（再被 MAX_STEP 夹住）
LEARNING_RATE = 0.35


def _failing_factor(rec: dict) -> list[tuple[str, float]]:
    """一条结案判断「该由哪个因子负责」。"""
    theme = int(rec.get("theme") or 0)
    mapping = THEME_FACTORS.get(theme)
    if mapping:
        return list(mapping.items())
    # 主题未知：把它平摊到全部因子（信息不足时不要偏袒某个因子）
    n = len(fw.BASELINE)
    return [(k, 1.0 / n) for k in fw.BASELINE]


def analyze(since: str = "") -> dict[str, Any]:
    """从**不可变、已到期的预测**给出权重调整建议。

    返回结构：
    - ``samples``：有效已决预测数（confirmed / falsified 对称计入）
    - ``per_factor``：每个因子的对/错计数与建议权重
    - ``suggested``：建议后的完整权重（已归一化、已夹边界）
    - ``can_apply``：样本量是否够
    - ``reason``：不能调整时的原因

    兼容：若新预测账本还不存在（升级前/隔离测试），退回旧的 verdict_log，
    但旧口径只作为迁移诊断，**一旦新账本出现就不再拿旧卡数据调权**。
    """
    from kagent.live import prediction_ledger as pl
    from kagent.live import verdict_ledger as vl

    # 默认只认不可变预测账本。账本尚无记录时，不退回可能被同 ID nowcast
    # 污染的旧 verdict_log；迁移复核必须显式开 legacy 开关。
    legacy_mode = os.environ.get("KAGENT_ALLOW_LEGACY_WEIGHTS") == "1"
    prediction_mode = not legacy_mode
    if prediction_mode:
        seals = []
        for r in pl.resolved():
            if since and str(r.get("as_of") or "") < since:
                continue
            seals.append({
                "outcome": r.get("outcome"),
                "theme": int(r.get("seq") or 0),
                "confidence": r.get("confidence"),
                "cause": ("wrong_judgement" if r.get("outcome") == "falsified" else ""),
                "prediction_id": r.get("prediction_id"),
                "as_of": r.get("as_of"),
            })
        source = "immutable_predictions"
        min_samples = pl.MIN_WEIGHT_SAMPLES
    else:
        # 只用于升级前/迁移诊断：valid 由 unique_seals 处理。
        seals = vl.unique_seals(since=since)
        source = "legacy_verdict_log"
        min_samples = fw.MIN_SAMPLES

    # 每个因子的「净错误分」：wrong_judgement 记为 +1（该下调），
    # confirmed 记为 −1（该上调，因为因子给对了信号）
    score: dict[str, float] = {k: 0.0 for k in fw.BASELINE}
    hits: dict[str, int] = {k: 0 for k in fw.BASELINE}
    misses: dict[str, int] = {k: 0 for k in fw.BASELINE}
    used = 0

    # D15-24：旧结案 theme 恒 0（字段名写错，读 theme 不是 seq）。旧账不能改写
    # （append-only），读侧用 judgement_history 的 card_id→seq 补主题。
    theme_by_card: dict[str, int] = {}
    try:
        from kagent.live import memory_mirror

        theme_by_card = memory_mirror.seq_by_card()
    except Exception:  # noqa: BLE001 - 回填失败就按 theme=0（平摊）处理
        theme_by_card = {}

    for r in seals:
        outcome = str(r.get("outcome") or "")
        cause = str(r.get("cause") or "")
        if outcome not in ("confirmed", "falsified"):
            continue
        is_wrong = outcome == "falsified"
        # 旧账本保留历史归因筛选；新账本是对**冻结的到期预测**做的二元结果，
        # confirmed 与 falsified 都必须对称进入统计，否则只会用胜利样本调权。
        if (not prediction_mode) and is_wrong and cause not in ADJUSTABLE_CAUSES:
            continue
        used += 1
        sign = 1.0 if is_wrong else -1.0
        rec = r
        if (not prediction_mode) and int(r.get("theme") or 0) == 0:
            t = theme_by_card.get(str(r.get("card_id") or ""))
            if t:
                rec = {**r, "theme": t}
        for factor, share in _failing_factor(rec):
            if factor not in score:
                continue
            score[factor] += sign * share
            if is_wrong:
                misses[factor] += 1
            else:
                hits[factor] += 1

    cur = fw.current()
    if prediction_mode:
        ok = used >= min_samples
        why = ("" if ok else
               f"有效预测不足（{used}/{min_samples}）；预测账本未到门槛时不做推断")
    else:
        ok, why = fw.can_adjust(used)

    total_abs = sum(abs(v) for v in score.values()) or 1.0
    proposed: dict[str, float] = {}
    explanation: list[str] = []
    for factor, base in cur.items():
        # score > 0 = 该因子负责的判断错得多 → 下调；score < 0 = 对得多 → 上调。
        # 曾经把方向写反（rel<0 时上调），实测表现为"越错权重越高"。
        rel = (score[factor] / total_abs) * LEARNING_RATE if total_abs else 0.0
        target = base * (1.0 - rel)
        if not ok:
            target = base
        clamped = fw.clamp_step(base, target)
        proposed[factor] = clamped
        if abs(clamped - base) > 1e-6:
            direction = "下调" if clamped < base else "上调"
            explanation.append(
                f"{fw.FACTOR_LABEL.get(factor, factor)}：{direction} "
                f"{base:.2f} → {clamped:.2f}（对 {hits[factor]} / 错 {misses[factor]}）"
            )

    suggested = fw._normalize(proposed)
    bounds = fw.bounds()
    per_factor = {
        k: {
            "label": fw.FACTOR_LABEL.get(k, k),
            "current": round(cur[k], 4),
            "suggested": round(suggested[k], 4),
            "hits": hits[k],
            "misses": misses[k],
            "baseline": fw.BASELINE[k],
            "bounds": list(bounds[k]),
        }
        for k in fw.BASELINE
    }

    return {
        "samples": used,
        "min_samples": min_samples,
        "can_apply": ok,
        "reason": why or ("" if ok else "样本不足"),
        "source": source,
        "per_factor": per_factor,
        "suggested": {k: round(v, 4) for k, v in suggested.items()},
        "current": {k: round(v, 4) for k, v in cur.items()},
        "explanation": explanation,
        "changed": any(abs(suggested[k] - cur[k]) > 1e-6 for k in cur),
        "ignored_causes": [] if prediction_mode else sorted(
            {str(r.get("cause")) for r in seals
             if str(r.get("outcome")) == "falsified"
             and str(r.get("cause") or "") not in ADJUSTABLE_CAUSES
             and str(r.get("cause") or "")}
        ),
    }


def apply_suggestion(since: str = "", *, by: str = "human") -> dict:
    """把当前建议**落盘生效**（需人工确认后调用）。"""
    res = analyze(since=since)
    if not res["can_apply"]:
        raise PermissionError(res["reason"])
    if not res["changed"]:
        return {"applied": False, "reason": "建议与当前权重一致，无需调整", **res}
    after = fw.apply(
        res["suggested"],
        reason="；".join(res["explanation"]) or "复盘归因调整",
        samples=res["samples"],
        by=by,
    )
    return {"applied": True, "after": after, **res}


__all__ = ["ADJUSTABLE_CAUSES", "LEARNING_RATE", "THEME_FACTORS",
           "analyze", "apply_suggestion"]
