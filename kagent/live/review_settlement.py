"""复盘结算（Settlement）：用**次日实际走势**检验前一日复盘是否正确。

## 为什么不能靠"档案字段缺不缺"来判断复盘可信

用户的原话是：**「不可信是因为复盘总结没处理好，降级没有意义，要对比历史复盘
和其之后的市场，才知道是复盘错了还是市场变了」**。

这句话纠正了一个方向性错误。初版把"结构字段缺失/置信度漂移"当作历史不可信的
证据，然后给个"降级可用"的标签——那只是在**描述档案的质量**，并没有回答
"那天的复盘到底对不对"。档案字段再全，也可能是一次完全错误的复盘；
档案字段有缺，复盘本身照样可能精准。

**唯一能证明复盘对错的，是它之后市场实际怎么走。** 所以：

1. 取前一日复盘给出的**可检验命题**（结构判定、涨停家数、上涨占比、成交额、主线）；
2. 取**次日实际**（同为收盘口径，日 K / 当日快照）；
3. 逐条比对，判定 ``hit``（延续）/ ``miss``（未延续）/ ``changed``（幅度达换挡级）。

## 三种结案，但 ``changed`` 不是免责

| 结论 | 含义 | 该怎么处理 |
|---|---|---|
| ``hit`` | 复盘说 X，市场走成 X | 复盘有效，下次继续用这套推理 |
| ``miss`` | 复盘说 X，市场没走成 X **且没有可解释的外部变化** | **复盘错了**，要归因改进 |
| ``changed`` | 复盘说 X，市场走成 Y，且幅度达到换挡级别（**外部驱动未核验**） | 不计命中，不因幅度免责；留待核因 |

``changed`` 仍单列，方便看“是不是市场换挡”；但准确率分母包含它，
且必须存在外部驱动证据才有可能改判为免责。仅凭幅度大只能叫“大幅偏离”。

## 收盘后必须跑，过期必须补

- **收盘后自动结算**：每个交易日 15:05 之后，结算"上一个交易日"的复盘；
- **过期补算**：如果收盘时系统没运行，下次启动时**把断档的交易日全部补算**，
  不依赖"那天有没有人开着软件"。

## 判定阈值（写死在这里，便于核对）

复盘与次日的比较必须给"延续"留余量，否则任何微小波动都会被判成"复盘错了"。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from kagent.paths import data_root
DEFAULT_PATH = data_root() / "memory" / "review_settlement.jsonl"

_LOCK = threading.RLock()

# 判定阈值：复盘命题与次日实际的允许误差
#
# 这些值决定"复盘算对还是错"，必须保守——过早判错会让系统频繁自我否定。
TOL_LIMIT_UP = 0.40        # 涨停家数相对变化 ≤40% 视为延续
TOL_UP_RATIO = 12.0        # 上涨占比 ±12pct 视为延续
TOL_AMOUNT = 0.30          # 成交额相对变化 ≤30% 视为延续

# 注：容差比较一律用严格小于（``<``），恰好等于阈值时归入"偏差"。
# 用 ``<=`` 会让边界值被判成"延续"——而边界本来就是最可疑的一档，
# 该往严格一侧靠（宁可判偏差，也不要放过一个擦边的判断）。

# 换挡级偏离：仅代表幅度大，**不等于**已验证市场变了或复盘没错
BIG_LIMIT_UP = 0.60        # 涨停家数变化 ≥60%
BIG_UP_RATIO = 25.0        # 上涨占比 ±25pct
BIG_AMOUNT = 0.60          # 成交额变化 ≥60%


@dataclass
class DimResult:
    """单个维度的检验结果。"""

    dim: str
    label: str
    expected: Any
    actual: Any
    verdict: str = ""          # hit / miss / changed
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"dim": self.dim, "label": self.label,
                "expected": self.expected, "actual": self.actual,
                "verdict": self.verdict, "note": self.note}


@dataclass
class Settlement:
    """某一天的复盘结算结果。"""

    as_of: str                       # 被检验的复盘日（前一日）
    next_day: str                    # 用哪一天的实际走势检验
    dims: list[DimResult] = field(default_factory=list)
    verdict: str = ""                # hit / partly / miss / changed
    summary: str = ""
    settled_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of, "next_day": self.next_day,
            "dims": [d.to_dict() for d in self.dims],
            "verdict": self.verdict, "summary": self.summary,
            "settled_at": self.settled_at,
        }


def _path() -> Path:
    env = os.environ.get("KAGENT_SETTLEMENT_PATH")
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
    """追加一条结算（只追加：同一天重算会追加新记录，读取时取最新）。"""
    row = dict(rec)
    row.setdefault("settled_at", datetime.now().isoformat(timespec="seconds"))
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.settlement.persist", exc, kind="persist_failed")


def settled_days() -> set[str]:
    return {str(r.get("as_of") or "") for r in _read()}


def latest_settlements() -> dict[str, dict]:
    """每个复盘日的最新结算（重算时以最后一条为准）。"""
    out: dict[str, dict] = {}
    for r in _read():
        d = str(r.get("as_of") or "")
        if d:
            out[d] = r
    return out


# ---------------------------------------------------------------- 判定


def _rel(a: float, b: float) -> float:
    if a == 0:
        return 0.0 if b == 0 else 1.0
    return (b - a) / abs(a)


def judge_limit_up(expected: float | None, actual: float | None) -> DimResult:
    """涨停家数：复盘预期 vs 次日实际。"""
    d = DimResult("limit_up", "涨停家数", expected, actual)
    if expected is None or actual is None:
        d.verdict = "unknown"
        d.note = "缺数据"
        return d
    rel = _rel(float(expected), float(actual))
    if abs(rel) < TOL_LIMIT_UP:
        d.verdict = "hit"
        d.note = f"延续（{rel:+.0%}）"
    elif abs(rel) >= BIG_LIMIT_UP:
        d.verdict = "changed"
        d.note = (f"大幅偏离：涨停家数{'激增' if rel > 0 else '骤减'} {abs(rel):.0%}，"
                  "属换挡级波动；外部驱动未核验，不能据此判为“复盘没错”")
    else:
        d.verdict = "miss"
        # 复盘若预期"延续"而实际偏了，但没到换挡量级 → 复盘的判断偏了
        d.note = f"复盘偏差 {rel:+.0%}（未达换挡量级，属复盘判断偏了）"
    return d


def judge_up_ratio(expected: float | None, actual: float | None) -> DimResult:
    """上涨占比（0~1）：按百分点比较。"""
    d = DimResult("up_ratio", "上涨占比", expected, actual)
    if expected is None or actual is None:
        d.verdict = "unknown"
        d.note = "缺数据"
        return d
    delta = (float(actual) - float(expected)) * 100
    if abs(delta) < TOL_UP_RATIO:
        d.verdict = "hit"
        d.note = f"延续（{delta:+.1f}pct）"
    elif abs(delta) >= BIG_UP_RATIO:
        d.verdict = "changed"
        d.note = (f"大幅偏离：上涨占比{'扩张' if delta > 0 else '萎缩'} "
                  f"{abs(delta):.0f}pct，属换挡级波动；外部驱动未核验")
    else:
        d.verdict = "miss"
        d.note = f"复盘偏差 {delta:+.1f}pct（属复盘判断偏了）"
    return d


def judge_amount(expected: float | None, actual: float | None) -> DimResult:
    d = DimResult("amount", "两市成交", expected, actual)
    if not expected or not actual:
        d.verdict = "unknown"
        d.note = "缺数据"
        return d
    rel = _rel(float(expected), float(actual))
    if abs(rel) < TOL_AMOUNT:
        d.verdict = "hit"
        d.note = f"延续（{rel:+.0%}）"
    elif abs(rel) >= BIG_AMOUNT:
        d.verdict = "changed"
        d.note = (f"大幅偏离：{'放量' if rel > 0 else '缩量'} {abs(rel):.0%}，"
                  "属换挡级波动；外部驱动未核验")
    else:
        d.verdict = "miss"
        d.note = f"复盘偏差 {rel:+.0%}（属复盘判断偏了）"
    return d


def judge_structure(expected: str, actual: str) -> DimResult:
    """结构判定：复盘说 X，次日实际是不是 X。"""
    d = DimResult("structure", "市场结构", expected, actual)
    if not expected or not actual:
        d.verdict = "unknown"
        d.note = "缺数据（历史档案未记录结构）"
        return d
    if expected == actual:
        d.verdict = "hit"
        d.note = f"延续（仍为{actual}）"
    else:
        d.verdict = "miss"
        d.note = f"复盘判「{expected}」，次日实为「{actual}」——复盘错了"
    return d


def settle_day(
    as_of: str,
    expected: dict,
    actual: dict,
    *,
    next_day: str = "",
) -> Settlement:
    """结算**一个复盘日**。

    :param expected: 复盘日的判断 ``{structure, limit_up, up_ratio, amount_yi}``
    :param actual: 次日的实际 ``{structure, limit_up, up_ratio, amount_yi}``
    """
    s = Settlement(as_of=as_of, next_day=next_day or str(actual.get("as_of") or ""))
    s.dims = [
        judge_structure(str(expected.get("structure") or ""),
                        str(actual.get("structure") or "")),
        judge_limit_up(expected.get("limit_up"), actual.get("limit_up")),
        judge_up_ratio(expected.get("up_ratio"), actual.get("up_ratio")),
        judge_amount(expected.get("amount_yi"), actual.get("amount_yi")),
    ]
    valid = [x for x in s.dims if x.verdict != "unknown"]
    hits = sum(1 for x in valid if x.verdict == "hit")
    misses = sum(1 for x in valid if x.verdict == "miss")
    changes = sum(1 for x in valid if x.verdict == "changed")

    if not valid:
        s.verdict = "unknown"
        s.summary = "数据不足，无法结算"
    elif misses == 0 and changes == 0:
        s.verdict = "hit"
        s.summary = f"复盘成立：{hits} 个维度次日得到延续"
    elif misses == 0 and changes > 0:
        s.verdict = "changed"
        s.summary = (f"大幅偏离（{changes} 个维度换挡、{hits} 个延续）；"
                     "外部驱动未核验——不能据此说“复盘没错”，但也不直接判成判断错")
    elif misses > 0 and changes == 0:
        s.verdict = "miss"
        s.summary = f"复盘错了：{misses} 个维度次日未延续，且无换挡级变化"
    else:
        s.verdict = "partly"
        s.summary = (f"部分偏差：{misses} 个维度判断偏了，{changes} 个维度大幅偏离"
                     "（外部驱动未核验）")

    _append(s.to_dict())
    return s


# ---------------------------------------------------------------- 补算


def pending_days(
    review_days: list[str],
    actual_days: list[str],
    *,
    today: str = "",
) -> list[str]:
    """**待结算**的复盘日：有复盘、有次日实际、但还没结算过。

    这是"过期补上"的核心：不依赖当时是否运行，只看数据齐不齐。
    """
    done = settled_days()
    today = today or datetime.now().strftime("%Y-%m-%d")
    actual_set = set(actual_days)
    out = []
    for d in sorted(set(review_days)):
        if d in done:
            continue
        # 次日必须在 actual_days 里（即已经有了那天的实际走势）
        nxt = _next_calendar_day(d)
        if nxt in actual_set and nxt < today:
            out.append(d)
    return out


def _next_calendar_day(d: str) -> str:
    try:
        return (datetime.strptime(d[:10], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _next_trading_day(d: str) -> str:
    """下一个**交易日**（周五复盘 → 下周一实际）。

    D15-24：结算原先用 ``_next_calendar_day`` —— 12-04→12-05(周六)、
    12-11→12-12(周六) 永远取不到实际数据 → 这些复盘永远无法结算。
    非交易日 / 缺日历时退回日历次日（不抛）。
    """
    try:
        from kagent.data.calendar import next_trading_day

        return next_trading_day(d)
    except Exception:  # noqa: BLE001 - 日历不可用时退回旧语义
        return _next_calendar_day(d)


def backfill(fetch_actual, review_days: list[dict]) -> list[dict]:
    """把断档的复盘日**一次性补算**。

    :param fetch_actual: ``(date) -> dict|None`` 取某日实际走势
    :param review_days: ``[{as_of, structure, limit_up, up_ratio, amount_yi}]``
    :return: 本次新结算的记录
    """
    done = settled_days()
    out: list[dict] = []
    for rev in sorted(review_days, key=lambda x: str(x.get("as_of") or "")):
        d = str(rev.get("as_of") or "")[:10]
        if not d or d in done:
            continue
        nxt = _next_trading_day(d)
        if not nxt:
            continue
        act = fetch_actual(nxt)
        if not act:
            continue          # 那天没有实际数据（非交易日/还没到）
        s = settle_day(d, rev, act, next_day=nxt)
        out.append(s.to_dict())
    return out


def stats(*, only_days: set[str] | None = None) -> dict[str, Any]:
    """复盘准确率统计：**这是"历史判断能不能提升决策"的直接证据**。"""
    latest = latest_settlements()
    rows = list(latest.values())
    if only_days is not None:
        rows = [r for r in rows if str(r.get("as_of") or r.get("date") or "") in only_days]
    by_verdict: dict[str, int] = {}
    by_dim: dict[str, dict[str, int]] = {}
    for r in rows:
        v = str(r.get("verdict") or "")
        by_verdict[v] = by_verdict.get(v, 0) + 1
        for d in r.get("dims") or []:
            dim = str(d.get("dim") or "")
            vd = str(d.get("verdict") or "")
            slot = by_dim.setdefault(dim, {})
            slot[vd] = slot.get(vd, 0) + 1

    settled = sum(by_verdict.get(k, 0) for k in ("hit", "miss", "partly", "changed"))
    # 严格命中把所有已结算日都放进分母。changed 是由“幅度够大”机械判定的，
    # 没有核验外部驱动，不能把它当免责项从准确率里删掉。它仍单列，方便审计。
    hits = by_verdict.get("hit", 0)
    misses = by_verdict.get("miss", 0)
    partly = by_verdict.get("partly", 0)
    changed = by_verdict.get("changed", 0)
    resolved = hits + partly + misses + changed
    acc = (hits / resolved) if resolved else None
    return {
        "total": len(rows),
        "by_verdict": by_verdict,
        "by_dim": by_dim,
        "settled": settled,
        "hit": hits,
        "miss": misses,
        "partly": partly,
        "changed": changed,
        "resolved": resolved,
        "accuracy_basis": "hit / (hit + partly + miss + changed)；changed 未核外因，不算命中",
        "sample_basis": ("only_usable_days" if only_days is not None else "all_latest_settlements"),
        "accuracy": round(acc, 4) if acc is not None else None,
    }


def clear() -> None:
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = [
    "BIG_AMOUNT",
    "BIG_LIMIT_UP",
    "BIG_UP_RATIO",
    "TOL_AMOUNT",
    "TOL_LIMIT_UP",
    "TOL_UP_RATIO",
    "Settlement",
    "backfill",
    "clear",
    "judge_amount",
    "judge_limit_up",
    "judge_structure",
    "judge_up_ratio",
    "latest_settlements",
    "pending_days",
    "settle_day",
    "settled_days",
    "stats",
]
