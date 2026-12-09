"""形态反转（Flip）：判断先被证实、随后又被证伪，要分清是**市场变了**还是**盘中诱骗**。

## 为什么要单独记这一层

用户的原话：

> 「也有可能证实后又证伪，要分清是市场发生了变化还是盘中的欺骗，
> 都要记录下来，以后做判断时可以应对。」

这是复盘里最容易漏、也最贵的一类样本。一个判断卡上午被采信、下午被证伪，
如果只记录"最终证伪"，就会丢掉最有价值的信息：**它曾经看起来成立过**。

而"曾经成立又反转"有两种完全不同的成因，处理方式相反：

| 成因 | 特征 | 下次该怎么办 |
|---|---|---|
| ``market_shift`` 市场变了 | 反转伴随**可观测的环境变化**（结构换挡、量能剧变、主线换人、指数大动） | 不是判错，**不该降低该判断的权重**；应加强"环境突变"的前置探测 |
| ``deception`` 盘中诱骗 | 反转**没有**环境变化，只是价格回来了（早盘拉升被吃、假突破） | 判据太敏感，**下次要加确认条件**（等收盘/等量能跟随） |
| ``indeterminate`` 无法判定 | 数据不够，分不清 | 保持原样，标记待补 |

**把 deception 当 market_shift** → 该加严的判据不加，反复被骗；
**把 market_shift 当 deception** → 正常变化时过度加严，错过机会。

## 判定依据（按证据强度排序）

1. **结构/主线变了** → 强证据，``market_shift``
2. **量能或宽度剧变**（超阈值） → 强证据，``market_shift``
3. **指数大幅波动**（如科创50 振幅 ≥3pct） → 中等证据，``market_shift``
4. 以上都没有，且价格从"确认位"回落到"证伪位" → ``deception``

判定顺序很重要：**先看环境有没有变，再谈是不是被骗**。反过来会习惯性把
所有反转归为"被骗"，而这恰恰是最容易自我安慰的解释。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = _ROOT / "data" / "memory" / "flips.jsonl"

_LOCK = threading.RLock()

CAUSE_MARKET_SHIFT = "market_shift"
CAUSE_DECEPTION = "deception"
CAUSE_INDETERMINATE = "indeterminate"

CAUSE_LABEL = {
    CAUSE_MARKET_SHIFT: "市场变了",
    CAUSE_DECEPTION: "盘中诱骗",
    CAUSE_INDETERMINATE: "无法判定",
}

# 环境突变的判定阈值（与 review_settlement 的口径保持一致，避免两处不一致）
SHIFT_LIMIT_UP = 0.60     # 涨停家数变化 ≥60%
SHIFT_UP_RATIO = 25.0     # 上涨占比 ±25pct
SHIFT_AMOUNT = 0.60       # 成交额变化 ≥60%
SHIFT_INDEX_RANGE = 3.0   # 科创50/创业板日内振幅 ≥3pct
SHIFT_STRUCTURE = True    # 结构判定本身变了 → 一定是市场变了


@dataclass
class Flip:
    """一次「证实后证伪」。"""

    card_id: str
    as_of: str
    title: str = ""
    confirmed_at: str = ""
    confirmed_by: list[str] = field(default_factory=list)     # 当时命中的验证点
    falsified_at: str = ""
    falsified_by: list[str] = field(default_factory=list)
    cause: str = ""
    evidence: list[str] = field(default_factory=list)         # 判定依据（人可读）
    lesson: str = ""                                          # 下次怎么应对
    detected_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id, "as_of": self.as_of, "title": self.title,
            "confirmed_at": self.confirmed_at, "confirmed_by": list(self.confirmed_by),
            "falsified_at": self.falsified_at, "falsified_by": list(self.falsified_by),
            "cause": self.cause, "cause_label": CAUSE_LABEL.get(self.cause, self.cause),
            "evidence": list(self.evidence), "lesson": self.lesson,
            "detected_at": self.detected_at or datetime.now().isoformat(timespec="seconds"),
        }


def _path() -> Path:
    env = os.environ.get("KAGENT_FLIPS_PATH")
    return Path(env) if env else DEFAULT_PATH


def _read() -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return out
    return out


def _append(rec: dict) -> None:
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.flips.persist", exc, kind="persist_failed")


def _rel(a: float, b: float) -> float:
    if a == 0:
        return 0.0 if b == 0 else 1.0
    return (b - a) / abs(a)


def diagnose(env_change: dict | None) -> tuple[str, list[str]]:
    """根据**环境变化证据**判定成因。返回 ``(cause, evidence)``。

    判定顺序：**先看环境有没有变，再说是不是被骗**。
    反过来（先假设被骗再找理由）是最容易自我安慰的路径。
    """
    if not env_change:
        return CAUSE_INDETERMINATE, ["缺少反转时刻的环境数据，无法判定"]

    evidence: list[str] = []

    # ① 结构变了 → 铁证
    if env_change.get("structure_changed"):
        evidence.append(
            f"结构由「{env_change.get('structure_before')}」变为"
            f"「{env_change.get('structure_after')}」")
        return CAUSE_MARKET_SHIFT, evidence

    # ② 量能 / 宽度剧变
    lu_b, lu_a = env_change.get("limit_up_before"), env_change.get("limit_up_after")
    if isinstance(lu_b, (int, float)) and isinstance(lu_a, (int, float)) and lu_b:
        rel = _rel(float(lu_b), float(lu_a))
        if abs(rel) >= SHIFT_LIMIT_UP:
            evidence.append(f"涨停家数 {lu_b} → {lu_a}（{rel:+.0%}）")
            return CAUSE_MARKET_SHIFT, evidence

    ur_b, ur_a = env_change.get("up_ratio_before"), env_change.get("up_ratio_after")
    if isinstance(ur_b, (int, float)) and isinstance(ur_a, (int, float)):
        d = (float(ur_a) - float(ur_b)) * 100
        if abs(d) >= SHIFT_UP_RATIO:
            evidence.append(f"上涨占比 {ur_b:.0%} → {ur_a:.0%}（{d:+.0f}pct）")
            return CAUSE_MARKET_SHIFT, evidence

    amt_b, amt_a = env_change.get("amount_before"), env_change.get("amount_after")
    if isinstance(amt_b, (int, float)) and isinstance(amt_a, (int, float)) and amt_b:
        rel = _rel(float(amt_b), float(amt_a))
        if abs(rel) >= SHIFT_AMOUNT:
            evidence.append(f"成交额 {amt_b:.0f} → {amt_a:.0f} 亿（{rel:+.0%}）")
            return CAUSE_MARKET_SHIFT, evidence

    # ③ 指数日内大幅波动
    idx_range = env_change.get("index_range_pct")
    if isinstance(idx_range, (int, float)) and abs(float(idx_range)) >= SHIFT_INDEX_RANGE:
        evidence.append(f"指数日内振幅 {idx_range:.1f}pct")
        return CAUSE_MARKET_SHIFT, evidence

    # ④ 环境没变，价格却从确认位回到证伪位 → 诱骗
    #    这是需要**小心措辞**的一类：我们说"没有可观测的环境变化"，
    #    而不是"一定被骗了"——如实描述证据边界。
    evidence.append("反转期间未观察到结构/量能/宽度/指数的换挡级变化")
    if env_change.get("price_note"):
        evidence.append(str(env_change["price_note"]))
    return CAUSE_DECEPTION, evidence


def lesson_for(cause: str) -> str:
    """针对成因给出**下次怎么应对**的具体做法。"""
    if cause == CAUSE_MARKET_SHIFT:
        return ("这不是判据的问题，是环境变了。下次不必收严这类判断，"
                "但要加一条前置探测：当结构/量能出现换挡级变化时，先冻结原判断再重新评估。")
    if cause == CAUSE_DECEPTION:
        return ("判据被盘中走势骗了。下次同类判断要加确认条件——"
                "例如要求「量能同步放大」或「临近尾盘仍在位上」，不要用单根分时确认。")
    return ("环境数据不足，无法判定成因。下次遇到同类反转时，先确认当时的量能与结构是否已记录。")


def record_flip(
    card_id: str,
    *,
    as_of: str,
    title: str = "",
    confirmed_at: str = "",
    confirmed_by: list[str] | None = None,
    falsified_at: str = "",
    falsified_by: list[str] | None = None,
    env_change: dict | None = None,
) -> dict:
    """记录一次「证实后证伪」并给出成因与教训。"""
    cause, evidence = diagnose(env_change)
    flip = Flip(
        card_id=str(card_id), as_of=str(as_of)[:10], title=title,
        confirmed_at=confirmed_at, confirmed_by=list(confirmed_by or []),
        falsified_at=falsified_at, falsified_by=list(falsified_by or []),
        cause=cause, evidence=evidence, lesson=lesson_for(cause),
    )
    row = flip.to_dict()
    _append(row)
    return row


def detect_from_timeline(timeline: list[dict]) -> list[dict]:
    """从验证时间线里找出**曾经采信过、后来又证伪**的卡。

    ``timeline`` 形如 ``[{card_id, from, to, at}, ...]``（旧→新）。
    """
    seen: dict[str, dict] = {}
    flips: list[dict] = []
    for ev in timeline:
        cid = str(ev.get("card_id") or "")
        if not cid:
            continue
        to = str(ev.get("to") or "")
        if to == "CONFIRMED":
            seen[cid] = ev
        elif to == "FALSIFIED" and cid in seen:
            flips.append({"card_id": cid,
                          "confirmed_at": str(seen[cid].get("at") or ""),
                          "falsified_at": str(ev.get("at") or "")})
            seen.pop(cid, None)
    return flips


def history(card_id: str = "", limit: int = 200) -> list[dict]:
    rows = _read()
    if card_id:
        rows = [r for r in rows if str(r.get("card_id")) == card_id]
    return rows[-limit:]


def stats() -> dict[str, Any]:
    rows = _read()
    by_cause: dict[str, int] = {}
    for r in rows:
        c = str(r.get("cause") or "")
        by_cause[c] = by_cause.get(c, 0) + 1
    return {"total": len(rows), "by_cause": by_cause,
            "labels": {k: CAUSE_LABEL.get(k, k) for k in by_cause}}


def clear() -> None:
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = [
    "CAUSE_DECEPTION",
    "CAUSE_INDETERMINATE",
    "CAUSE_LABEL",
    "CAUSE_MARKET_SHIFT",
    "Flip",
    "clear",
    "detect_from_timeline",
    "diagnose",
    "history",
    "lesson_for",
    "record_flip",
    "stats",
]