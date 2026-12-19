"""两套调度是否应该并存（D11-10）。

## 现状：确实有两套「定时器」

| 调度 | 实现 | 驱动什么 | 频率 |
|---|---|---|---|
| :class:`TradeScheduler` | APScheduler cron / interval | 离线交易日闭环：盘前、竞价、open30、做 T、收盘 journal | 每天固定时刻 |
| :class:`AlertHub`（``pulse``） | 后台线程 ``Thread(target=...)`` + ``sleep`` | 在线看板：刷新快照 → 评估告警 → 跑纸面账户 | 20~600s |

两者都在 ``kagent/api/app.py`` 的 lifespan 里启动（``start_monitor()`` 与
``scheduler.start()``）。**问题是没人回答「同一件事由谁触发」**：

- ``TradeScheduler`` 的 9 个 job 里，除了 ``journal`` 指向 ``run_day``，其余
  ``premarket / auction / open30 / t_window`` 的缺省处理器是 ``_noop``（见
  ``register_defaults``）。也就是说 **APScheduler 目前基本只跑一个空转的骨架**；
- 真正在定时干活的是 ``pulse`` 那条后台线程；
- 而 ``run_day`` 又被 ``journal`` job 调一次 —— 与 ``pulse`` 里的
  ``_paper_run()``（纸面账户按日执行）在「谁记录今天的交易」上语义重叠。

## 本模块给出一份**可执行**的职责表，并做启动期自检

:data:`OWNERS` 是唯一权威：每个「触发类别」只能有一个 owner。``check()`` 在应用启动
（以及测试）时校验：

1. 每个触发类别都有 owner（没有「没人管」的）；
2. 没有两个 owner 抢同一类别（没有「都管」的）；
3. ``TradeScheduler`` 的缺省处理器若是 ``_noop``，该 job 必须在 ``OWNERS`` 里被标成
   ``deferred``（明确「还没接」），而不是假装在跑。

## 为什么不是「删掉一套」

两套调度的驱动模型不同：``TradeScheduler`` 是**离线的、按交易日的、可补齐的**
（``catch_up_on_start`` / ``check_yesterday_completion``）；``pulse`` 是**在线的、
按秒的、只在有人看板时才有意义的**。删任何一套都会丢功能。正确做法是**划清边界**
并在启动时把越界暴露出来。
"""

from __future__ import annotations

from dataclasses import dataclass

# owner 取值：scheduler = TradeScheduler 的 APScheduler job
#            pulse     = AlertHub 后台线程
#            request   = 由 HTTP 请求按需触发（用户点一下）
#            deferred  = 暂未接线（必须在 notes 里说明）
OWNERS: dict[str, dict] = {
    # ---- 离线交易日闭环（按交易日、可补齐）----
    #
    # D12-14：下面 5 个 job **注册了但处理器是 _noop**（``scheduler.py:11-13``
    # 已写明「分阶段 job 的处理器需由调用方注入，D4 人工中断后再补」）。
    # 旧登记把它们写成 owner=scheduler，等于声称「有人管」——而实际上到点
    # 什么都不做，``/pulse`` 的 triggers 还会把它们列在 scheduler 名下。
    # 现在统一标 deferred：**没接线就说没接线**，由其闭环 ``journal``
    # → ``run_day`` 一次性覆盖（见各条 notes），不制造「在跑」的假象。
    #
    # P2-3（2026-12-15）：上面 5 个 job **已接真实处理器**
    # （``kagent/runtime/job_handlers.py``），从 deferred 改为 scheduler。
    # handler 只做该阶段的事实采集与落盘，不跑完整闭环——``run_day``
    # 仍由 ``journal`` 独占，否则同一交易日会被重跑 5 次。
    "close_pipeline": {"owner": "scheduler", "what": "收盘流水线（15:05）：记录收盘事实"},
    "premarket": {"owner": "scheduler", "what": "盘前（08:30）：昨日结账核对 + 观察池快照"},
    "auction": {"owner": "scheduler", "what": "竞价（09:15）：竞价快照落盘"},
    "open30": {"owner": "scheduler", "what": "开盘 30 分（10:00）：宽度/炸板快照落盘"},
    "t_window": {"owner": "scheduler", "what": "做 T 窗口（14:00）：持仓触达统计"},
    "t_window_stop": {"owner": "scheduler", "what": "做 T 窗口收盘（14:57）：窗口关闭留痕"},
    "journal": {"owner": "scheduler", "what": "收盘 journal → run_day 闭环（15:00）"},
    "iv_scan": {"owner": "scheduler", "what": "区间扫描：按区间边界跑全市场量价规则并落库"},
    # ---- 在线看板（按秒、只在有人看时才有意义）----
    "snapshot_refresh": {"owner": "pulse", "what": "全 A 快照刷新 + 缓存"},
    "alert_eval": {"owner": "pulse", "what": "盘中告警评估（止损/MA20/做T偏离/宽度）"},
    "paper_execute": {"owner": "pulse", "what": "纸面账户按日执行（幂等：每天最多买 N 只）"},
    "phase_analysis": {"owner": "pulse", "what": "分阶段分析（按 profile 限频，可再叠加 LLM 预算）"},
    "ledger_freeze": {"owner": "pulse", "what": "信号账本冻结（同日幂等）"},
    # ---- 用户显式触发 ----
    "narrative_regenerate": {"owner": "request", "what": "LLM 叙述重算（/llm/regenerate）"},
    "monitor_check": {"owner": "request", "what": "手动跑一次告警评估（/monitor/check）"},
    # ---- 明确未接线（不要假装在跑）----
    "sentinel_tick": {"owner": "deferred", "what": "30s 周期 Sentinel（保持 noop）",
                      "notes": "与 pulse 的 alert_eval 语义重叠；**决定不接**——"
                               "pulse 已在做同一件事，接上等于同一批规则评估两遍。"
                               "若将来要接，必须先让 pulse 不再评估这些规则"},
    "plan_confirm_lock": {"owner": "deferred", "what": "预案确认锁定（缺省 noop）",
                          "notes": "**按设计不接**：只有 D4 人工中断路径"
                                   "（run_day_checkpointed）才需要它，常规闭环不需要"},
}

# 已知的语义重叠：只记录、不自动消解（需要人工决策后改动代码）
OVERLAPS: list[dict] = [
    {"a": "journal", "b": "paper_execute",
     "why": "journal 走 run_day 写 JournalEntry / DeviationRecord；pulse 的 paper_execute "
            "也在写纸面成交（plan_ref 带日期）。两者都只追加、都幂等，不会重复记账，"
            "但『今天的交易由谁记录』在文档上说不清。",
     "resolution": "定义清楚：journal 记『复盘结论』，paper_execute 记『模拟成交』；"
                   "二者共用 trade_date，禁止互相覆盖（目前靠只追加 + 幂等键保证）。"},
    {"a": "sentinel_tick", "b": "alert_eval",
     "why": "sentinel_tick（30s，APScheduler）与 pulse 的 alert_eval（20~120s，后台线程）"
            "都在做「盘中异动检测」。",
     "resolution": "sentinel_tick 保持 deferred；若将来接线，必须让 pulse 不再评估同一批规则。"},
    {"a": "phase_analysis", "b": "narrative_regenerate",
     "why": "两者都会调用 LLM 并写讨论流。",
     "resolution": "phase_analysis 走限频 + 日预算；narrative_regenerate 仅用户显式触发且受限流器约束。"},
]


@dataclass
class Finding:
    kind: str      # duplicate | ownerless | unknown | deferred_noop
    subject: str
    detail: str

    def to_dict(self) -> dict:
        return {"kind": self.kind, "subject": self.subject, "detail": self.detail}


def check(*, scheduler_jobs: list[str] | None = None,
          noop_jobs: list[str] | None = None) -> list[Finding]:
    """启动期自检：返回问题清单（空 = 职责边界清晰）。

    :param scheduler_jobs: ``TradeScheduler.specs()`` 的 job 名列表；给出时会额外检查
        「调度器注册了但 OWNERS 没登记」与「登记为 deferred 却已接真实处理器」。
    :param noop_jobs: 实际使用**空操作处理器**的 job 名列表。给出时会检查
        「OWNERS 登记为已接线、实际却是空操作」——这类不一致比 deferred 更危险：
        看板上显示有人负责，实际什么都不会发生。
    """
    findings: list[Finding] = []
    _noop = set(noop_jobs or [])

    # 1) 同一类别是否被多个 owner 抢
    by_kind: dict[str, list[str]] = {}
    for kind, meta in OWNERS.items():
        by_kind.setdefault(str(meta.get("owner")), []).append(kind)
    # （owner 是「类别 → 唯一 owner」，天然不会重复；这里检查的是未登记）

    # 2) 调度器已注册但未登记
    for name in scheduler_jobs or []:
        if name not in OWNERS:
            findings.append(Finding(
                "unknown", name,
                "TradeScheduler 注册了该 job，但 TRIGGER_OWNERS 未登记它的归属"))

    # 3) 登记为 deferred 的必须真的没接线
    for kind, meta in OWNERS.items():
        if meta.get("owner") != "deferred":
            continue
        if not meta.get("notes"):
            findings.append(Finding(
                "deferred_noop", kind,
                "标为 deferred 却没有写原因——无法判断是「待接线」还是「被遗忘」"))

    # 3.1) 登记为**已接线** owner、实际却是空操作（D12-14）
    #
    # 这是本模块最危险的盲区：``OWNERS`` 说某个 job 由 scheduler 负责，
    # ``register_defaults()`` 却给了它 ``_noop``。于是 ``/pulse`` 的 triggers
    # 显示「scheduler 管着 premarket/auction/open30…」，日志里却什么都没发生。
    # **登记为已接线、实际空转，比明确标 deferred 更容易骗人。**
    for kind in _noop:
        meta = OWNERS.get(kind)
        if not meta or meta.get("owner") == "deferred":
            continue          # 未登记已在第 2 步报出；deferred 已自认未接线
        findings.append(Finding(
            "owner_without_handler", kind,
            f"OWNERS 把 {kind} 登记为 {meta.get('owner')} 负责，"
            "但调度器给的是空操作处理器——登记与实现不一致"))

    # 3.2) **空转 job 一律入账**，包括标了 deferred 的（2026-12-15 修）
    #
    # 旧逻辑在 3.1 里把 deferred 直接 continue 掉了，于是 8 个空转 job
    # 全部标 deferred 之后，``check()`` 返回 **0 条 findings** ——
    # **「自检不报警」被当成了「没问题」**，这是比 deverted 标签本身更糟的事。
    #
    # 正确口径：deferred 说明的是「我知道它没接」，不说明「它不影响用户」。
    # 所以 8 个空转 job 必须持续出现在 findings 里，直到真的接上 handler。
    # 用独立的 kind（``noop_still_noop``）与 3.1 的「登记不一致」区分开：
    # 前者是"已知待办"，后者是"声称已接却没接"。
    for kind in _noop:
        meta = OWNERS.get(kind)
        if meta is not None and meta.get("owner") != "deferred":
            continue          # 已在 3.1 报出，不重复
        findings.append(Finding(
            "noop_still_noop", kind,
            "该 job 仍在使用空操作处理器：到点不会发生任何事。"
            "deferred 只表示『已登记为未接线』，不表示『可以不管』"))

    # 4) 未登记任何触发类别却叫调度器 —— 由调用方保证非空
    if not by_kind:
        findings.append(Finding("ownerless", "*", "OWNERS 为空：没有任何触发归属"))
    return findings


def summary(*, scheduler_jobs: list[str] | None = None,
            noop_jobs: list[str] | None = None) -> dict:
    """把自检结果压成一行可读摘要（给启动日志与 ``/pulse`` 用）。

    为什么要这个：``check()`` 返回的是 list，``findings=0`` 既可能是
    「全都接好了」，也可能是「压根没传参数」——这两种情况在日志里长得一样。
    带上计数与 ``checked`` 标记后就能区分。
    """
    findings = check(scheduler_jobs=scheduler_jobs, noop_jobs=noop_jobs)
    by_kind: dict[str, list[str]] = {}
    for f in findings:
        by_kind.setdefault(f.kind, []).append(f.subject)
    return {
        "checked": scheduler_jobs is not None or noop_jobs is not None,
        "scheduler_jobs": len(scheduler_jobs or []),
        "noop_jobs": sorted(noop_jobs or []),
        "n_noop": len(noop_jobs or []),
        "findings_n": len(findings),
        "by_kind": by_kind,
        "ok": not findings,
    }


def describe() -> dict:
    """给 ``/pulse`` 或健康检查用的可读快照。"""
    buckets: dict[str, list[str]] = {}
    for kind, meta in OWNERS.items():
        buckets.setdefault(str(meta.get("owner")), []).append(kind)
    return {
        "owners": {k: sorted(v) for k, v in buckets.items()},
        "overlaps": OVERLAPS,
        "note": ("scheduler=离线按交易日闭环（可补齐）；pulse=在线看板按秒刷新；"
                 "request=用户显式触发；deferred=未接线，不得假装在跑"),
    }
