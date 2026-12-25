"""数据脉冲（D7-15 / D7-30）：分时段自动刷新节奏，行情实时、LLM 限频。

方案（三层解耦，频率从高到低）：

1. **行情脉冲**（本模块）：后台线程按 ``PHASE_POLL_S`` 分时段轮询——竞价 20s、
   开盘验证 30s、盘中 30s、收盘日志 120s、盘后 600s。每次脉冲只做
   「取数 + 纯规则评估 + 告警」；
2. **SSE 通知**：脉冲完成后经 ``/api/v2/stream`` 推 ``{"type":"pulse"}`` 轻量
   事件（只带 seq/phase/collected_at），前端收到后再拉对应 REST 缓存，
   避免前端各自定时轮询造成的重复取数；
3. **LLM 叙述**：按「交易日 + 行情指纹」缓存（D7-29），失败按指数退避冷却
   （300s→600s→1800s，连续 3 次失败当天不再自动重试），另有 ``narrator``
   内部限流器（最小间隔 + 日预算）兜底。

**午间休市（11:30–13:00，D7-30）**：市场没有新成交，行情基本静止，
因此这里统一降频——脉冲间隔拉长到 ``LUNCH_POLL_S``，并且
``llm_allowed()`` 返回 False，**脉冲驱动的 LLM 调用（阶段分析、叙述重算）全部停掉**。
收盘/盘后的判断不受影响（那是正常的复盘窗口）。
"""

from __future__ import annotations

from datetime import datetime

from kagent.live.service import is_lunch_break, market_segment, session_phase

# 各时段的脉冲间隔（秒）。AUCTION/OPEN_VERIFY 最快——这两段是验证窗口，
# 数据每分钟都在变；盘中 30s 平衡时效与 opentdx 窗口限流；盘后 10 分钟
# 只用于保持缓存可用（数据本身不再变化）。
PHASE_POLL_S: dict[str, int] = {
    "AUCTION": 20,
    "OPEN_VERIFY": 30,
    "INTRADAY_MONITOR": 30,
    "T_WINDOW": 30,
    "CLOSE_JOURNAL": 120,
    "IDLE": 600,
}
DEFAULT_POLL_S = 60

# 午休脉冲间隔：比盘中的 30s 慢一个量级。休市期间行情不变，
# 保留低频刷新只是为了 13:00 开盘时缓存已就绪、以及盘面若有大宗/公告能反映。
LUNCH_POLL_S = 300

# 精确市场时段 → 轮询间隔。与 workflow phase 分开：午休、等开盘、收盘集合
# 竞价不应沿用上午/尾盘的 30 秒高频轮询。
MARKET_POLL_S: dict[str, int] = {
    "PREMARKET": 60,
    "CALL_AUCTION": 20,
    "PREOPEN_WAIT": 60,
    "OPENING": 30,
    "MORNING": 30,
    "LUNCH": LUNCH_POLL_S,
    "PM_REOPEN": 20,
    "AFTERNOON": 30,
    "TAIL": 30,
    "CLOSE_AUCTION": 20,
    "POST_CLOSE": 120,
    "REVIEW_PLAN": 600,
    "CLOSED": 600,
}

# 需要评估告警/刷新行动台的交易时段（与 monitor.AlertHub 的门槛一致）
# Area 10 fix: CLOSE_JOURNAL 加入交易时段，收盘后脉冲继续运行
TRADING_PHASES = ("AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW", "CLOSE_JOURNAL")


def poll_interval(phase: str | None = None, now: datetime | None = None) -> int:
    """当前（或指定）时段的脉冲间隔秒数。

    午休优先于阶段：休市期间无论 ``session_phase`` 报什么（它把午休也归为
    ``INTRADAY_MONITOR``），一律按 ``LUNCH_POLL_S`` 降频。
    """
    now = now or datetime.now()
    if phase is not None:
        # 兼容旧调用/测试：显式 phase 时保留工作台阶段的节奏。
        if is_lunch_break(now):
            return LUNCH_POLL_S
        return PHASE_POLL_S.get(phase, DEFAULT_POLL_S)
    seg, _ = market_segment(now)
    if seg == "CLOSED" and now.weekday() >= 5:
        return 600
    return MARKET_POLL_S.get(seg, DEFAULT_POLL_S)


def llm_allowed(now: datetime | None = None) -> bool:
    """该时刻是否允许**脉冲驱动**的 LLM 调用（午休一律不允许）。

    决策依据：午休没有新成交，行情与判断不会实质变化，
    此时调模型既浪费预算又只会产出与上午重复的内容。
    注意：用户手动触发的 ``/llm/regenerate`` 不受此限制。
    """
    now = now or datetime.now()
    if is_lunch_break(now):
        return False
    seg, _ = market_segment(now)
    # 竞价刚结束的 5 分钟、午后重开的 5 分钟、收盘集合竞价都不新增 LLM 判断。
    # 非交易日保持旧行为（不让离线探查被误判成午休）。
    return seg not in ("PREOPEN_WAIT", "PM_REOPEN", "CLOSE_AUCTION")


def is_trading(phase: str | None = None) -> bool:
    p = phase or session_phase()[0]
    return p in TRADING_PHASES
