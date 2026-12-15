"""最近一次数据源健康（P2-4 / D15-14）。

## 为什么需要它

``/health`` 的 ``data_source`` 一度恒为 ``{"source": "unknown", "quality": "ok"}`` ——
它读的是 ``store.work_get("data_source_health")``，而全仓**没有任何人写这个键**。
一个健康探针永远报 ok，是最典型的那种「假健康」。

现在由 ``_run_monitor`` 每轮把快照的 ``source / quality / collected_at``
写进这里，``/health`` 优先读它；``store.work_get`` 作为旧路径兼容保留。

边界：只记录「最近一次看到的快照」，不做探活、不触发网络。
"""

from __future__ import annotations

import threading
from datetime import datetime

_LOCK = threading.RLock()
_STATE: dict = {}


def set_data_source(info: dict | None) -> dict:
    """记录最近一次快照的数据源健康（只保留白名单字段）。"""
    info = info or {}
    with _LOCK:
        _STATE.clear()
        _STATE.update({
            "source": info.get("source") or "unknown",
            "quality": info.get("quality") or "unknown",
            "collected_at": info.get("collected_at") or "",
            "as_of": info.get("as_of") or "",
            "degraded_reason": info.get("degraded_reason") or info.get("quality_reason") or "",
            "at": datetime.now().isoformat(timespec="seconds"),
        })
        return dict(_STATE)


def get_data_source() -> dict | None:
    """最近一次快照的数据源健康；从未记录过时返回 ``None``。"""
    with _LOCK:
        return dict(_STATE) if _STATE else None


def reset() -> None:
    with _LOCK:
        _STATE.clear()


__all__ = ["set_data_source", "get_data_source", "reset"]
