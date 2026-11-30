"""数据脉冲（D7-15）：分时段自动刷新节奏，行情实时、LLM 限频。

方案（三层解耦，频率从高到低）：

1. **行情脉冲**（本模块）：后台线程按 ``PHASE_POLL_S`` 分时段轮询——竞价 20s、
   开盘验证 30s、盘中/做T 45s、收盘日志 120s、盘后 600s。每次脉冲只做
   「取数 + 纯规则评估 + 告警」，**永远不调用 LLM**；
2. **SSE 通知**：脉冲完成后经 ``/api/v2/stream`` 推 ``{"type":"pulse"}`` 轻量
   事件（只带 seq/phase/collected_at），前端收到后再拉对应 REST 缓存，
   避免前端各自定时轮询造成的重复取数；
3. **LLM 叙述**：每个交易日只生成一次（``as_of`` 维度缓存），失败按指数退避
   冷却（300s→600s→1800s，连续 3 次失败当天不再自动重试），另有
   ``narrator`` 内部限流器（最小间隔 + 日预算）兜底。刷新行情不触发 LLM。

这样「实时监控」的成本落在 opentdx 取数与纯规则计算上，LLM 调用频率与
行情刷新频率完全解耦。
"""

from __future__ import annotations

from datetime import datetime

from kagent.live.service import session_phase

# 各时段的脉冲间隔（秒）。AUCTION/OPEN_VERIFY 最快——这两段是验证窗口，
# 数据每分钟都在变；盘中放缓到 45s 平衡 opentdx 窗口限流；盘后 10 分钟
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

# 需要评估告警/刷新行动台的交易时段（与 monitor.AlertHub 的门槛一致）
# Area 10 fix: CLOSE_JOURNAL 加入交易时段，收盘后脉冲继续运行
TRADING_PHASES = ("AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW", "CLOSE_JOURNAL")


def poll_interval(phase: str | None = None, now: datetime | None = None) -> int:
    """当前（或指定）时段的脉冲间隔秒数；午休降频到 180s；未知时段回退 60s。"""
    now = now or datetime.now()
    p = phase or session_phase()[0]
    hm = now.hour * 60 + now.minute
    if p == "INTRADAY_MONITOR" and 690 <= hm < 780:
        return 180
    return PHASE_POLL_S.get(p, DEFAULT_POLL_S)


def is_trading(phase: str | None = None) -> bool:
    p = phase or session_phase()[0]
    return p in TRADING_PHASES
