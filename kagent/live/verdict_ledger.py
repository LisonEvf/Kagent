"""证伪档案（Verdict Ledger）：每一条判断的「判了什么 / 后来怎样」都留痕。

## 为什么需要这一层

系统每天生成 5 张判断卡，次日由三段验证打勾。但**验证只是覆盖当前状态**：
昨天说"主线抱团"，今天证伪了，那条"我错在哪"的信息会被下一次快照冲掉；
而你真正需要积累的恰恰是这些——**哪些判断反复错、错在哪一类**。

所以这里是一份**只追加、不改写**的档案，与 ``memory_mirror``（日终快照/
盘中轨迹）分工不同：

| 文件 | 内容 | 写入 |
|---|---|---|
| ``judgement_history.jsonl`` | 快照视角：某时刻这批卡长什么样 | 覆盖式追加 |
| ``verdict_log.jsonl``（本模块） | 判断视角：某条判断怎么结案的 | 只追加 |

## 三条设计约束（踩过的坑）

1. **只追加**：结案后再改就等于篡改历史。要修正就追加一条 ``amend`` 记录。
2. **必须能补录**：自动验证只能拿到"数值型"结论；"主线判断对不对"这种
   需要人补一句话。所以每条未结案判断都会算 ``due``，到期提醒你补。
3. **到期不等于逾期就丢**：``pending`` 的会一直挂在"待补"里，不会因为过了
   几天就自动消失——那正是最需要回看的部分。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()

# 归档路径：与其它记忆文件同目录（data/memory/），可用环境变量覆盖（测试用临时目录）
from kagent.paths import data_root
DEFAULT_PATH = data_root() / "memory" / "verdict_log.jsonl"
#: 失效标注（append-only，不改写旧账）：测试夹具 / 坏数据 claim / 不可信样本。
INVALID_PATH = data_root() / "memory" / "verdict_invalid.jsonl"

# 记录类型
KIND_SEAL = "seal"        # 结案（自动或人工）
KIND_AMEND = "amend"      # 事后修正（不改原记录，追加一条）
KIND_NOTE = "note"        # 纯备注（补充"为什么错"）
KIND_INVALID = "invalid"  # 失效标注（单独文件，不写进 ledger）

# 结案结果
OUTCOME_CONFIRMED = "confirmed"     # 判断对（采信）
OUTCOME_FALSIFIED = "falsified"     # 判断错（证伪）
OUTCOME_EXPIRED = "expired"         # 到期无数据可用，作废
OUTCOME_PENDING = "pending"         # 未结案

# 归因分类（与 lessons.py 的口径对齐，供第 6 步复盘加权用）
CAUSE_INSIDE = "pattern_inside"     # 模式内亏损：按规则做、按规则止损（策略成本）
CAUSE_DECEPTION = "deception"       # 被盘中走势欺骗
CAUSE_EXECUTION = "execution"       # 执行偏差（说别买却买了）
CAUSE_DATA = "data_missing"         # 数据缺失，无法归因
CAUSE_JUDGEMENT = "wrong_judgement"  # 判断本身错了（可用来调因子权重）
CAUSE_OTHER = "other"

CAUSES = (CAUSE_INSIDE, CAUSE_DECEPTION, CAUSE_EXECUTION,
          CAUSE_DATA, CAUSE_JUDGEMENT, CAUSE_OTHER)


def _path() -> Path:
    env = os.environ.get("KAGENT_VERDICT_LEDGER_PATH")
    if env:
        return Path(env)
    return DEFAULT_PATH


def _invalid_path() -> Path:
    """失效标注文件。测试里只改了 ledger 路径时，自动用同目录的兄弟文件（隔离）。"""
    env = os.environ.get("KAGENT_VERDICT_INVALID_PATH")
    if env:
        return Path(env)
    lp = os.environ.get("KAGENT_VERDICT_LEDGER_PATH")
    if lp:
        return Path(lp).with_name("verdict_invalid.jsonl")
    return INVALID_PATH


def invalid_ids() -> dict[str, str]:
    """``card_id -> 失效原因``（最新一条为准）——账本只追加，不改写旧记录。"""
    p = _invalid_path()
    if not p.exists():
        return {}
    out: dict[str, str] = {}
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                cid = str(r.get("card_id") or "")
                if cid:
                    out[cid] = str(r.get("reason") or "invalid")
    except OSError:
        return out
    return out


def mark_invalid(card_id: str, reason: str, *, by: str = "auto") -> dict:
    """把一条结案标为**失效**（不删除、不改写原记录；幂等）。

    用于：测试夹具、坏数据日（成交 0 亿等）、其他不可信样本。
    ``stats()`` 与 ``review_weights`` 都按 ``invalid_ids()`` 排除它们。
    """
    cid = str(card_id or "")
    if not cid:
        return {"kind": KIND_INVALID, "card_id": "", "reason": reason}
    cur = invalid_ids()
    if cid in cur:
        return {"kind": KIND_INVALID, "card_id": cid, "reason": cur[cid],
                "already": True, "by": by}
    rec = {"kind": KIND_INVALID, "card_id": cid,
           "reason": str(reason or "invalid")[:200], "by": by,
           "at": datetime.now().isoformat(timespec="seconds")}
    try:
        p = _invalid_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.verdict_ledger.invalid_persist", exc, kind="persist_failed")
    return rec


def _read_all() -> list[dict]:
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
                    continue          # 半行/手工编辑 → 跳过
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return out
    return out


def append(rec: dict) -> dict:
    """追加一条档案记录。**写失败不抛**（档案失败不应阻断判断流程）。"""
    row = dict(rec)
    row.setdefault("at", datetime.now().isoformat(timespec="seconds"))
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.verdict_ledger.persist", exc, kind="persist_failed")
    return row


def infer_cause(card: dict, *, status: str, flipped: bool = False) -> str:
    """给一条**自动结案**的判据推断归因（规则判定，LLM 不参与）。

    ## 为什么需要

    ``verdict_log`` 26 条结案里 25 条 ``cause`` 为空，而 ``review_weights`` 只认
    ``wrong_judgement`` —— 于是学习链路从入口就断掉（筛出 1/18 条可用样本，
    永远低于 20 的门槛）。根因是 ``memory_mirror._seal_if_new`` 调 ``seal()``
    时没传 cause，而 ``seal()`` 的默认值就是空串。

    ## 归因规则（保守优先）

    | 情况 | 归因 | 含义 |
    |---|---|---|
    | 验证时数据缺失 | ``data_missing`` | 没数可依，不算判断错 |
    | 盘中曾出现相反结论 | ``deception`` | 被走势欺骗，改权重解决不了 |
    | 其余（正常采信/证伪） | ``pattern_inside`` | 按规则成立，是策略成本 |

    **绝不返回 ``wrong_judgement``**：它是 ``review_weights`` 唯一的调权开关，
    必须由人来认。让机器自动判定「判断本身错了」，等于让系统自己决定往哪个
    方向改权重——那正是闭环自欺的入口。

    :param card: 判断卡（读 ``verification`` 等字段）
    :param status: ``CONFIRMED`` / ``FALSIFIED``
    :param flipped: 该卡当天是否出现过相反结论（盘中轨迹）
    """
    ver = card.get("verification")
    if isinstance(ver, dict):
        missing = ver.get("missing") or ver.get("missing_inputs")
        if missing:
            return CAUSE_DATA
        # quality 非 ok 也视为数据不可靠
        if str(ver.get("quality") or "") not in ("", "ok"):
            return CAUSE_DATA
    if flipped:
        return CAUSE_DECEPTION
    return CAUSE_INSIDE


def seal(
    card: dict,
    *,
    as_of: str,
    outcome: str,
    verified_at: str = "",
    actual: dict | None = None,
    cause: str = "",
    note: str = "",
    by: str = "auto",
) -> dict:
    """结案一条判断（自动验证或人工补录都走这里）。

    :param card: 判断卡（取 id / 主题 / 结论 / 证伪条件）
    :param as_of: 这条判断是**哪个交易日**做的
    :param outcome: confirmed / falsified / expired
    :param actual: 实际发生的情况（数值证据），供复盘时回看"当时到底发生了啥"
    :param cause: 归因（wrong_judgement 这类会进入第 6 步的因子权重调整依据）
    :param by: auto = 三段验证自动；human = 人工补录
    """
    if outcome not in (OUTCOME_CONFIRMED, OUTCOME_FALSIFIED, OUTCOME_EXPIRED):
        raise ValueError(f"非法 outcome：{outcome}")
    if cause and cause not in CAUSES:
        cause = CAUSE_OTHER
    return append({
        "kind": KIND_SEAL,
        "card_id": str(card.get("id") or ""),
        "as_of": str(as_of)[:10],
        "theme": _theme_id(card),
        "title": str(card.get("title") or "")[:120],
        "claim": str(card.get("claim") or "")[:400],
        "stance": str(card.get("stance") or ""),
        "confidence": card.get("confidence"),
        "falsify": [str(x) for x in (card.get("falsify") or [])][:5],
        "outcome": outcome,
        "cause": cause,
        "verified_at": verified_at or datetime.now().isoformat(timespec="seconds"),
        "actual": actual or {},
        "note": str(note or "")[:500],
        "by": by,
    })


def _theme_id(card: dict) -> int:
    """主题序号：真实判断卡用 ``seq``（1..5）；旧调用方可能传数字 ``theme``。

    D15-24：此前直接 ``int(card.get("theme") or 0)`` —— 真卡的 ``theme`` 是
    中文标签（「大小盘风格」）或根本不存在 → 26 条结案里 25 条 ``theme=0``
    → ``review_weights`` 只能把「未知主题」平摊给 4 个因子 → 调权永远没信息。
    """
    raw = card.get("seq")
    if raw is None:
        raw = card.get("theme")
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def amend(card_id: str, *, cause: str = "", outcome: str = "",
          note: str = "", as_of: str = "", actual: dict | None = None) -> dict:
    """事后修正：**不改原记录**，追加一条 amend。

    原始结案记录保留，查询时以"最后一条有效记录"为准，
    但历史链完整可见——这正是复盘时最想看的（当时为什么这么判、后来怎么改的）。
    """
    return append({
        "kind": KIND_AMEND,
        "card_id": card_id,
        "as_of": str(as_of)[:10],
        "outcome": outcome,
        "cause": cause if cause in CAUSES else "",
        "note": str(note or "")[:500],
        "actual": actual or {},
        "by": "human",
    })


def note(card_id: str, text: str, *, as_of: str = "") -> dict:
    """纯备注（不改结案结果），例如"这次错在把缩量当成了惜售"。"""
    return append({
        "kind": KIND_NOTE,
        "card_id": card_id,
        "as_of": str(as_of)[:10],
        "note": str(text or "")[:500],
        "by": "human",
    })


# ---------------------------------------------------------------- 查询


def records(card_id: str = "", *, since: str = "", limit: int = 500) -> list[dict]:
    """按判断 id / 日期过滤（时间升序）。"""
    rows = _read_all()
    if card_id:
        rows = [r for r in rows if str(r.get("card_id")) == card_id]
    if since:
        rows = [r for r in rows if str(r.get("as_of") or "") >= since[:10]]
    return rows[-limit:]


def unique_seals(since: str = "") -> list[dict]:
    """有效且**唯一**的结案记录：同一 ``(as_of, card_id)`` 只保留首条。

    账本是 append-only 审计日志，重复 seal 不能删除；但统计必须用唯一实体，
    否则 4 张卡×3 会同时撑大 ``stats().hit_rate`` 和 review_weights 的样本闸门
    （审计实测 83.3% → 去重后 75%，samples 21 → 13 < 20）。

    同键后续若确有不同结论，应通过 ``amend()`` 表达；这里保留首条原始结案。
    旧记录缺 ``as_of`` 时退化为按 card_id 去重；缺 card_id 的行不参与去重。
    """
    inv = invalid_ids()
    seen: dict[tuple[str, str], dict] = {}
    for r in _read_all():
        if r.get("kind") != KIND_SEAL:
            continue
        cid = str(r.get("card_id") or "")
        if not cid or cid in inv:
            continue
        key = (str(r.get("as_of") or "")[:10], cid)
        seen.setdefault(key, r)
    rows = list(seen.values())
    if since:
        rows = [r for r in rows if str(r.get("as_of") or "") >= since[:10]]
    return rows


def effective(card_id: str, as_of: str = "") -> dict | None:
    """某条判断的**最终状态**：结案 + 其后的 amend/note 合并。

    :param as_of: 同一 card_id 在不同交易日可能重复出现（每天重新生成），
                  传日期可精确定位；不传则取最近一条。
    """
    rows = [r for r in _read_all() if str(r.get("card_id")) == card_id]
    if as_of:
        rows = [r for r in rows if str(r.get("as_of") or "") == as_of[:10]]
    if not rows:
        return None
    seals = [r for r in rows if r.get("kind") == KIND_SEAL]
    if not seals:
        return None
    out = dict(seals[-1])
    # 后续的 amend 覆盖 outcome/cause；note 追加到备注
    base_idx = rows.index(seals[-1])
    for r in rows[base_idx + 1:]:
        if r.get("kind") == KIND_AMEND:
            if r.get("outcome"):
                out["outcome"] = r["outcome"]
            if r.get("cause"):
                out["cause"] = r["cause"]
            if r.get("note"):
                out["note"] = (out.get("note") or "") + " ｜ 修正：" + r["note"]
            out["amended_at"] = r.get("at")
        elif r.get("kind") == KIND_NOTE:
            out["note"] = (out.get("note") or "") + " ｜ " + str(r.get("note") or "")
    return out


def stats(since: str = "") -> dict[str, Any]:
    """统计：命中率、按主题/归因的分布（第 6 步复盘加权的输入）。"""
    rows = unique_seals(since=since)
    by_outcome: dict[str, int] = {}
    by_theme: dict[str, dict[str, int]] = {}
    by_cause: dict[str, int] = {}
    for r in rows:
        oc = str(r.get("outcome") or "")
        by_outcome[oc] = by_outcome.get(oc, 0) + 1
        th = str(r.get("theme") or 0)
        slot = by_theme.setdefault(th, {})
        slot[oc] = slot.get(oc, 0) + 1
        cu = str(r.get("cause") or "")
        if cu:
            by_cause[cu] = by_cause.get(cu, 0) + 1
    settled = by_outcome.get(OUTCOME_CONFIRMED, 0) + by_outcome.get(OUTCOME_FALSIFIED, 0)
    hit = (by_outcome.get(OUTCOME_CONFIRMED, 0) / settled) if settled else None
    return {
        "total": len(rows),
        "by_outcome": by_outcome,
        "by_theme": by_theme,
        "by_cause": by_cause,
        "hit_rate": round(hit, 4) if hit is not None else None,
        "settled": settled,
    }


def pending_for(as_of: str, cards: list[dict]) -> list[dict]:
    """**待补录**清单：某日生成的判断里，还没有结案记录的那些。

    这是"证伪要及时补充新判断"的落点——每天自动算一遍，
    UI 上显示「已归档 N 条 / 待补 M 条」，点开逐条补。
    """
    sealed = {(str(r.get("card_id")), str(r.get("as_of") or "")[:10])
              for r in _read_all() if r.get("kind") == KIND_SEAL}
    out = []
    for c in cards:
        cid = str(c.get("id") or "")
        if (cid, as_of[:10]) in sealed:
            continue
        out.append({
            "card_id": cid,
            "as_of": as_of[:10],
            "theme": c.get("theme"),
            "title": c.get("title"),
            "claim": str(c.get("claim") or "")[:200],
            "falsify": list(c.get("falsify") or [])[:3],
            "status": c.get("status"),
            "confidence": c.get("confidence"),
            "due": due_date(as_of),
        })
    return out


def due_date(as_of: str) -> str:
    """这条判断**应该在哪天结案**：判断日期的下一交易日（简化：+1 天）。"""
    try:
        d = date.fromisoformat(str(as_of)[:10])
    except ValueError:
        return ""
    from datetime import timedelta

    return (d + timedelta(days=1)).isoformat()


def clear() -> None:
    """清空（测试/手工排障用）。"""
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = [
    "CAUSES",
    "CAUSE_DATA",
    "CAUSE_DECEPTION",
    "CAUSE_EXECUTION",
    "CAUSE_INSIDE",
    "CAUSE_JUDGEMENT",
    "CAUSE_OTHER",
    "OUTCOME_CONFIRMED",
    "OUTCOME_EXPIRED",
    "OUTCOME_FALSIFIED",
    "OUTCOME_PENDING",
    "amend",
    "append",
    "clear",
    "due_date",
    "effective",
    "invalid_ids",
    "mark_invalid",
    "note",
    "pending_for",
    "records",
    "seal",
    "stats",
]
