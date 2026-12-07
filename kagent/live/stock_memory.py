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
    "clear",
    "count",
    "for_code",
    "history_lines",
    "latest",
    "previous",
    "tail",
]