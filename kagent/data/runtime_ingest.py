"""运行时自动落库：空库首启 / 收盘后增量。

迁移来源：旧 tdxview 的 IngestService 方案（runtime ingest + pending + scheduler），
落到 Kagent 的数据层实现里，复用现有 ``canonical_ingest`` 与 gateway：

- 本地 canonical 仓库为空/不存在：``ensure_warehouse_root()`` 建空库，catalog.DataService 以
  带类型零行视图启动（``warehouse_schema``），后台自动拉取最近一个已收盘交易日；
- 空库首启默认回补最近 ``KAGENT_BACKFILL_DAYS`` 个交易日（默认 60），
  A 股与 ETF 一起落库；已存在的分钟分区自动跳过，可断点续传；
- 已有仓库：15:30 之后（或启动时 catch-up）若 ``asOf`` 落后于最近已收盘交易日，
  自动补齐其后缺失的交易日（最多同样 N 日）；
- 幂等：同日分钟/日线文件覆盖式重写；``asOf`` 已追平则跳过；
- 状态放进程内，供 ``/api/v2/ingest/status`` 与前端空态提示读取。

注意：默认只回补 60 个交易日，其余 729 天历史仍需离线扩展回补。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from datetime import time as clock_time
from typing import Any

log = logging.getLogger("kagent.data.runtime_ingest")

CLOSE_READY = clock_time(15, 30)
DEFAULT_POLL_SECONDS = 30
DEFAULT_RETRY_MINUTES = 10
# 空库首启默认回补最近 60 个交易日；`KAGENT_BACKFILL_DAYS=0` 退回只补最新。
DEFAULT_BACKFILL_DAYS = 60


def _env_enabled() -> bool:
    raw = os.environ.get("KAGENT_AUTO_INGEST", "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def latest_completed_trading_day(now: datetime | None = None) -> str:
    """最近一个已收盘交易日（本地日历）。

    收盘前 → 上一交易日；交易日 15:30 之后 → 今天；周末/节假日 → 上一交易日。
    """
    from kagent.data.calendar import is_trading_day, prev_trading_day

    now = now or datetime.now()
    today = now.date()
    if is_trading_day(today) and now.time() >= CLOSE_READY:
        return today.isoformat()
    return str(prev_trading_day(today))


def configured_backfill_days() -> int:
    raw = os.environ.get("KAGENT_BACKFILL_DAYS", str(DEFAULT_BACKFILL_DAYS)).strip()
    try:
        return max(0, min(730, int(raw)))
    except (TypeError, ValueError):
        log.warning("[auto-ingest] KAGENT_BACKFILL_DAYS=%r 非法，用默认 %s", raw, DEFAULT_BACKFILL_DAYS)
        return DEFAULT_BACKFILL_DAYS


def recent_trading_days(end: str, n: int) -> list[str]:
    """截至 ``end``（含）的最近 n 个交易日，升序。"""
    if n <= 0:
        return []
    from kagent.data.calendar import is_trading_day, prev_trading_day

    cur = str(end)[:10]
    if not is_trading_day(cur):
        cur = str(prev_trading_day(cur))
    out = [cur]
    while len(out) < n:
        out.append(str(prev_trading_day(out[-1])))
    return list(reversed(out))


def trading_days_after(after: str, target: str) -> list[str]:
    """``(after, target]`` 内的交易日，升序。"""
    from kagent.data.calendar import next_trading_day

    after = str(after)[:10]
    target = str(target)[:10]
    out: list[str] = []
    cur = after
    while cur < target:
        nxt = str(next_trading_day(cur))
        if nxt > target:
            break
        out.append(nxt)
        cur = nxt
    return out


def _discover_universe() -> list[str]:
    """没有本地历史/快照时的兜底：从 TDX 全 A + ETF 板块取代码。"""
    try:
        from kagent.data.gateway import get_pool
        from kagent.data.enums import CATEGORY

        # 独立池名：不能占用 canonical-ingest（否则先 size=1 再要 8 会沿用单连接）。
        pool = get_pool("universe-discovery", size=1)
        rows = list(pool.stock_board_members(CATEGORY.A) or [])
        try:
            rows.extend(pool.stock_board_members(CATEGORY.ETF) or [])
        except Exception as exc:  # noqa: BLE001 - ETF 发现失败仍可先行落 A 股
            log.warning("[auto-ingest] 发现 ETF 板块失败：%s", exc)
        return sorted({
            str(r.get("code") or "").strip()
            for r in rows
            if len(str(r.get("code") or "").strip()) == 6
            and str(r.get("code") or "").strip().isdigit()
        })
    except Exception as exc:  # noqa: BLE001
        log.warning("[auto-ingest] 从上游发现股票池失败：%s", exc)
        return []


class RuntimeIngest:
    """空库 bootstrap + 收盘后增量落库的单例服务。"""

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
        poll_seconds: int | None = None,
        enabled: bool | None = None,
        ingest_fn: Callable[[str, list[str], dict[str, Any]], dict[str, Any]] | None = None,
        backfill_days: int | None = None,
    ) -> None:
        self._now = now_fn or datetime.now
        self._poll = int(
            poll_seconds if poll_seconds is not None
            else os.environ.get("KAGENT_AUTO_INGEST_POLL", DEFAULT_POLL_SECONDS)
        )
        self._enabled = _env_enabled() if enabled is None else bool(enabled)
        self._ingest_fn = ingest_fn
        self._backfill_days = (
            configured_backfill_days() if backfill_days is None else max(0, int(backfill_days))
        )
        self._lock = threading.RLock()
        self._running = False
        self._phase = "idle"
        self._message: str | None = None
        self._error: str | None = None
        self._target_date: str | None = None
        self._origin: str = "auto"
        self._symbols = 0
        self._progress: dict[str, int] = {"done": 0, "total": 0}
        self._last_run: dict[str, Any] | None = None
        self._history: list[dict[str, Any]] = []
        self._last_attempt_at: str | None = None
        self._days_total = 0
        self._days_done = 0
        self._current_day: str | None = None
        self._retry_after = 0.0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False
        self._warehouse_root: str | None = None
        # 60 日全市场回补的主要成本是逐票取分钟；默认 8 条会话（池会原地
        # 扩容，见 gateway.get_pool），可用 KAGENT_INGEST_WORKERS 覆盖。
        self._workers = max(1, int(os.environ.get("KAGENT_INGEST_WORKERS", "8") or 8))

    # ------------------------------------------------------------------ 状态
    def _health(self) -> dict[str, Any]:
        try:
            from kagent.data import catalog as tv

            if not tv.available():
                return {}
            svc = tv.get_data_service()
            h = svc.health()
            with self._lock:
                self._warehouse_root = str(getattr(svc, "warehouse_root", "") or "")
            return h
        except Exception as exc:  # noqa: BLE001 - 状态查询失败不能炸接口
            with self._lock:
                self._warehouse_root = self._warehouse_root or None
            log.info("[auto-ingest] health 暂不可用：%s", exc)
            return {}

    def status(self) -> dict[str, Any]:
        health = self._health()
        with self._lock:
            return {
                "enabled": self._enabled,
                "running": self._running,
                "started": self._started,
                "phase": self._phase,
                "message": self._message,
                "error": self._error,
                "targetDate": self._target_date,
                "symbols": self._symbols,
                "backfillDays": self._backfill_days,
                "daysTotal": self._days_total,
                "daysDone": self._days_done,
                "currentDay": self._current_day,
                "progress": dict(self._progress),
                "lastRun": self._last_run,
                "history": list(self._history),
                "lastAttemptAt": self._last_attempt_at,
                "nextRetryInSeconds": max(0, int(self._retry_after - time.monotonic())),
                "warehouseRoot": self._warehouse_root,
                "hasHistory": bool(health.get("hasHistory")),
                "asOf": health.get("asOf"),
                "dailyBars": health.get("dailyBars"),
                "minuteRows": health.get("minuteRows"),
                "tradingDays": health.get("tradingDays"),
            }

    def _set_phase(self, phase: str, message: str | None = None, **progress: int) -> None:
        with self._lock:
            self._phase = phase
            if message is not None:
                self._message = message
            if progress:
                self._progress = {
                    "done": int(progress.get("done", 0)),
                    "total": int(progress.get("total", 0)),
                }

    def _finish(self, status: str, message: str, *, error: str | None = None,
                counts: dict[str, Any] | None = None, target: str | None = None) -> None:
        h = self._health()
        run = {
            "status": status,
            "origin": self._origin,
            "targetDate": target,
            "message": message,
            "error": error,
            "counts": counts or {},
            "finishedAt": self._now().isoformat(timespec="seconds"),
            "asOf": h.get("asOf"),
            "hasHistory": bool(h.get("hasHistory")),
        }
        with self._lock:
            self._phase = status
            self._message = message
            self._error = error
            self._progress = {"done": 0, "total": 0}
            self._last_run = run
            self._history = [run, *self._history][:10]

    # ------------------------------------------------------------------ 调度
    def start(self) -> None:
        """启动后台线程（幂等）。本地建空库/空视图，不阻塞；网络在后台线程。"""
        with self._lock:
            if self._started:
                return
            self._started = True
        try:
            from kagent.data import canonical_ingest as ci
            from kagent.data import catalog as tv

            root = tv.ensure_warehouse_root()
            ci.ensure_warehouse(root)
            # 立刻建一次空视图（empty warehouse 也是合法启动态）。
            h = self._health()
            if h.get("hasHistory"):
                try:
                    ci.sync_trading_sessions(root)
                except Exception as exc:  # noqa: BLE001 - 参考时段补齐失败不阻塞
                    log.info("[auto-ingest] ref.trading_session 同步失败：%s", exc)
            if not h.get("hasHistory"):
                self._set_phase("waiting", "本地暂无历史数据，等待自动落库")
        except Exception as exc:  # noqa: BLE001 - 空库失败不阻塞进程启动
            log.warning("[auto-ingest] 启动检查失败：%s", exc)
            self._set_phase("error", f"本地仓库初始化失败：{exc}")
        self._thread = threading.Thread(target=self._loop, name="kagent-auto-ingest", daemon=True)
        self._thread.start()
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        with self._lock:
            self._started = False
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                log.exception("[auto-ingest] tick 异常")
            self._wake.wait(self._poll)
            self._wake.clear()

    def _tick(self) -> None:
        with self._lock:
            if not self._enabled or self._running:
                return
            if time.monotonic() < self._retry_after:
                return
        now = self._now()
        target = latest_completed_trading_day(now)
        health = self._health()
        as_of = health.get("asOf")
        if health.get("hasHistory") and as_of and str(as_of) >= target:
            with self._lock:
                if self._phase in ("waiting", "idle"):
                    self._phase = "idle"
                    self._message = f"canonical 已是最新交易日 {as_of}"
            return
        # 空库（hasHistory=false）随时先补最近已收盘日；有库则只有落后时才补。
        self.run_once(target=target, origin="auto")

    # ------------------------------------------------------------------ 执行
    def _default_ingest(self, days: list[str], codes: list[str],
                        info: dict[str, Any]) -> dict[str, Any]:
        from kagent.data import canonical_ingest as ci
        from kagent.data import catalog as tv

        total = len(days)
        minute_rows = 0
        fetched_days = 0
        for i, day in enumerate(days):
            with self._lock:
                self._current_day = day
            if ci.has_minutes_day(day):
                log.info("[auto-ingest] %s 已有分钟分区，跳过分钟拉取（可从断点续传）", day)
            else:
                self._set_phase(
                    "minutes", f"正在拉取 {day} 全市场分钟线（{i + 1}/{total}）",
                    done=i, total=total,
                )
                m = ci.fetch_minutes_day(day, codes=codes, workers=self._workers)
                minute_rows += int((m or {}).get("rows") or 0)
                fetched_days += 1
                log.info("[auto-ingest] %s 分钟完成：%s 行 / %s 只",
                         day, (m or {}).get("rows"), (m or {}).get("symbols"))
            with self._lock:
                self._days_done = i + 1

        self._set_phase(
            "daily", f"正在拉取 {days[0]} ~ {days[-1]} 共 {total} 个交易日日线",
            done=total, total=total,
        )
        daily = ci.ingest_daily(days, codes=codes, workers=self._workers)
        svc = tv.get_data_service()
        health = svc.refresh()
        return {
            "minutes": {
                "rows": minute_rows,
                "days": fetched_days,
                "symbols": len(codes),
                "day": days[-1],
            },
            "daily": daily,
            "asOf": health.get("asOf"),
        }

    def _plan_days(self, target: str, health: dict[str, Any]) -> list[str]:
        """空库 → 最近 N 个交易日；有库 → asOf 之后缺失的交易日（均受 backfill 上限约束）。"""
        as_of = str(health.get("asOf") or "")[:10]
        if bool(health.get("hasHistory")) and as_of:
            if as_of >= target:
                return []
            days = trading_days_after(as_of, target)
            if not days:
                return []
            if self._backfill_days > 0:
                return days[-self._backfill_days:]
            return days[-1:]
        return recent_trading_days(target, max(1, self._backfill_days))

    def run_once(self, *, target: str | None = None, origin: str = "manual",
                 force: bool = False) -> dict[str, Any]:
        """同步落库：空库按 backfill_days 回补，已有库只补 asOf 之后缺的交易日。"""
        with self._lock:
            if self._running:
                return self.status()
            self._running = True
            self._origin = origin
            self._error = None
            self._phase = "probing"
            self._message = "检查本地仓库状态"
            self._progress = {"done": 0, "total": 0}
            self._last_attempt_at = self._now().isoformat(timespec="seconds")
            self._target_date = target
            self._days_total = 0
            self._days_done = 0
            self._current_day = None
        try:
            from kagent.data import canonical_ingest as ci
            from kagent.data import catalog as tv

            root = tv.ensure_warehouse_root()
            ci.ensure_warehouse(root)
            svc = tv.get_data_service()
            health = svc.health()
            target = target or latest_completed_trading_day(self._now())
            days = self._plan_days(target, health)
            if not days and force:
                days = [target]
            with self._lock:
                self._target_date = target
            if not days:
                self._finish("skipped", f"本地已是最新交易日 {health.get('asOf')}",
                             target=target)
                return self.status()
            with self._lock:
                self._days_total = len(days)
                self._current_day = days[0]

            codes = ci.list_universe_codes(root)
            # 已有仓库里通常只有 A 股 v_bars；ETF 要通过板块清单显式并入，
            # 否则补充历史时永远不会覆盖 ETF。测试注入 ingest_fn 时不联网发现。
            etfs: list[str] = []
            if self._ingest_fn is None:
                etfs = ci.discover_etf_codes()
            if not codes:
                codes = _discover_universe()  # A + ETF（空库兜底）
            codes = sorted(set(codes) | set(etfs))
            if not codes:
                raise RuntimeError("无法确定 A 股/ETF 股票池（本地历史/快照为空，上游 stock_board_members 也没返回）")
            with self._lock:
                self._symbols = len(codes)
            log.info("[auto-ingest] 开始落库 %s ~ %s（%d 个交易日）：%d 只",
                     days[0], days[-1], len(days), len(codes))
            info: dict[str, Any] = {
                "symbols": len(codes), "targetDate": target, "days": list(days),
            }
            self._set_phase(
                "probing",
                f"准备落库 {len(days)} 个交易日（{days[0]} ~ {days[-1]}）· {len(codes)} 只",
                done=0, total=len(days),
            )
            if self._ingest_fn is not None:
                merged: dict[str, Any] = {
                    "days": {}, "minuteRows": 0, "minuteSymbols": 0, "minuteDays": 0,
                }
                for i, day in enumerate(days):
                    with self._lock:
                        self._current_day = day
                    self._set_phase(
                        "ingesting", f"落库 {day}（{i + 1}/{len(days)}）",
                        done=i, total=len(days),
                    )
                    res = self._ingest_fn(day, codes, info) or {}
                    dmap = (res.get("daily") or {}).get("days") or {}
                    if isinstance(dmap, dict):
                        merged["days"].update(dmap)
                    mm = res.get("minutes") or {}
                    merged["minuteRows"] += int(mm.get("rows") or 0)
                    merged["minuteSymbols"] = max(
                        int(merged["minuteSymbols"]), int(mm.get("symbols") or 0)
                    )
                    merged["minuteDays"] += 1
                    with self._lock:
                        self._days_done = i + 1
                result = {
                    "daily": {"days": merged["days"]},
                    "minutes": {
                        "rows": merged["minuteRows"], "symbols": merged["minuteSymbols"],
                        "day": days[-1], "days": merged["minuteDays"],
                    },
                }
            else:
                result = self._default_ingest(days, codes, info)
            health2 = svc.health()
            if not health2.get("hasHistory"):
                raise RuntimeError("落库后健康检查仍显示无历史数据")
            if str(health2.get("asOf") or "") < target:
                raise RuntimeError(
                    f"落库后校验失败：asOf={health2.get('asOf')!r}，预期不早于 {target}"
                )
            counts = dict(result.get("daily", {}) or {})
            minutes = result.get("minutes") or {}
            counts.update({
                "minutes": minutes.get("rows"),
                "minuteSymbols": minutes.get("symbols"),
                "minuteDay": minutes.get("day"),
                "minuteDays": minutes.get("days"),
                "symbols": len(codes),
                "daysRequested": days,
            })
            self._retry_after = 0.0
            daily_n = (
                counts.get("days")
                if not isinstance(counts.get("days"), dict)
                else sum(counts.get("days", {}).values())
            )
            day_note = f"（{len(days)} 个交易日）" if len(days) > 1 else ""
            self._finish(
                "done",
                f"已落库 {target}{day_note}：日线 {daily_n} · "
                f"分钟 {counts.get('minutes')} 行 · 标的 {len(codes)}",
                counts=counts,
                target=target,
            )
            log.info("[auto-ingest] %s", self._message)
            return self.status()
        except Exception as exc:  # noqa: BLE001 - 错误写回状态，后台线程下一轮重试
            detail = f"{type(exc).__name__}: {exc}"
            log.warning("[auto-ingest] 落库失败：%s", detail)
            self._retry_after = time.monotonic() + DEFAULT_RETRY_MINUTES * 60
            try:
                self._finish("error", f"落库失败：{detail}", error=detail, target=target)
            except Exception:  # noqa: BLE001
                self._set_phase("error", f"落库失败：{detail}")
            return self.status()
        finally:
            with self._lock:
                self._running = False
                self._progress = {"done": 0, "total": 0}

    def trigger(self, *, target: str | None = None) -> dict[str, Any]:
        """立即启动一次落库（接口按钮/空态重试）；不等结果。"""
        with self._lock:
            if self._running:
                return self.status()
        threading.Thread(
            target=self.run_once,
            kwargs={"target": target, "origin": "manual", "force": True},
            name="kagent-auto-ingest-run",
            daemon=True,
        ).start()
        return self.status()


_manager: RuntimeIngest | None = None
_manager_lock = threading.Lock()


def get_manager() -> RuntimeIngest:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = RuntimeIngest()
        return _manager


def start() -> RuntimeIngest:
    manager = get_manager()
    manager.start()
    return manager


def stop() -> None:
    global _manager
    with _manager_lock:
        m = _manager
    if m is not None:
        m.stop()
    with _manager_lock:
        _manager = None


def status() -> dict[str, Any]:
    return get_manager().status()


def trigger(*, target: str | None = None) -> dict[str, Any]:
    return get_manager().trigger(target=target)


__all__ = [
    "CLOSE_READY", "RuntimeIngest", "get_manager", "latest_completed_trading_day",
    "start", "status", "stop", "trigger",
]
