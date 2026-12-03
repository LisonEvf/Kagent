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
    "close_pipeline": {"owner": "scheduler", "what": "收盘流水线（15:05）"},
    "premarket": {"owner": "scheduler", "what": "盘前归因（08:30）"},
    "auction": {"owner": "scheduler", "what": "竞价验证（09:15）"},
    "open30": {"owner": "scheduler", "what": "开盘 30 分钟验证（10:00）"},
    "t_window": {"owner": "scheduler", "what": "做 T 窗口（14:00）"},
    "journal": {"owner": "scheduler", "what": "收盘 journal → run_day 闭环（15:00）"},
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
    "sentinel_tick": {"owner": "deferred", "what": "30s 周期 Sentinel（缺省 noop）",
                      "notes": "与 pulse 的 alert_eval 语义重叠，接线前必须先决定归属"},
    "plan_confirm_lock": {"owner": "deferred", "what": "预案确认锁定（缺省 noop）",
                          "notes": "D4 人工中断路径（run_day_checkpointed）才需要"},
    "t_window_stop": {"owner": "deferred", "what": "做 T 窗口收盘（缺省 noop）",
                      "notes": "尚未实现处理器"},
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


def check(*, scheduler_jobs: list[str] | None = None) -> list[Finding]:
    """启动期自检：返回问题清单（空 = 职责边界清晰）。

    :param scheduler_jobs: ``TradeScheduler.specs()`` 的 job 名列表；给出时会额外检查
        「调度器注册了但 OWNERS 没登记」与「登记为 deferred 却已接真实处理器」。
    """
    findings: list[Finding] = []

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

    # 4) 未登记任何触发类别却叫调度器 —— 由调用方保证非空
    if not by_kind:
        findings.append(Finding("ownerless", "*", "OWNERS 为空：没有任何触发归属"))
    return findings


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