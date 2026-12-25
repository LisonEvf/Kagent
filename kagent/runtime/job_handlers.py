"""分阶段 job 的处理器（P2-3）。

## 背景：9 个 job 里 8 个是空操作

``TradeScheduler.register_defaults()`` 注册了 plan §5.4 的 9 个 job，但
``kagent/api/app.py`` 调用时**不传 handlers**，于是除 ``journal``（→ ``run_day``）
以外全部落到 ``_noop``：

```
premarket / auction / open30 / t_window / close_pipeline / sentinel_tick
/ plan_confirm_lock / t_window_stop
```

它们被 ``trigger_owners`` 登记成 ``deferred`` —— 标签比"登记为已接线"诚实，
但**行为没有任何变化：到点什么都不发生**。用户看到的「阶段状态机自己推进」
实际上只有 ``journal`` 那一次闭环。

## 为什么不能直接把 ``run_day`` 塞给每个 job

``run_day`` 跑的是**完整闭环**（premarket→auction→open_verify→intraday→t_window→close）。
把它挂到 5 个阶段 job 上，等于每个交易日重跑 5 次完整闭环 —— 既浪费，
又会让 ``journal`` 的幂等键与阶段 job 互相打架。

所以这里的每个 handler **只做该阶段该做的事**：采集该阶段的事实、落盘、
必要时发告警。**不做结论、不下单、不调 LLM。**

## 设计约束

1. **不抛异常**：单个阶段失败不能让 APScheduler 的 job 炸掉整个调度器；
   一律 ``faults.record`` 后返回。
2. **可补跑**：``catch_up_on_start`` 会补跑当天已过时刻的 job，
   所以 handler 必须幂等（同一天跑两次结果一致）。
3. **不碰交易数据**：只写 ``data/memory/`` 下的观测记录，不写账本、不改持仓。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

LOGGER = logging.getLogger("kagent.jobs.phases")

# 15:05 的分钟线回补线程：同一天只拉一次（scheduler catch-up 可能重入）。
_MINUTE_EOD: dict[str, Any] = {"date": "", "thread": None}


def _today(date: str) -> str:
    return str(date or datetime.now().strftime("%Y-%m-%d"))


def _safe(name: str, fn, date: str) -> dict:
    """统一包装：失败记 fault，不抛。"""
    from kagent.runtime import faults

    try:
        out = fn(date)
        return out if isinstance(out, dict) else {"ok": True}
    except Exception as exc:  # noqa: BLE001 - 阶段失败不得拖垮调度器
        faults.record(f"jobs.{name}", exc, kind="degraded")
        LOGGER.warning("[jobs] %s 失败：%s: %s", name, type(exc).__name__, exc)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _snapshot() -> dict:
    """取一次全市场快照。

    D15-14 修正：此前这里写的是 ``svc.snapshot()`` —— ``LiveMarketService``
    没有这个方法（只有 ``market_snapshot()``）。``hasattr`` 守卫让错误变成了
    静默的 ``{}``，于是 2026-12-15 早上 auction / open30 的 phase_marks
    payload **全是 null**，而测试只断言「有痕迹」所以全绿。
    """
    from kagent.live.service import LiveMarketService

    svc = LiveMarketService()
    return svc.market_snapshot() or {}


# ---------------------------------------------------------------- premarket


def premarket(date: str) -> dict:
    """盘前（08:30）：核对昨日是否已结账 + 记录今日观察池快照。

    为什么这几件事：它们都是**读**昨日结果，不影响今日判断，
    但漏掉会让「昨天的事今天没人管」（复盘里 12-01 那次「收盘后没有及时跟进」
    就是这个形状）。
    """
    async def _noop() -> None:  # 占位，保持签名一致
        return None

    def run(d: str) -> dict:
        out: dict[str, Any] = {"date": d}
        # 1) 昨日闭环检查（只读）
        try:
            from kagent.live import review_settlement

            out["settled_days"] = len(review_settlement.settled_days())
        except Exception:  # noqa: BLE001
            out["settled_days"] = None
        # 2) 观察池现状（只读）
        try:
            from kagent.live import watchlist

            # D15-14：watchlist 没有 load()，正确入口是 list_items()。
            out["watch_n"] = len(watchlist.list_items() or [])
        except Exception:  # noqa: BLE001
            out["watch_n"] = None
        # 3) 记一行「盘前已执行」，供 /pulse 的 triggers 显示
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "premarket", out)
        except Exception as exc:  # noqa: BLE001 - 记录失败不影响
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:96', exc, kind="degraded")
        return out

    return _safe("premarket", run, _today(date))


# ---------------------------------------------------------------- auction


def auction(date: str) -> dict:
    """竞价（09:15）：采集竞价快照并落盘，供开盘验证对比。

    **只采集、不判定**：判定由 ``auction_verdict`` 在生成判断卡时做，
    这里抢先判一遍只会产生两个口径。
    """
    def run(d: str) -> dict:
        snap = _snapshot()
        breadth = (snap or {}).get("breadth") or {}
        rows = {
            "date": d,
            "up": breadth.get("up"),
            "down": breadth.get("down"),
            "limit_up": breadth.get("limit_up"),
            "open_ratio": breadth.get("open_ratio"),
        }
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "auction", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:131', exc, kind="degraded")
        return rows

    return _safe("auction", run, _today(date))


# ---------------------------------------------------------------- open30


def open30(date: str) -> dict:
    """开盘 30 分钟（10:00）：采集「主线能不能延续」的三个事实。

    复盘 D12-02 的四条根因里有一条是「结构门槛把真实暴跌判成混沌」——
    那次事故的直接诱因就是**开盘 30 分没有留下当时的宽度快照**，
    事后只能凭记忆复述。这里把快照留死。
    """
    def run(d: str) -> dict:
        snap = _snapshot()
        breadth = (snap or {}).get("breadth") or {}
        rows = {
            "date": d,
            "up": breadth.get("up"),
            "limit_up": breadth.get("limit_up"),
            "fail_limit": breadth.get("fail_limit"),
            "fail_rate": breadth.get("fail_rate"),
            "touched_limit": breadth.get("touched_limit"),
        }
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "open30", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:168', exc, kind="degraded")
        return rows

    return _safe("open30", run, _today(date))


# ---------------------------------------------------------------- t_window


def t_window(date: str) -> dict:
    """做 T 窗口（14:00）：**只提醒，不动作**。

    按 plan §0，做 T 只对已有仓位处置、不开新仓。这里只统计
    「有几只持仓触及做 T 偏离阈值」，交给告警层决定要不要喊。
    """
    def run(d: str) -> dict:
        from kagent.live import holdings_store

        # D15-14：holdings_store 没有 load()，正确入口是 list_holdings()。
        try:
            holdings = holdings_store.list_holdings() or []
        except Exception:  # noqa: BLE001
            holdings = []
        rows = {"date": d, "holdings_n": len(holdings)}
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "t_window", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:199', exc, kind="degraded")
        return rows

    return _safe("t_window", run, _today(date))


# ---------------------------------------------------------------- close


def t_window_stop(date: str) -> dict:
    """做 T 窗口收盘（14:57）：记录「做 T 窗口已关闭」。

    这条 job 以前没有处理器（``OWNERS`` 里写「尚未实现处理器」）。
    现在它做的事有意保持极轻：把窗口结束这件事落一笔痕迹，
    让 ``/pulse`` 能回答「14:57 那次到底跑了没有」。

    **不做任何交易动作**：plan §0 规定做 T 只处置已有仓位，
    而「处置」要人确认，不能在收盘前自动执行。
    """
    def run(d: str) -> dict:
        rows = {"date": d, "window_closed_at": datetime.now().isoformat(timespec="seconds")}
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "t_window_stop", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:227', exc, kind="degraded")
        return rows

    return _safe("t_window_stop", run, _today(date))


def close_pipeline(date: str) -> dict:
    """收盘（15:05）：记录当日收盘事实 + 标记「可以结案了」。

    ⚠️ 这里**刻意不调用** ``run_day``：旧 LangGraph 闭环已退出应用主链
    （逻辑仍在 ``kagent.agents`` 供历史回归，调度器默认路径不连接它）。
    收盘流水线只负责**收尾观测**。
    """
    def run(d: str) -> dict:
        snap = _snapshot()
        breadth = (snap or {}).get("breadth") or {}
        rows = {
            "date": d,
            "up_ratio": breadth.get("up_ratio"),
            "limit_up": breadth.get("limit_up"),
            "limit_down": breadth.get("limit_down"),
        }
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "close_pipeline", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.runtime.job_handlers:258', exc, kind="degraded")
        # 15:05 收盘后：后台补当日全市场分钟线 → 自动建分钟复盘。
        # 这是「每天都能有」的入口；不阻塞调度器，失败记 fault 不抛。
        try:
            import os
            import threading

            if os.environ.get("KAGENT_API_TEST_MODE") != "1":
                old = _MINUTE_EOD.get("thread")
                if _MINUTE_EOD.get("date") != d or not (old and old.is_alive()):
                    def _minute_eod() -> None:
                        from kagent.runtime import faults
                        try:
                            from kagent.ivchannel.backfill import backfill_date
                            from kagent.live import minute_review

                            res = backfill_date(d)
                            LOGGER.info("[minute-eod] %s 分钟线：%s", d, res)
                            if res.get("status") == "ok":
                                doc = minute_review.build_day(d, force=True)
                                LOGGER.info("[minute-eod] %s 分钟复盘：%s", d,
                                            "ok" if doc.get("available") else doc.get("reason"))
                        except Exception as exc:  # noqa: BLE001
                            faults.record("jobs.minute_eod", exc, kind="degraded")

                    th = threading.Thread(target=_minute_eod, name="minute-eod",
                                          daemon=True)
                    _MINUTE_EOD["date"] = d
                    _MINUTE_EOD["thread"] = th
                    th.start()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record("jobs.minute_eod.start", exc, kind="degraded")
        return rows

    return _safe("close_pipeline", run, _today(date))


def journal(date: str) -> dict:
    """15:00 收盘对账入口（替代旧 LangGraph ``run_day``）。

    应用主链的日终冻结/验证由 ``bootstrap``/pulse 完成；这里只负责触发
    复盘结算补算并留下调度痕迹，不跑旧闭环、不写第二套账。
    """
    def run(d: str) -> dict:
        rows: dict = {"date": d}
        try:
            from kagent.live import review_source

            res = review_source.auto_settle() or {}
            rows["review_ran"] = bool(res.get("ran"))
            rows["review_settled"] = len(res.get("settled") or [])
            rows["review_reason"] = str(res.get("reason") or "")[:80]
        except Exception as exc:  # noqa: BLE001 - 对账补算失败不拖垮调度器
            from kagent.runtime import faults as _faults
            _faults.record("jobs.journal.review", exc, kind="degraded")
        try:
            from kagent.live import phase_marks

            phase_marks.mark(d, "journal", rows)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record("silent.runtime.job_handlers:journal", exc, kind="degraded")
        return rows

    return _safe("journal", run, _today(date))


#: job 名 → handler（供 ``register_defaults(handlers=...)`` 使用）
PHASE_HANDLERS = {
    "premarket": premarket,
    "auction": auction,
    "open30": open30,
    "t_window": t_window,
    "t_window_stop": t_window_stop,
    "close_pipeline": close_pipeline,
    "journal": journal,
}


def as_async_handlers() -> dict:
    """转成 ``TradeScheduler`` 需要的 ``async def handler(date: str)`` 形式。"""
    from kagent.runtime.scheduler import JobHandler  # noqa: F401 - 仅类型参考

    out = {}
    for name, fn in PHASE_HANDLERS.items():
        async def _h(date: str, _fn=fn, _name=name) -> None:
            # 外层也要兜一层：各 handler 内部有 _safe，但一旦有人替换/补丁了
            # PHASE_HANDLERS，异常就会直接抛进 APScheduler，把**整个 job 记成失败**。
            # 阶段任务失败只能影响自己，不能影响调度器。
            try:
                _fn(date)
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults

                faults.record(f"jobs.{_name}.async", exc, kind="degraded")
                LOGGER.warning("[jobs] %s 异步包装捕获异常：%s: %s",
                               _name, type(exc).__name__, exc)
        out[name] = _h
    return out


__all__ = ["PHASE_HANDLERS", "as_async_handlers", "premarket", "auction",
           "open30", "t_window", "t_window_stop", "close_pipeline", "journal"]
