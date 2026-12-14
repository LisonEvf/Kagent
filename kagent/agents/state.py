"""Agent 状态定义（plan §5.1 Orchestrator 状态机）。

``AgentState`` 是 LangGraph ``StateGraph`` 的共享状态：所有 Agent 读写同一份
``state``，通过 ``phase`` 字段驱动状态机流转。

防死循环（plan §5.1）：
- ``recursion_limit=50``（编译时设置）
- ``cost_used`` 成本预算，超限强制进入 CLOSE
- ``signal_events`` 用 ``Annotated[list, operator.add]`` 追加合并，配合单写者去重

⚠️ B1/C1（AUDIT 2026-11-26）：LangGraph 对 TypedDict 中**未声明**的键会静默丢弃。
节点读写的每一个键都必须在这里声明（否则整条状态机"空转"：`sector_anomalies`
被丢 → Sentinel 早退 → `signal_events=[]`；`journal_entry` 被丢 → 收盘无日志）。
``invoke_orchestrator`` 入口用 :data:`UNKNOWN_KEYS_GUARD` 校验输入，杜绝未知键混入。
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from kagent.contracts.signal import SignalEvent


class MarketInputs(TypedDict, total=False):
    """数据层输入（DataAdapter 输出）。"""

    trade_date: str
    market_snapshot: dict
    limit_up_pool: list
    yesterday_limit_premium: dict
    # 三段验证输入（AUCTION/OPEN_VERIFY 节点从运行时取；缺失记 pending）
    auction_leader_open_pct: float | None
    auction_volume_ratio: float | None
    sector_high_open_ratio: float | None
    sector_limit_up: int
    leader_board_time_ok: bool
    fail_limit_rate: float
    advance_non_main: float | None
    open30_event_time: str
    sector_anomalies: list
    divergences: list
    size_bias_minutes: int
    intraday: dict
    key_levels: dict
    holdings: list
    market_trend: str
    data_quality: str
    announcements: list
    sector_stats: list


class PlanContext(TypedDict, total=False):
    """复盘/预案上下文（AFTER_HOURS 产出）。"""

    review_card: dict
    structure_hypothesis: dict
    scenario_plan: dict
    watchlist: dict


class RuntimeCtl(TypedDict, total=False):
    """运行时控制 + 验证/日志产出。"""

    phase: str
    risk_halt: bool
    cost_used: float
    budget_tokens: int
    human_confirm: bool
    cash_position: float
    plan_scenario: str
    premarket_briefs: list
    actual_scenario: str | None
    execution_note: str
    verify_hit_num: int
    verify_total: int
    structure_actual: str | None   # C10：收盘快照重跑 RuleEngine 判定的实际结构
    fail_rate_history: list        # C10：炸板率最近 N 日序列（O-06 阈值提案）
    degraded_alerts: list
    auction_verdict: dict
    open30_verdict: dict
    open30_hint: str
    risk_verdict: dict
    trade_intent: dict
    journal_entry: dict
    deviation_records: list
    # Area 4：执行偏差核对（建议规模 vs 人工确认规模，proxy/broker 源）
    execution_deviations: list
    # C13：三段验证收口 —— 从 verification_records 投影的最终结论卡徽章（O-05 / B4）
    overall_badge: str
    # Area 7：行动汇总面板（每 Phase 结束时生成，供 SSE/UI 展示）
    action_summary: dict
    # D11-05：人工决策留痕（PLAN_READY / AUCTION 两处人工点的 HumanDecision 全文）
    auction_human_decision: str


class AgentState(MarketInputs, PlanContext, RuntimeCtl, total=False):
    """状态机共享状态（所有键必须显式声明，见模块注释）。"""

    signal_events: Annotated[list[SignalEvent], operator.add]
    discussion: Annotated[list[dict], operator.add]
    verification_records: Annotated[list[dict], operator.add]
    # Area 5：Agent 间事实冲突裁决记录（谁与权威数据源一致、是否交叉核验）
    conflict_records: Annotated[list[dict], operator.add]
    # D11-05：人工点（PLAN_READY / AUCTION）的 HumanDecision 留痕，只追加
    human_decisions: Annotated[list[dict], operator.add]

    # ---- 试水：INTRADAY 自循环节点（kagent/agents/intraday_tick.py）----
    # 这些键只被 `INTRADAY_LOOP`（`build_graph(with_intraday_loop=True)`）使用，
    # 默认链路上恒为空——**不改变既有闭环的输出结构**。
    #
    # `entry_tracker` 是 EntryTracker.snapshot() 的结果（跨脉冲状态），必须
    # 能在 checkpoint 里序列化，所以这里用 dict 而不是对象实例。
    entry_tracker: dict
    intraday_ticks: int
    intraday_alerts: Annotated[list[dict], operator.add]
    intraday_cards: list[dict]
    # 告警去重簿：`{dedup_key: 首次出现秒数}`。与 pulse 的 `AlertHub._seen` 同口径，
    # 但放在图状态里，checkpoint 之后能接着算——否则 `intraday_alerts` 这个
    # `operator.add` 累加键会在 480 轮里被同一条告警撑爆。
    intraday_seen: dict
    # 上一轮评估用的快照指纹：快照未变时不重复评估（图里的快照是常量）。
    intraday_snap_fp: str

    # ---- 第 2 档：区间扫描并入图（kagent/agents/iv_scan.py）----
    # 同样是「加键不换键」：默认链路上留空，不影响既有闭环。
    #
    # `iv_boundary` 是一个区间边界 (hh, mm, iv_code)；`iv_scanned` 是当日
    # **去重后**的已扫区间代码——「今天扫了几个区间」靠它算，重复触发不会虚高。
    iv_boundary: tuple[int, int, str]
    iv_last: dict
    iv_scanned: list[str]
    iv_hits_total: int


# 供 invoke_orchestrator 校验输入：未知键会被 LangGraph 静默丢弃，必须显式报错。
UNKNOWN_KEYS_GUARD = set(AgentState.__annotations__)


def _validate_initial(initial: dict) -> dict:
    """拒绝未知状态键（会被 LangGraph 丢弃）。"""
    unknown = set(initial) - UNKNOWN_KEYS_GUARD
    if unknown:
        raise ValueError(
            f"未知状态键（会被 LangGraph 静默丢弃）：{sorted(unknown)}。"
            f"合法键见 AgentState.__annotations__。"
        )
    return initial
