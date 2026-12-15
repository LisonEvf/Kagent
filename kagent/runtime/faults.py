"""降级与异常计数器（D11-01）：让"被吞掉的异常"变成可观测的事实。

## 为什么需要它

全仓有近百处 ``except Exception`` —— 这是为了「监控不被拖垮」的正确选择，
但代价是**静默失败**：纸面账户崩了、快照降级了、LLM 挂了，用户看到的只是
「今天没交易」「数据待采集」，分不清是**规则说不做**还是**代码坏了**。

本模块把这类"软失败"统一记账：

- :func:`record` —— 在某处 except 里记一笔（带 scope/kind/消息）；
- :func:`snapshot` —— 给状态条/健康检查读**汇总**：各类失败次数、最近一条；
- :func:`health` —— 给 UI 一个**黄灯**判断：有反复出现的失败就亮灯。

设计约束（与 plan §0 一致）：

1. **绝不因为记账本身报错**：所有路径 try/except 包裹，记不上就算了；
2. **不持有业务状态**：只记计数与最近错误，线程安全用一把锁；
3. **可重置**：测试与手工排障可 ``reset()``。
"""

from __future__ import annotations

import threading
import time
import traceback as _tb
from collections import deque
from dataclasses import dataclass, field

# 进程内最近错误环形缓冲长度（够排障，不至于吃内存）
MAX_RECENT = 50


@dataclass
class FaultRecord:
    """一笔失败记账。"""

    scope: str            # 发生位置，如 "api.paper_run" / "live.snapshot"
    kind: str             # 异常类名，或语义类别（"degraded" / "timeout"）
    message: str
    at: str               # ISO 时间戳
    ts: float             # epoch 秒（排序/老化用）
    trace: str = ""       # 精简堆栈（仅最近几帧）

    def to_dict(self) -> dict:
        return {
            "scope": self.scope, "kind": self.kind, "message": self.message,
            "at": self.at, "trace": self.trace,
        }


@dataclass
class _State:
    counts: dict[tuple[str, str], int] = field(default_factory=dict)
    recent: deque = field(default_factory=lambda: deque(maxlen=MAX_RECENT))
    total: int = 0
    last_ts: float = 0.0


_LOCK = threading.RLock()
_STATE = _State()


def _now() -> tuple[float, str]:
    ts = time.time()
    return ts, time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


def _short_trace(limit: int = 4) -> str:
    """只留最后几帧，避免把整条堆栈塞进响应体。"""
    try:
        frames = _tb.extract_stack(limit=limit + 1)[:-1]
        return " <- ".join(f"{f.filename.rsplit(chr(92), 1)[-1]}:{f.lineno}:{f.name}"
                           for f in reversed(frames))
    except Exception:  # noqa: BLE001 - 记账骨架绝不外抛
        return ""


def record(scope: str, exc: BaseException | str | None = None, *, kind: str | None = None) -> None:
    """记一笔失败。**永不抛异常**（排障脚手架不应成为新的故障源）。

    :param scope: 位置标识，建议用 ``模块.函数`` 的点分形式。
    :param exc: 异常对象或消息字符串；``None`` 表示只计数（语义性降级）。
    :param kind: 覆盖默认类别（默认取异常类名 / "signal"）。
    """
    try:
        if isinstance(exc, BaseException):
            message = f"{type(exc).__name__}: {exc}"
            kind = kind or type(exc).__name__
        else:
            message = str(exc or "")
            kind = kind or "signal"
        ts, at = _now()
        rec = FaultRecord(scope=scope, kind=kind, message=message[:500], at=at, ts=ts,
                          trace=_short_trace())
        with _LOCK:
            key = (scope, kind)
            _STATE.counts[key] = _STATE.counts.get(key, 0) + 1
            _STATE.recent.append(rec)
            _STATE.total += 1
            _STATE.last_ts = ts
    except Exception:  # noqa: BLE001,S110 - 记账骨架绝不外抛
        # D15-14：这里以前**又调了一次** ``_faults.record(...)`` —— 记录失败时
        # 自递归（参数非法等情况下会一路 RecursionError）。记账是排障脚手架，
        # 记不上就算了，不能再成为故障源。
        return


def snapshot(since: float | None = None, *, repeat_threshold: int = 3) -> dict:
    """汇总当前失败情况（给 ``/pulse`` / 健康检查 / 状态条用）。

    :param since: epoch 秒；只看这之后发生的（默认全部）。
    :param repeat_threshold: 判定「亮黄灯」的单 scope 阈值：同类失败 ≥ 该次数即反复失败。
    """
    try:
        with _LOCK:
            counts = {f"{s}::{k}": n for (s, k), n in _STATE.counts.items()}
            recent = [r.to_dict() for r in _STATE.recent
                      if since is None or r.ts >= since]
            total = _STATE.total
            last_ts = _STATE.last_ts
    except Exception:  # noqa: BLE001
        return {"total": 0, "counts": {}, "recent": [], "status": "unknown"}

    by_scope: dict[str, int] = {}
    for key, n in counts.items():
        scope = key.split("::", 1)[0]
        by_scope[scope] = by_scope.get(scope, 0) + n
    loud = sorted(((s, n) for s, n in by_scope.items() if n >= repeat_threshold),
                  key=lambda x: -x[1])
    return {
        "total": total,
        "by_scope": by_scope,
        "counts": counts,
        "recent": recent[-10:],
        "last_at": (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(last_ts))
                    if last_ts else ""),
        # 反复失败 → amber；偶发或没有失败 → ok。状态条据此亮黄灯。
        "status": "amber" if loud else "ok",
        "loud": [{"scope": s, "count": n} for s, n in loud],
    }


def reset() -> None:
    """清空计数（测试隔离 / 人工排障后归零）。"""
    global _STATE
    with _LOCK:
        _STATE = _State()
