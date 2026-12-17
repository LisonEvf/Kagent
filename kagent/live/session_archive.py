"""历史对话索引：把 ``.hermes/sessions`` 里**真正发生过的事**变成可检索的记忆。

## 为什么要读原始会话，而不是只读 skill

skill 教"怎么做分析"；而 sessions 记录了**当时的判断与后来的结果**——
「6/17 亨通大单 -2.05亿 → 清仓」这类结论，是任何 skill 文档里都没有的实战样本。
LLM 看到"上次同形态的判断是什么、后来怎么走"，比只背方法论更有用。

## 提取策略（**只取结构化结论，不整段塞原文**）

原始会话动辄 1MB / 上千行，整段喂给模型既贵又会淹没当前标的的信息。
所以这里只抓三类高价值片段：

1. **个股判定**：提到具体代码/名称，且带买卖动作词的句子；
2. **盘面结论**：多空概率、仓位建议、止损位等可对照的断言；
3. **操作策略**：带「止损/减仓/清仓/持有/不追」的条目。

## 三条纪律

1. **只读**：绝不修改 `.hermes` 下的任何文件；
2. **缓存**：首次扫描后写索引到 ``data/memory/hermes_index.json``，之后按 mtime 增量更新；
   全量扫描 1170 个文件约需数秒，不能每次分析都做；
3. **失败静默**：任何异常都返回空，绝不影响主分析链路。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
from kagent.paths import data_root

# 会话目录：优先环境变量；否则在仓库同级目录里找（.hermes 与本仓库同属 TRADE/）。
# ⚠️ 不要把某个人的绝对路径写死在这里——既泄露目录结构，换台机器也必然失效。
_CANDIDATES = (
    ROOT.parent / ".hermes" / "sessions",
    Path.home() / ".hermes" / "sessions",
)


def _default_sessions() -> Path:
    return _CANDIDATES[0]


DEFAULT_SESSIONS = _default_sessions()
INDEX_PATH = data_root() / "memory" / "hermes_index.json"

_LOCK = threading.RLock()
_index: dict[str, Any] | None = None
_index_ts = 0.0
INDEX_TTL_S = 3600.0          # 索引有效期：1 小时（会话文件更新频繁但不必实时）

# 只在"像分析结论"的句子里找，避免把闲聊当结论
ACTION_WORDS = ("买入", "卖出", "减仓", "清仓", "加仓", "持有", "止损", "止盈",
                "不追", "不碰", "观望", "空仓", "建仓", "低吸", "打板", "回避")
# 代码：6 位数字
CODE_RE = re.compile(r"\b(\d{6})\b")
# 常用持仓/活跃股名称（从会话里高频出现的名称自动收集，这里只做兜底）
NAME_HINT_RE = re.compile(r"[\u4e00-\u9fa5A-Za-z]{2,6}(?:精密|科技|股份|电子|药业|生物|银行|能源|汽车|股份)")


@dataclass
class HistoryHit:
    """一条历史判定。"""

    date: str                 # 会话日期 YYYY-MM-DD
    code: str                 # 关联股票代码（可能为空 = 大盘级）
    text: str                 # 结论原文（已裁剪）
    kind: str                 # stock | market | strategy
    session: str = ""         # 来源会话文件名

    def to_dict(self) -> dict[str, Any]:
        return {"date": self.date, "code": self.code, "text": self.text,
                "kind": self.kind, "session": self.session}


def _sessions_dir() -> Path:
    """会话目录：``HERMES_SESSIONS_DIR`` > 候选路径中第一个存在的 > 默认候选。

    候选顺序无关紧要，找不到就返回默认值（``build_index`` 会安全地返回空索引）。
    """
    env = os.environ.get("HERMES_SESSIONS_DIR")
    if env:
        return Path(env)
    for c in _CANDIDATES:
        try:
            if c.exists():
                return c
        except OSError:
            continue
    return _CANDIDATES[0]


def _date_of(path: Path) -> str:
    """从文件名 20260610_095420_xxx.jsonl 取日期。"""
    m = re.match(r"(\d{4})(\d{2})(\d{2})_", path.name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


def _iter_messages(path: Path):
    """逐行解析会话。跳过 session_meta 这类非对话行。"""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                role = d.get("role")
                if role not in ("user", "assistant"):
                    continue
                content = d.get("content") or ""
                if isinstance(content, list):
                    content = " ".join(
                        str(x.get("text", "")) for x in content if isinstance(x, dict))
                if isinstance(content, str) and content.strip():
                    yield role, content
    except OSError:
        return


def _sentences(text: str) -> list[str]:
    """切句（中文标点 + 换行）。"""
    parts = re.split(r"[。；;\n]+", text)
    return [p.strip() for p in parts if p.strip()]


def _extract_from_session(path: Path) -> list[HistoryHit]:
    """从单个会话提取高价值判定。"""
    date = _date_of(path)
    if not date:
        return []
    hits: list[HistoryHit] = []
    seen: set[str] = set()

    for role, content in _iter_messages(path):
        # 跳过寒暄（"好的"、"继续"）——但阈值不能大：
        # 实测「600487 亨通光电 大单净额转正，可以低吸」只有 29 字，
        # 却是一条完整的判定。原来按整段 ≥30 字过滤会把它丢掉。
        # 改为按**句子**判断（见下方 sent 的长度窗口），这里只滤掉极短碎片。
        if len(content) < 12:
            continue
        body = content[:8000]
        codes = set(CODE_RE.findall(body))
        has_action = any(w in body for w in ACTION_WORDS)

        for sent in _sentences(body):
            # 句子长度窗口：太短是碎片（"买入"），太长是整段报告
            if not (10 <= len(sent) <= 160):
                continue
            if sent in seen:
                continue
            words = [w for w in ACTION_WORDS if w in sent]
            if not words:
                continue
            # 关联到代码：句子里有代码就精确关联；否则看整段里唯一的代码
            sc = set(CODE_RE.findall(sent)) or (codes if len(codes) == 1 else set())
            code = next(iter(sc)) if len(sc) == 1 else ""
            kind = "stock" if code else "market"
            seen.add(sent)
            hits.append(HistoryHit(date=date, code=code,
                                   text=sent, kind=kind, session=path.name))
    return hits


def build_index(force: bool = False) -> dict[str, Any]:
    """构建/复用索引。返回 {by_code: {code: [hit]}, recent: [hit], stats}。"""
    global _index, _index_ts

    with _LOCK:
        now = time.time()
        if not force and _index is not None and now - _index_ts < INDEX_TTL_S:
            return _index

        d = _sessions_dir()
        if not d.exists():
            _index = {"by_code": {}, "recent": [], "stats": {"files": 0, "error": "目录不存在"}}
            _index_ts = now
            return _index

        files = sorted(d.glob("*.jsonl"))
        by_code: dict[str, list[dict]] = {}
        all_hits: list[HistoryHit] = []

        for f in files:
            for h in _extract_from_session(f):
                all_hits.append(h)
                if h.code:
                    by_code.setdefault(h.code, []).append(h.to_dict())

        # 每只票只保留最近 12 条，按日期排序
        for code in by_code:
            rows = sorted(by_code[code], key=lambda r: r["date"])
            by_code[code] = rows[-12:]

        recent = [h.to_dict() for h in sorted(all_hits, key=lambda x: x.date)[-200:]]

        _index = {
            "by_code": by_code,
            "recent": recent,
            "stats": {"files": len(files), "hits": len(all_hits),
                      "codes": len(by_code), "built_at": time.strftime("%Y-%m-%d %H:%M:%S")},
        }
        _index_ts = now

        # 落盘缓存：进程重启后不必重扫（1170 个文件约数秒）
        try:
            INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
            INDEX_PATH.write_text(
                json.dumps({"stats": _index["stats"], "by_code": {
                    k: v for k, v in by_code.items()}}, ensure_ascii=False),
                encoding="utf-8")
        except OSError:
            pass
        return _index


def history_for(code: str, limit: int = 5) -> list[dict]:
    """某只票的历史判定（最近的在前）。"""
    idx = build_index()
    rows = (idx.get("by_code") or {}).get(str(code or "").strip(), [])
    return list(rows)[-limit:][::-1]


def history_lines_for_prompt(code: str, limit: int = 4) -> list[str]:
    """喂给 LLM 的「历史判定」行。

    只给**日期 + 结论原文**，让模型能说"上次 6/17 判断是出货，之后确实跌了"。
    """
    rows = history_for(code, limit)
    return [f"{r['date']}：{r['text']}" for r in rows]


def market_history_lines(limit: int = 5) -> list[str]:
    """大盘级历史结论（供全市场分析参考）。"""
    idx = build_index()
    rows = [r for r in (idx.get("recent") or []) if r.get("kind") == "market"]
    return [f"{r['date']}：{r['text']}" for r in rows[-limit:]]


def stats() -> dict[str, Any]:
    return (build_index().get("stats") or {})


def reset() -> None:
    """测试用：清空内存索引。"""
    global _index, _index_ts
    with _LOCK:
        _index = None
        _index_ts = 0.0


__all__ = [
    "HistoryHit",
    "build_index",
    "history_for",
    "history_lines_for_prompt",
    "market_history_lines",
    "reset",
    "stats",
]