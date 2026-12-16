"""选股（selection）：当龙头已经封死，去同一主线里找「还没涨停、量价健康」的替代票。

## 为什么需要这一层

2026-12-02 的行动台三个买点标的全部收盘封死涨停，用户的原话是
「都是涨停票，无法买入」。此时正确的动作不是继续等这三只开板，而是问：

> 这条主线里，还有没有**没封板、但同样承接到资金**的票？

这正是实战里「龙头打不进去做补涨/做二线」的逻辑。本模块把这件事做成规则：

1. 候选来自**热概念的成分股**（``board_members``），而不是关键词匹配；
2. 逐条硬过滤（任一条不满足即淘汰，理由写进 ``rejected``）：
   - 已涨停/一字/涨停后开板 → 淘汰（买不到或赔率差）；
   - 当日涨幅 ≥ 延伸线（分板涨停幅 × 55%）→ 淘汰（追高）；
   - 量比 < 1（缩量）→ 淘汰；
   - 近 5 日涨幅 ≥ 20% → 淘汰（已充分兑现）；
   - 成交额 < ``MIN_AMOUNT_YI`` 亿 → 淘汰（没有流动性）；
   - ST / 北交所 → 淘汰（波动与流动性不适合本策略）；
3. 打分（0~100）三个维度：
   - ``fund`` 资金：主力净流入占成交额比例（越大越好）；
   - ``volume`` 量能：量比（适度放大最好，>3 视为情绪化扣分）；
   - ``position`` 位置：近 20 日涨幅越低越好（低位补涨空间大）；
4. 输出排序后的候选与**明确的淘汰理由**——「为什么不是它」和「为什么是它」一样重要。

## 边界

- 只出**观察候选**，不出买点；买点仍由行动台按 ATR/结构位给出；
- 全量扫描入参行，不再按前 60 只截断（D15-30：旧 ``[:MAX_CANDIDATES]`` 让
  229 只候选里的后 169 只从未被打分；``MAX_CANDIDATES`` 仅保留为兼容名字）；
- 缺失 ``chg_5d/chg_20d`` 时跳过对应过滤/给中性位置分——这是降级，不是「数据为 0」；
  生产快照现由 ``_build_snapshot`` 填充这两个字段，缺失会在数据质量里可见。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.data.limit_rules import board_of, is_st

MIN_AMOUNT_YI = 2.0        # 成交额下限（亿）
MIN_VOL_RATIO = 1.0        # 量比下限
MAX_GAIN_5D = 20.0         # 近 5 日涨幅上限（%）
EXTEND_RATIO = 0.55        # 当日涨幅 ≥ 涨停幅 × 此比例即视为「追高」
#: 兼容旧引用：0 表示不截断。旧实现按输入顺序取前 60 只，229 只里后 169 只从未
#: 打分；现在 ``build_candidates`` 默认扫描全部入参行（调用方负责只传入候选池）。
MAX_CANDIDATES = 0
MAX_OUTPUT = 5             # 最终输出条数（展示用，不代表全量通过数）

W_FUND, W_VOLUME, W_POSITION = 0.45, 0.30, 0.25


@dataclass
class Candidate:
    code: str
    name: str
    chg: float
    close: float
    amount_yi: float
    vol_ratio: float
    main_net_yi: float
    chg_5d: float | None
    chg_20d: float | None
    score: float
    parts: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "chg": self.chg, "close": self.close,
            "amount_yi": self.amount_yi, "vol_ratio": self.vol_ratio,
            "main_net_yi": self.main_net_yi, "chg_5d": self.chg_5d, "chg_20d": self.chg_20d,
            "score": self.score, "parts": self.parts, "reasons": list(self.reasons),
        }


def _limit_pct_of(code: str, name: str) -> float:
    if is_st(name):
        return 5.0
    return {"MAIN": 10.0, "GEM": 20.0, "STAR": 20.0, "BJ": 30.0}.get(board_of(code), 10.0)


def _score_fund(main_net: float, amount: float) -> float:
    """主力净流入 / 成交额，映射到 0~1（+8% 记满分，−8% 记 0）。"""
    if amount <= 0:
        return 0.0
    ratio = main_net / amount * 100
    return max(0.0, min(1.0, (ratio + 8.0) / 16.0))


def _score_volume(vol_ratio: float) -> float:
    """量比：1.0~2.5 为健康区间给高分，<1 缩量给低分，>3 情绪化扣分。"""
    if vol_ratio < 1.0:
        return max(0.0, vol_ratio - 0.5)
    if vol_ratio <= 2.5:
        return 0.6 + 0.4 * (vol_ratio - 1.0) / 1.5
    return max(0.2, 0.6 - (vol_ratio - 2.5) * 0.1)


def _score_position(chg_20d: float | None) -> float:
    """位置：近 20 日涨幅越低越好（0% → 1.0，40% → 0.0）。缺失给中性 0.5。"""
    if chg_20d is None:
        return 0.5
    return max(0.0, min(1.0, 1.0 - chg_20d / 40.0))


def evaluate_member(row: dict, *, sector_limit_ups: int = 0) -> tuple[Candidate | None, str]:
    """评估一只板块成分股。返回 ``(候选, "")`` 或 ``(None, 淘汰理由)``。"""
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    if not code:
        return None, "缺代码"
    if is_st(name):
        return None, "ST（波动与流动性不适合本策略）"
    if board_of(code) == "BJ":
        return None, "北交所（流动性不适合）"

    pre = float(row.get("pre_close") or 0)
    close = float(row.get("close") or 0)
    if pre <= 0 or close <= 0:
        return None, "缺昨收/现价"

    from kagent.strategy.actionability import classify_execution

    ex = classify_execution(
        code=code, name=name, close=close, pre_close=pre,
        high=row.get("high"), open_=row.get("open"), low=row.get("low"),
    )
    if ex.level in ("SEALED", "ONE_WORD"):
        return None, f"已涨停（{ex.label}），买不到"
    if ex.level == "LIMIT_UP_OPEN":
        return None, "涨停后开板，分歧方向未定"

    chg = float(row.get("chg") or 0.0)
    cap = _limit_pct_of(code, name)
    if chg >= cap * EXTEND_RATIO:
        return None, f"当日 {chg:+.2f}% 已达涨停幅 {cap:.0f}% 的 {EXTEND_RATIO:.0%}，追高"

    amount_yi = float(row.get("amount_yi") or (float(row.get("amount") or 0) / 1e8))
    if amount_yi < MIN_AMOUNT_YI:
        return None, f"成交额 {amount_yi:.1f} 亿 < {MIN_AMOUNT_YI:g} 亿（流动性不足）"

    vol_ratio = float(row.get("vol_ratio") or 0.0)
    if vol_ratio < MIN_VOL_RATIO:
        return None, f"量比 {vol_ratio:.2f} < {MIN_VOL_RATIO:g}（缩量）"

    chg_5d = row.get("chg_5d")
    if chg_5d is not None and float(chg_5d) >= MAX_GAIN_5D:
        return None, f"近 5 日已涨 {float(chg_5d):+.1f}% ≥ {MAX_GAIN_5D:g}%（涨透）"

    main_net_yi = float(row.get("main_net_yi") or (float(row.get("main_net") or 0) / 1e8))
    amount = amount_yi * 1e8
    chg_20d = None if row.get("chg_20d") is None else float(row["chg_20d"])

    fund = _score_fund(main_net_yi * 1e8, amount)
    vol = _score_volume(vol_ratio)
    pos = _score_position(chg_20d)
    score = round((W_FUND * fund + W_VOLUME * vol + W_POSITION * pos) * 100, 1)

    reasons = [
        f"当日 {chg:+.2f}%（距涨停还有 {cap - chg:.1f}pct 空间）",
        f"主力净流入 {main_net_yi:+.2f} 亿（占成交额 {main_net_yi / max(amount_yi, 1e-9) * 100:+.1f}%）",
        f"量比 {vol_ratio:.2f}",
    ]
    if chg_5d is not None:
        reasons.append(f"近 5 日 {float(chg_5d):+.1f}%")
    if sector_limit_ups:
        reasons.append(f"所属板块涨停 {sector_limit_ups} 家（主线仍在）")

    return Candidate(
        code=code, name=name, chg=round(chg, 2), close=round(close, 2),
        amount_yi=round(amount_yi, 2), vol_ratio=round(vol_ratio, 2),
        main_net_yi=round(main_net_yi, 2),
        chg_5d=None if chg_5d is None else round(float(chg_5d), 2),
        chg_20d=None if chg_20d is None else round(chg_20d, 2),
        score=score,
        parts={"fund": round(fund, 3), "volume": round(vol, 3), "position": round(pos, 3)},
        reasons=reasons,
    ), ""


def pick(candidates: list[Candidate], limit: int = MAX_OUTPUT) -> list[Candidate]:
    """按得分取前 N，并要求**代码不重复**。"""
    seen: set[str] = set()
    out: list[Candidate] = []
    for c in sorted(candidates, key=lambda x: -x.score):
        if c.code in seen:
            continue
        seen.add(c.code)
        out.append(c)
        if len(out) >= limit:
            break
    return out


def build_candidates(board_rows: list[dict], *, sector_limit_ups: int = 0,
                     limit: int = MAX_OUTPUT, max_scan: int | None = None) -> dict:
    """从一个候选行集合里挑出可买候选。

    :param board_rows: 候选行情行（含 ``chg/vol_ratio/main_net/chg_5d/chg_20d``）。
    :param limit: 最终展示条数（默认 5）；不等于通过数。
    :param max_scan: 可选扫描上限（缺省全部扫描）。仅用于调用方明确要截断时；
        结果里的 ``truncated_n`` 会写明被截断的数量，绝不静默。
    :return: ``{items, rejected_n, rejected_sample, scanned_n, passed_n, truncated_n}``
    """
    all_rows = list(board_rows or [])
    truncated_n = 0
    if max_scan and max_scan > 0 and len(all_rows) > max_scan:
        truncated_n = len(all_rows) - max_scan
        all_rows = all_rows[:max_scan]
    ok: list[Candidate] = []
    rejected = 0
    sample: list[str] = []
    for row in all_rows:
        cand, why = evaluate_member(row, sector_limit_ups=sector_limit_ups)
        if cand is None:
            rejected += 1
            if len(sample) < 5:
                sample.append(f"{row.get('name') or row.get('code')}：{why}")
            continue
        ok.append(cand)
    picked = pick(ok, limit=limit)
    return {
        "items": [c.to_dict() for c in picked],
        "rejected_n": rejected,
        "rejected_sample": sample,
        "scanned_n": len(all_rows),
        "passed_n": len(ok),
        "truncated_n": truncated_n,
        "output_truncated_n": max(0, len(ok) - len(picked)),
    }
