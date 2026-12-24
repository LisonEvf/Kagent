"""行情响应的统一新鲜度元数据（2026-12-24）。

此前只有 ``/market``/``/bootstrap`` 带部分 ``meta``：``/stock`` 的 ``collected_at``
是响应时的 ``datetime.now()``、``quality`` 来自 service 级共享字段；``/iv/chart``
只有 ``quality/source``；``/index-tick`` 没有。调用方无法统一判断一个数值是
TTL 内的缓存、本次上游新值、过期降级，还是已冻结的历史。

这里给出两个**语义稳定**的补充块（不改变既有响应字段）：

- ``request_id``：本进程内递增的观测号（只用于日志/排查，不做跨重启排序）；
- ``server_time`` / ``observed_at`` / ``expires_at`` / ``ttl_s`` / ``finalized`` /
  ``stale``：数据抓取时间与时效；
- ``source`` / ``quality``：来源短枚举与质量（由各端点自己填真实值）。

``observed_at`` 用数据真正被抓取/构建的时间，而不是生成响应的 ``now()``。
"""

from __future__ import annotations

import itertools
import threading
from datetime import datetime, timedelta
from typing import Any

_SEQ = itertools.count(1)
_SEQ_LOCK = threading.Lock()


def next_request_id() -> str:
    """进程内小请求号：``req-000001``。测试/日志可读即可，不承诺跨重启唯一。"""
    with _SEQ_LOCK:
        return f"req-{next(_SEQ):06d}"


def now_iso() -> str:
    """本地时区带偏移的 ISO 时间（秒级）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return None


def add_ttl(observed_at: str | None, ttl_s: float | None) -> str | None:
    """``observed_at + ttl_s`` → ISO 字符串；无法解析/无 TTL 返回 None。"""
    if not observed_at or ttl_s is None:
        return None
    dt = _parse(observed_at)
    if dt is None:
        return None
    try:
        return (dt + timedelta(seconds=float(ttl_s))).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def stamp(*, observed_at: str | None = None, ttl_s: float | None = None,
          finalized: bool = False, stale: bool = False,
          source: str | None = None, quality: str | None = None,
          units: dict | None = None) -> dict:
    """生成统一的 ``meta`` 字段块。

    - ``finalized=True`` 表示显式历史交易日冻结数据：``expires_at=None``、无 TTL；
    - ``stale=True`` 表示超过 TTL 后仍返回的降级/磁盘旧值；
    - ``observed_at`` 缺省用当前时刻（仅当调用方确实没有更早的抓取时间时）。
    """
    obs = observed_at or now_iso()
    out: dict[str, Any] = {
        "request_id": next_request_id(),
        "server_time": now_iso(),
        "observed_at": obs,
        "expires_at": None if finalized else add_ttl(obs, ttl_s),
        "finalized": bool(finalized),
        "stale": bool(stale),
    }
    if ttl_s is not None:
        out["ttl_s"] = ttl_s
    if source is not None:
        out["source"] = source
    if quality is not None:
        out["quality"] = quality
    if units is not None:
        out["units"] = units
    return out


def attach(payload: dict, *args, **kwargs) -> dict:
    """就地给 ``payload["meta"]`` 合并统一字段并返回 payload（薄封装）。"""
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    meta.update(stamp(*args, **kwargs))
    payload["meta"] = meta
    return payload


__all__ = ["add_ttl", "attach", "next_request_id", "now_iso", "stamp"]
