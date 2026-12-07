"""分析轨迹存储（``data/memory/analysis_trace.jsonl``）。

与 ``stock_memory`` 同一套范式：**只追加、坏行跳过、写失败不抛**。

## 为什么单独一个文件

轨迹里有完整的提示词与模型原文，单条可达 20KB+；
和 ``stock_analysis.jsonl``（每次分析 3~5KB、需高频读取做列表）混在一起，
会让列表查询变慢。分开存，按 ``trace_id`` 精确定位。

## 保留策略

轨迹是排查用的明细，不需要永久保留。超过 ``MAX_RECORDS`` 时，
读的时候只取最近 N 条（文件本身不删，避免并发写冲突）；
需要彻底清理时调用 ``compact()``。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "memory" / "analysis_trace.jsonl"

_LOCK = threading.RLock()
MAX_READ = 500          # 最多回读多少条（更早的视为已归档）


def _path() -> Path:
    return Path(os.environ.get("KAGENT_ANALYSIS_TRACE_PATH") or DEFAULT_PATH)


def append(trace: Any) -> dict:
    """追加一条轨迹。写失败不抛（排查用数据，丢了不该阻断业务）。"""
    data = trace.to_dict() if hasattr(trace, "to_dict") else dict(trace)
    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(data, ensure_ascii=False, default=str)
        with _LOCK, p.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        from kagent.runtime import faults

        faults.record("live.trace_memory.persist", exc, kind="persist_failed")
    return data


def _tail(n: int = MAX_READ) -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    rows: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue        # 半行/损坏 → 跳过
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        return rows
    return rows[-n:]


def get(trace_id: str) -> dict | None:
    """按 id 取轨迹（从新往旧找，命中即返回）。"""
    trace_id = str(trace_id or "").strip()
    if not trace_id:
        return None
    for r in reversed(_tail()):
        if str(r.get("id")) == trace_id:
            return r
    return None


def latest_for(code: str) -> dict | None:
    code = str(code or "").strip()
    for r in reversed(_tail()):
        if str(r.get("code")) == code:
            return r
    return None


def count() -> int:
    return len(_tail(10_000))


def clear() -> None:
    p = _path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = ["append", "clear", "count", "get", "latest_for"]