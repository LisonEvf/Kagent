"""Agent 状态定义（plan §5.1 Orchestrator 状态机）。

``AgentState`` 是 LangGraph ``StateGraph`` 的共享状态：所有 Agent 读写同一份
``state``，通过 ``phase`` 字段驱动状态机流转。

防死循环（plan §5.1）：
- ``recursion_limit=50``（编译时设置）
- ``cost_used`` 成本预算，超限强制进入 CLOSE
- ``signal_events`` 用 ``Annotated[list, operator.add]`` 追加合并，配合单写者去重
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from kagent.contracts.signal import SignalEvent


class AgentState(TypedDict):
    """状态机共享状态。"""

    # 当前阶段（状态机节点）
    phase: str
    # 数据层输入（DataAdapter 输出，只不追加/覆盖）
    market_snapshot: dict
    limit_up_pool: list
    yesterday_limit_premium: dict
    # Agent 产出
    review_card: dict
    structure_hypothesis: dict
    scenario_plan: dict
    auction_verdict: dict
    open30_verdict: dict
    risk_verdict: dict
    trade_intent: dict
    # 追加型：信号事件（单写者去重后写入）
    signal_events: Annotated[list[SignalEvent], operator.add]
    # 讨论流（SSE 推送给 UI）
    discussion: Annotated[list[dict], operator.add]
    # 风控/成本
    risk_halt: bool
    cost_used: float
    human_confirm: bool
