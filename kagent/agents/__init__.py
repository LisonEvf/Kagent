"""LEGACY LangGraph 运行层（plan §5）：Orchestrator 状态机 + 旧业务类。

⚠️ 这不是当前 live 主链。``kagent.live.api`` 的 bootstrap/action/pulse 不依赖
这里的类；它们保留给旧编排路径与历史测试。主链的真实职责标签见
``kagent.live.decision_audit``，不要把本包里的类名当作独立 Agent 的证据。

- Phase 2: review.py / flow.py / plan.py / premarket.py
- Phase 3: auction.py / open30.py / risk.py
- Phase 6: sentinel.py / t_trading.py / journal.py
"""

from __future__ import annotations

from kagent.agents.auction import AuctionAgent
from kagent.agents.badge import BadgeMachine, BadgeProjection
from kagent.agents.event_dedup import EventDedup
from kagent.agents.flow import FlowAgent
from kagent.agents.journal import JournalAgent
from kagent.agents.orchestrator import (
    RECURSION_LIMIT,
    PHASES,
    compile_orchestrator,
    invoke_orchestrator,
    orchestrator,
)
from kagent.agents.open30 import Open30Agent
from kagent.agents.plan import PlanAgent
from kagent.agents.premarket import PreMarketAgent
from kagent.agents.review import ReviewAgent
from kagent.agents.review_gate import gate as human_review_gate
from kagent.agents.risk import RiskAgent
from kagent.agents.sentinel import IntradaySentinel
from kagent.agents.state import AgentState
from kagent.agents.t_trading import TTradingAgent

__all__ = [
    "PHASES", "RECURSION_LIMIT",
    "compile_orchestrator", "invoke_orchestrator", "orchestrator", "AgentState",
    "ReviewAgent", "FlowAgent", "PlanAgent", "human_review_gate",
    "AuctionAgent", "Open30Agent", "RiskAgent",
    "EventDedup", "BadgeMachine", "BadgeProjection",
    "IntradaySentinel", "TTradingAgent", "JournalAgent",
    "PreMarketAgent",
]
