"""云网关管理台的运行指标（纯进程内，不落盘）。

对标 CLIProxyAPI 管理 API 的 ``in-flight`` / ``usage`` 视角，但只做 Kagent
需要的轻量版：

- HTTP：在途请求、分类请求数、状态分布、最近请求、10 秒桶时间序列
- 连接：近 60 秒在线机器、当前 SSE 长连接（按机器）
- LLM：在途上游调用、总调用/成功/失败、prompt/completion token、
  平均/P95 延迟、按 (provider, model) 分组的负载

所有写操作都在 ``CloudMetrics`` 的 RLock 里，读 ``snapshot()`` 拿一致的
纯 dict（不把内部 deque 暴露给 JSON 序列化）。进程重启指标归零，持久化的
总账仍在 :class:`kagent.cloud.store.CloudStore`。
"""

from __future__ import annotations

import os
import platform
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

try:  # psutil 只是把负载展示得细一点；缺了也不影响进程内指标
    import psutil
except Exception:  # noqa: BLE001
    psutil = None  # type: ignore[assignment]

_PROCESS = psutil.Process(os.getpid()) if psutil is not None else None

_STATUS_CLASSES = ("1xx", "2xx", "3xx", "4xx", "5xx")
_CATEGORIES = (
    "page",
    "static",
    "api",
    "stream",
    "cloud",
    "admin",
    "admin_page",
    "health",
    "other",
)


def _iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _pct(sorted_values: list[float], p: float) -> float:
    if not sorted_values:
        return 0.0
    k = max(0, min(len(sorted_values) - 1, int(round((len(sorted_values) - 1) * p))))
    return float(sorted_values[k])


def _status_class(status: int) -> str:
    if 100 <= status < 200:
        return "1xx"
    if 200 <= status < 300:
        return "2xx"
    if 300 <= status < 400:
        return "3xx"
    if 400 <= status < 500:
        return "4xx"
    return "5xx"


def classify_path(path: str) -> str:
    """把 URL 路径归到一组稳定的仪表盘分类。"""
    path = path or "/"
    if path.startswith("/admin/assets/"):
        return "static"
    if path == "/admin" or path.startswith("/admin/"):
        return "admin_page"
    if path == "/api/v2/stream" or path == "/sse" or path.endswith("/stream"):
        return "stream"
    if path.startswith("/api/"):
        return "api"
    if path.startswith("/cloud/v1/admin/"):
        return "admin"
    if path.startswith("/cloud/v1/"):
        return "cloud"
    if path.startswith("/assets/") or path == "/favicon.ico":
        return "static"
    if path == "/" or path == "/index.html":
        return "page"
    if path == "/health":
        return "health"
    return "other"


def _empty_bucket(t: float) -> dict[str, Any]:
    return {"t": int(t), "requests": 0, "errors": 0, "llm_calls": 0, "llm_errors": 0, "tokens": 0}


class CloudMetrics:
    """线程安全的进程内指标聚合器（只保留最近 5 分钟的桶 + 固定长度明细）。"""

    def __init__(self, *, bucket_s: float = 10.0, bucket_count: int = 30) -> None:
        self.started_at = time.time()
        self.bucket_s = float(bucket_s)
        self.bucket_count = int(bucket_count)
        self._lock = threading.RLock()
        self._active = 0
        self._total_requests = 0
        self._status = {k: 0 for k in _STATUS_CLASSES}
        self._category_total = {k: 0 for k in _CATEGORIES}
        self._category_active = {k: 0 for k in _CATEGORIES}
        self._recent: deque[dict[str, Any]] = deque(maxlen=80)
        self._buckets: dict[int, dict[str, Any]] = {}
        self._last_machine_seen: dict[str, float] = {}
        self._sse_active: dict[str, int] = {}
        self._llm_active = 0
        self._llm_calls = 0
        self._llm_success = 0
        self._llm_errors = 0
        self._llm_prompt = 0
        self._llm_completion = 0
        self._llm_latency_sum = 0.0
        self._llm_latencies: deque[float] = deque(maxlen=200)
        self._llm_last_error: dict[str, Any] | None = None
        self._llm_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    # ------------------------------------------------------------------ HTTP

    def http_start(self, path: str) -> dict[str, Any]:
        cat = classify_path(path)
        with self._lock:
            self._active += 1
            self._category_active[cat] = self._category_active.get(cat, 0) + 1
        return {"t0": time.perf_counter(), "category": cat}

    def http_end(
        self,
        lease: dict[str, Any],
        *,
        method: str,
        path: str,
        status: int,
        machine_code: str | None = None,
    ) -> None:
        now = time.time()
        duration_ms = (time.perf_counter() - float(lease.get("t0", time.perf_counter()))) * 1000.0
        cat = str(lease.get("category") or classify_path(path))
        status = int(status or 0)
        with self._lock:
            self._active = max(0, self._active - 1)
            self._category_active[cat] = max(0, self._category_active.get(cat, 0) - 1)
            self._total_requests += 1
            self._status[_status_class(status)] += 1
            self._category_total[cat] = self._category_total.get(cat, 0) + 1
            self._recent.appendleft({
                "ts": _iso(now),
                "method": method,
                "path": path,
                "status": status,
                "duration_ms": round(duration_ms, 1),
                "machine_code": machine_code or "",
                "category": cat,
            })
            bucket = self._bucket(now)
            bucket["requests"] += 1
            if status >= 400:
                bucket["errors"] += 1
            if machine_code:
                self._last_machine_seen[machine_code] = now

    def note_machine(self, machine_code: str) -> bool:
        """记录机器最近活动时间；返回是否应顺手把 DB 的 last_seen_at 也刷新。"""
        now = time.time()
        with self._lock:
            prev = self._last_machine_seen.get(machine_code)
            self._last_machine_seen[machine_code] = now
            # 内存字典别无限长（正常不会有几万个机器码，仍留个保险）
            if len(self._last_machine_seen) > 20000:
                cutoff = now - 7 * 24 * 3600
                self._last_machine_seen = {
                    k: v for k, v in self._last_machine_seen.items() if v >= cutoff
                }
        return prev is None or now - prev > 30.0

    def sse_open(self, machine_code: str) -> None:
        with self._lock:
            self._sse_active[machine_code] = self._sse_active.get(machine_code, 0) + 1

    def sse_close(self, machine_code: str) -> None:
        with self._lock:
            n = self._sse_active.get(machine_code, 0) - 1
            if n > 0:
                self._sse_active[machine_code] = n
            else:
                self._sse_active.pop(machine_code, None)

    # ------------------------------------------------------------------- LLM

    def llm_begin(
        self, provider: str, model: str, *, limit: int = 0, source: str = ""
    ) -> dict[str, Any] | None:
        """占用一个 LLM 并发槽。``limit > 0`` 且已满时返回 ``None``（不计数）。"""
        key = (provider or "unknown", model or "unknown", str(source or ""))
        now = time.time()
        with self._lock:
            if limit > 0 and self._llm_active >= limit:
                return None
            self._llm_active += 1
            self._llm_calls += 1
            st = self._llm_by_key.get(key)
            if st is None:
                st = {
                    "provider": key[0],
                    "model": key[1],
                    "source": key[2],
                    "active": 0,
                    "calls": 0,
                    "success": 0,
                    "errors": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "latency_sum": 0.0,
                    "latency_max": 0.0,
                    "latencies": deque(maxlen=120),
                    "last_called_at": None,
                    "last_error": "",
                    "last_error_at": None,
                }
                self._llm_by_key[key] = st
            st["active"] += 1
            st["calls"] += 1
            self._bucket(now)["llm_calls"] += 1
        return {"key": key, "t0": time.perf_counter()}

    def llm_end(
        self,
        lease: dict[str, Any],
        *,
        ok: bool,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        error: str = "",
    ) -> None:
        now = time.time()
        duration_ms = (time.perf_counter() - float(lease.get("t0", time.perf_counter()))) * 1000.0
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        total = pt + ct
        key = lease.get("key") or ("unknown", "unknown")
        with self._lock:
            self._llm_active = max(0, self._llm_active - 1)
            self._llm_latency_sum += duration_ms
            self._llm_latencies.append(round(duration_ms, 1))
            self._llm_prompt += pt
            self._llm_completion += ct
            st = self._llm_by_key.get(key)
            if st is not None:
                st["active"] = max(0, int(st.get("active", 0)) - 1)
                st["latency_sum"] += duration_ms
                st["latency_max"] = max(float(st.get("latency_max", 0.0)), duration_ms)
                st["latencies"].append(round(duration_ms, 1))
                st["last_called_at"] = _iso(now)
                if ok:
                    st["success"] += 1
                    st["prompt_tokens"] += pt
                    st["completion_tokens"] += ct
                    st["total_tokens"] += total
                else:
                    st["errors"] += 1
                    st["last_error"] = (error or "未知错误")[:240]
                    st["last_error_at"] = _iso(now)
            if ok:
                self._llm_success += 1
            else:
                self._llm_errors += 1
                self._llm_last_error = {
                    "ts": _iso(now),
                    "provider": key[0],
                    "model": key[1],
                    "source": key[2] if len(key) > 2 else "",
                    "message": (error or "未知错误")[:240],
                }
            bucket = self._bucket(now)
            bucket["tokens"] += total
            if not ok:
                bucket["llm_errors"] += 1

    # -------------------------------------------------------------- snapshot

    def _bucket(self, now: float) -> dict[str, Any]:
        t = int(now // self.bucket_s) * int(self.bucket_s)
        b = self._buckets.get(t)
        if b is None:
            b = _empty_bucket(t)
            self._buckets[t] = b
            cutoff = t - int(self.bucket_s) * self.bucket_count
            for old in [k for k in self._buckets if k < cutoff]:
                self._buckets.pop(old, None)
        return b

    def snapshot(self) -> dict[str, Any]:
        """一致的只读快照：连接 / 请求 / LLM / 时间序列 / 系统资源。"""
        now = time.time()
        with self._lock:
            online: list[dict[str, Any]] = []
            seen = set(self._last_machine_seen) | set(self._sse_active)
            for mc in seen:
                last = self._last_machine_seen.get(mc, 0.0)
                sse = int(self._sse_active.get(mc, 0))
                if sse <= 0 and now - last > 60.0:
                    continue
                age = max(0.0, now - last) if last else None
                online.append({
                    "machine_code": mc,
                    "last_seen": _iso(last) if last else None,
                    "age_s": round(age, 1) if age is not None else None,
                    "sse_connections": sse,
                })
            online.sort(key=lambda x: (x["age_s"] is None, x["age_s"] if x["age_s"] is not None else 1e12))

            sorted_lat = sorted(self._llm_latencies)
            completed = self._llm_success + self._llm_errors
            by_key = []
            for st in self._llm_by_key.values():
                vals = list(st["latencies"])
                vals_sorted = sorted(vals)
                completed_key = int(st["success"]) + int(st["errors"])
                by_key.append({
                    "provider": st["provider"],
                    "model": st["model"],
                    "source": st.get("source", ""),
                    "active": int(st["active"]),
                    "calls": int(st["calls"]),
                    "success": int(st["success"]),
                    "errors": int(st["errors"]),
                    "prompt_tokens": int(st["prompt_tokens"]),
                    "completion_tokens": int(st["completion_tokens"]),
                    "total_tokens": int(st["total_tokens"]),
                    "avg_latency_ms": round(float(st["latency_sum"]) / max(1, completed_key), 1),
                    "p95_latency_ms": round(_pct(vals_sorted, 0.95), 1),
                    "max_latency_ms": round(float(st["latency_max"]), 1),
                    "last_called_at": st["last_called_at"],
                    "last_error": st["last_error"],
                    "last_error_at": st["last_error_at"],
                })
            by_key.sort(key=lambda x: (-x["active"], -x["calls"], x["provider"], x["model"], x.get("source", "")))

            now_bucket = int(now // self.bucket_s) * int(self.bucket_s)
            series = []
            for i in range(self.bucket_count - 1, -1, -1):
                t = now_bucket - i * int(self.bucket_s)
                b = self._buckets.get(t) or _empty_bucket(t)
                series.append({
                    "t": t,
                    "requests": int(b.get("requests", 0)),
                    "errors": int(b.get("errors", 0)),
                    "llm_calls": int(b.get("llm_calls", 0)),
                    "llm_errors": int(b.get("llm_errors", 0)),
                    "tokens": int(b.get("tokens", 0)),
                })
            last_min = [b for t, b in self._buckets.items() if t >= now - 60]

            return {
                "connections": {
                    "online_machines": len(online),
                    "active_sse": sum(int(v) for v in self._sse_active.values()),
                    "active_requests": int(self._active),
                    "total_requests": int(self._total_requests),
                    "requests_per_minute": round(sum(b["requests"] for b in last_min), 1),
                    "online": online[:60],
                },
                "requests": {
                    "total": int(self._total_requests),
                    "active": int(self._active),
                    "by_status": dict(self._status),
                    "by_category": {
                        k: {"total": int(self._category_total.get(k, 0)),
                            "active": int(self._category_active.get(k, 0))}
                        for k in _CATEGORIES
                    },
                },
                "llm": {
                    "active": int(self._llm_active),
                    "calls": int(self._llm_calls),
                    "success": int(self._llm_success),
                    "errors": int(self._llm_errors),
                    "completed": int(completed),
                    "prompt_tokens": int(self._llm_prompt),
                    "completion_tokens": int(self._llm_completion),
                    "total_tokens": int(self._llm_prompt + self._llm_completion),
                    "avg_latency_ms": round(self._llm_latency_sum / max(1, completed), 1) if completed else 0.0,
                    "p95_latency_ms": round(_pct(sorted_lat, 0.95), 1) if sorted_lat else 0.0,
                    "last_error": self._llm_last_error,
                    "by_key": by_key,
                },
                "series": series,
                "recent_requests": list(self._recent)[:30],
                "system": system_snapshot(self.started_at),
            }

    # convenience accessors for lightweight use/tests

    def llm_active(self) -> int:
        with self._lock:
            return self._llm_active


def system_snapshot(started_at: float | None = None) -> dict[str, Any]:
    """主机 / 进程负载（psutil 缺省时退回基本 Python 信息）。"""
    now = time.time()
    out: dict[str, Any] = {
        "available": psutil is not None,
        "cpu_percent": None,
        "cpu_count": os.cpu_count() or 0,
        "memory_percent": None,
        "memory_used_mb": None,
        "memory_total_mb": None,
        "process_rss_mb": None,
        "process_cpu_percent": None,
        "process_memory_percent": None,
        "load_avg": None,
        "threads": threading.active_count(),
        "uptime_s": round(now - (started_at or now), 1),
    }
    if psutil is None or _PROCESS is None:
        return out
    try:
        vm = psutil.virtual_memory()
        out.update({
            "cpu_percent": round(float(psutil.cpu_percent(interval=None)), 1),
            "memory_percent": round(float(vm.percent), 1),
            "memory_used_mb": round(float(vm.used) / 1024 / 1024, 1),
            "memory_total_mb": round(float(vm.total) / 1024 / 1024, 1),
        })
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.cloud.metrics.cpu_mem", exc, kind="degraded")
    try:
        out["process_rss_mb"] = round(float(_PROCESS.memory_info().rss) / 1024 / 1024, 1)
        out["process_cpu_percent"] = round(float(_PROCESS.cpu_percent(interval=None)), 1)
        out["process_memory_percent"] = round(float(_PROCESS.memory_percent()), 2)
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.cloud.metrics.process_mem", exc, kind="degraded")
    try:
        if hasattr(os, "getloadavg"):
            out["load_avg"] = [round(float(x), 2) for x in os.getloadavg()]
        elif hasattr(psutil, "getloadavg"):
            out["load_avg"] = [round(float(x), 2) for x in psutil.getloadavg()]
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.cloud.metrics.load_avg", exc, kind="degraded")
    return out


def runtime_info(started_at: float) -> dict[str, Any]:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "pid": os.getpid(),
        "started_at": _iso(started_at),
        "uptime_s": round(max(0.0, time.time() - started_at), 1),
    }


_METRICS = CloudMetrics()


def get_metrics() -> CloudMetrics:
    return _METRICS


def reset_metrics() -> CloudMetrics:
    """测试 / 嵌入场景重置进程内指标（不碰持久化账本）。"""
    global _METRICS
    _METRICS = CloudMetrics()
    return _METRICS


__all__ = [
    "CloudMetrics",
    "classify_path",
    "get_metrics",
    "reset_metrics",
    "runtime_info",
    "system_snapshot",
]
