"""阶段执行痕迹（P2-3）。

## 为什么需要它

``TradeScheduler`` 的 9 个 job 里，8 个曾长期是 ``_noop`` —— 到点什么都不发生，
而**没有任何地方能证明"这个阶段的 job 今天到底跑没跑"**。
``/pulse`` 的 ``triggers`` 只展示 ``OWNERS`` 的分类（谁负责），
不展示「实际执行过没有」。

这里记每个阶段**最后一次执行**的时间与结果，让「跑没跑」可查：

    /pulse → triggers.selfcheck            （有几处空转）
    /pulse → phase_marks.today(date)       （各阶段实际执行记录）

## 为什么单独一个文件而不是塞进 memory

它不属于决策记忆（不进 ``judgement_history``、不参与结案、不被 LLM 读到），
只是运行观测。混进记忆层会让「结案数」这类统计再次被污染——
复盘里正好踩过两次同类坑（trail 行被算成结案、测试夹具写进生产记忆）。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

_LOCK = threading.RLock()


def _path() -> Path:
    """痕迹文件路径（``KAGENT_PHASE_MARKS`` 可覆盖，测试用）。"""
    env = os.environ.get("KAGENT_PHASE_MARKS")
    if env:
        return Path(env)
    from kagent.paths import data_root

    return data_root() / "memory" / "phase_marks.json"


def mark(date: str, phase: str, payload: dict | None = None) -> None:
    """记录某个阶段跑过。**失败不抛**（观测不该影响主流程）。"""
    try:
        p = _path()
        with _LOCK:
            doc: dict = {}
            if p.exists():
                try:
                    doc = json.loads(p.read_text(encoding="utf-8")) or {}
                except (OSError, json.JSONDecodeError):
                    doc = {}
            day = doc.setdefault(str(date), {})
            prev = day.get(phase) or {}
            day[phase] = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "runs": int(prev.get("runs") or 0) + 1,
                "payload": payload or {},
            }
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(p)
    except Exception:  # noqa: BLE001 - 观测失败绝不影响调度
        from kagent.runtime import faults

        faults.record("jobs.phase_marks", Exception("mark failed"), kind="degraded")


def today(date: str) -> dict:
    """取某天各阶段的执行痕迹（读失败返回空 dict）。"""
    try:
        p = _path()
        if not p.exists():
            return {}
        doc = json.loads(p.read_text(encoding="utf-8")) or {}
        return doc.get(str(date)) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def all_days() -> dict:
    try:
        p = _path()
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def clear() -> None:
    try:
        p = _path()
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = ["mark", "today", "all_days", "clear"]
