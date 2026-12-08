"""单票分析记忆（``data/memory/stock_analysis.jsonl``）。

沿用 ``live/decisions_store.py`` 的范式：**只追加、坏行跳过、写失败不抛**。
情景记忆只追加是 plan §0 硬边界 5——分析说过的话不能事后改写。

## 三个读口

| 函数 | 用途 |
|---|---|
| ``tail(n)`` | 全局最近 n 条（UI 列表 / 自选卡） |
| ``for_code(code, n)`` | 某只票最近 n 条（核验面板历史 tab） |
| ``latest(code)`` | 某只票最近一条（面板打开即显示） |
| ``history_lines(code)`` | 喂给下一次 prompt 的「近期结论」人话行 |

## 为什么 ``history_lines`` 要特别小心

它会被塞进事实表，而事实表整段会被 ``build_allowed_numbers`` 扫描进数字白名单。
于是**历史里出现过的数字也会变成"合法数字"**。这是刻意的取舍：

- 好处：模型能稳定引用「上次说跌破 22.31 则证伪」这类条件，前后判断可对照；
- 代价：编造一个"上次也出现过"的数字不会被白名单拦下——但它仍然要过
  「与本次事实是否一致」的人工/事后核对。

因此这里**只回灌结构化短行**（动作/置信度/时间/证伪条件），不回灌整段 reason，
把污染面压到最小。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "memory" / "stock_analysis.jsonl"

_LOCK = threading.RLock()
MAX_TAIL = 500
MAX_PER_CODE = 200


def _path() -> Path:
    return Path(os.environ.get("KAGENT_STOCK_ANALYSIS_PATH") or DEFAULT_PATH)


def append(rec: dict | Any) -> dict:
    """追加一条分析记录。**写失败不抛**（记忆失败不应阻断分析结果返回）。"""
    data = rec.to_dict() if hasattr(rec, "to_dict") else dict(rec)
    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(data, ensure_ascii=False, default=str)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.stock_memory.persist", exc, kind="persist_failed")
    return data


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
                    continue      # 半行/手工编辑 → 跳过，不影响其余
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return out
    return out


def all_records() -> list[dict]:
    return _read_all()


def tail(n: int = 50) -> list[dict]:
    n = max(0, min(int(n or 0), MAX_TAIL))
    rows = _read_all()
    return rows[-n:] if n else []


def for_code(code: str, n: int = 10) -> list[dict]:
    """某只票最近 n 条（旧→新）。"""
    code = str(code or "").strip()
    if not code:
        return []
    n = max(0, min(int(n or 0), MAX_PER_CODE))
    rows = [r for r in _read_all() if str(r.get("code") or "") == code]
    return rows[-n:] if n else []


def latest(code: str) -> dict | None:
    rows = for_code(code, 1)
    return rows[-1] if rows else None


def previous(code: str, before_id: str = "") -> dict | None:
    """上一条（排除指定 id），用于"与上次比变化了没有"。"""
    rows = for_code(code, 20)
    for r in reversed(rows):
        if str(r.get("id") or "") != before_id:
            return r
    return None


def history_lines(code: str, limit: int = 3) -> list[str]:
    """喂给下一次 prompt 的「近期结论」行（结构化、短、可对照）。

    只给：时间 / 动作 / 置信度 / 证伪条件 —— 不给整段 reason，
    避免把上一轮的措辞原样带进下一轮（也会放大白名单污染面）。
    """
    rows = for_code(code, limit)
    if not rows:
        return []
    lines: list[str] = []
    for r in rows:
        at = str(r.get("at") or "")[:16]
        action = str(r.get("action") or "?")
        conf = r.get("confidence")
        conf_txt = f"{float(conf):.2f}" if isinstance(conf, (int, float)) else "?"
        fals = "；".join(str(x) for x in (r.get("falsify") or [])[:2])
        src = "规则兜底" if r.get("source") == "rules" else "LLM"
        lines.append(f"{at} 动作={action} 置信={conf_txt}（{src}）证伪：{fals}")
    return lines


def count() -> int:
    return len(_read_all())


# ---------------------------------------------------------------- v3：存档与回顾
#
# 需求："历史分析要存档可回顾"。JSONL 已经是一份完整的 append-only 存档，
# 但直接给 UI 用有两个问题：
#   1. 一次分析记录很大（含 facts/facts_text，约 3~5KB），列表页全量返回会卡；
#   2. 需要按**日期**和**股票**两种维度检索。
# 所以这里提供「轻量摘要」视图，原始记录仍按 id 取完整版。


def _summary(rec: dict) -> dict:
    """列表用的轻量摘要（不含 facts 正文，体积约为原始的 1/5）。"""
    plan = rec.get("plan") or {}
    return {
        "id": rec.get("id"),
        "code": rec.get("code"),
        "name": rec.get("name"),
        "as_of": rec.get("as_of"),
        "at": rec.get("at"),
        "trigger": rec.get("trigger"),
        "action": rec.get("action"),
        "confidence": rec.get("confidence"),
        "p_bull": rec.get("p_bull"),
        "source": rec.get("source"),
        "model": rec.get("model"),
        "verdict": str(rec.get("verdict") or "")[:160],
        "pattern": str(rec.get("pattern") or "")[:160],
        "reason": str(rec.get("reason") or "")[:200],
        "falsify": list(rec.get("falsify") or [])[:3],
        "target_price": plan.get("target_price"),
        "stop_loss": plan.get("stop_loss"),
        "rrr": plan.get("rrr"),
        "kelly_pct": plan.get("kelly_pct"),
        "dont_do": list(rec.get("dont_do") or [])[:4],
        "history_used": list(rec.get("history_used") or [])[:4],
    }


def dates() -> list[str]:
    """有分析记录的交易日期（新→旧）。"""
    ds = {str(r.get("as_of") or "")[:10] for r in _read_all()}
    return sorted((d for d in ds if len(d) == 10), reverse=True)


def by_date(date: str, limit: int = 200) -> list[dict]:
    """某个交易日的全部分析摘要（按时间倒序）。"""
    date = str(date or "")[:10]
    rows = [r for r in _read_all() if str(r.get("as_of") or "")[:10] == date]
    rows.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    return [_summary(r) for r in rows[:limit]]


def codes_on_date(date: str) -> list[str]:
    return [r["code"] for r in by_date(date, 500)]


def get_by_id(rec_id: str) -> dict | None:
    """按 id 取完整记录（含 facts 正文），供 UI 展开看细节。"""
    rec_id = str(rec_id or "").strip()
    if not rec_id:
        return None
    for r in _read_all():
        if str(r.get("id")) == rec_id:
            return r
    return None


def summaries_for_code(code: str, n: int = 20) -> list[dict]:
    """某只票的历史分析摘要（新→旧），供核验面板「分析存档」用。"""
    rows = for_code(code, n)
    return [_summary(r) for r in reversed(rows)]


# ---------------------------------------------------------------- v4：全局搜索
#
# 需求：「分析过的标的，我无法再次找到查看」。
#
# 已有的读口全是**按代码查**（for_code / summaries_for_code），用户还记得代码
# 就还能找回来；但只要忘了代码就没入口——而分析过的票往往正是「上次觉得有意思、
# 后来想不起来是哪只」。所以这里提供跨维度搜索：代码 / 名称 / 结论措辞 /
# 动作 / 日期区间 / 来源，并按票据聚合成「最近一次」视图（找票而不是找记录）。


def _norm(s: Any) -> str:
    return str(s or "").strip().lower()


def search(
    q: str = "",
    *,
    code: str = "",
    action: str = "",
    source: str = "",
    date_from: str = "",
    date_to: str = "",
    only_with_action: bool = False,
    limit: int = 200,
) -> dict:
    """跨维度搜索分析存档，返回 ``{"items": [...], "codes": [...], "total": n}``。

    两个视图一起给，因为两种使用场景不同：

    - ``codes``：**按票聚合**，每只票只留最近一次（找「哪只票我看过」），
      附 ``n_analyses`` 与 ``last_action``，方便再分析；
    - ``items``：**按记录**匹配，保留每次分析的摘要（找「当时我怎么说的」）。

    :param q: 模糊关键字，匹配 **代码 / 名称 / 结论 / 形态 / 理由 / 证伪条件**
    :param code: 精确代码（与 q 二选一即可，同时给时取交集）
    :param action: 动作过滤 buy/watch/avoid/sell
    :param source: llm / rules
    :param date_from/date_to: 交易日区间（含端点，YYYY-MM-DD）
    :param only_with_action: 只要非 watch 的记录（想回看「真正动过手」的）
    """
    rows = _read_all()
    if not rows:
        return {"items": [], "codes": [], "total": 0}

    ql = _norm(q)
    code_l = _norm(code)
    act_l = _norm(action)
    src_l = _norm(source)
    df = str(date_from or "")[:10]
    dt = str(date_to or "")[:10]

    def _hit(r: dict) -> bool:
        if code_l and _norm(r.get("code")) != code_l:
            return False
        if act_l and _norm(r.get("action")) != act_l:
            return False
        if src_l and _norm(r.get("source")) != src_l:
            return False
        day = str(r.get("as_of") or "")[:10]
        if df and day < df:
            return False
        if dt and day > dt:
            return False
        if only_with_action and _norm(r.get("action")) in ("watch", ""):
            return False
        if not ql:
            return True
        # 关键字：把「用户可能记得的任何一丁点信息」都纳入匹配面。
        # 特别是 name —— 用户常常只记得名字，代码早就忘了。
        blob = " ".join([
            str(r.get("code") or ""),
            str(r.get("name") or ""),
            str(r.get("verdict") or ""),
            str(r.get("pattern") or ""),
            str(r.get("reason") or ""),
            str(r.get("judgement") or ""),
            " ".join(str(x) for x in (r.get("falsify") or [])),
            " ".join(str(x) for x in (r.get("bull_factors") or [])),
            " ".join(str(x) for x in (r.get("bear_factors") or [])),
        ]).lower()
        return ql in blob

    matched = [r for r in rows if _hit(r)]
    matched.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    items = [_summary(r) for r in matched[: max(1, min(limit, 500))]]

    # 按票聚合：保留最近一次
    by_code: dict[str, dict] = {}
    for r in matched:
        c = str(r.get("code") or "")
        if not c:
            continue
        cur = by_code.get(c)
        if cur is None:
            by_code[c] = {
                "code": c,
                "name": r.get("name"),
                "n_analyses": 1,
                "last_at": r.get("at"),
                "last_as_of": r.get("as_of"),
                "last_action": r.get("action"),
                "last_confidence": r.get("confidence"),
                "last_source": r.get("source"),
                "last_verdict": str(r.get("verdict") or "")[:120],
                "last_id": r.get("id"),
            }
        else:
            cur["n_analyses"] += 1
    codes = sorted(by_code.values(), key=lambda x: str(x.get("last_at") or ""), reverse=True)
    return {"items": items, "codes": codes, "total": len(matched)}


def clear() -> None:
    """清空（测试/手工排障用）。"""
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = [
    "all_records",
    "append",
    "by_date",
    "clear",
    "codes_on_date",
    "count",
    "dates",
    "for_code",
    "get_by_id",
    "history_lines",
    "latest",
    "previous",
    "search",
    "summaries_for_code",
    "tail",
]