"""Area 7 §7.3.3：行动汇总面板契约。

ActionSummary 是每个 Phase 结束时聚合各 Agent 输出的统一行动面板，
供 SSE 推送和 UI 展示。交易员看这一个面板就知道「现在该做什么」。

铁律：本契约纯数据结构，不含任何 LLM 调用。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ActionItem(BaseModel):
    """单条行动指令。"""

    priority: Literal["DO", "DON'T", "WATCH"] = Field(
        ..., description="DO=执行 / DON'T=禁止 / WATCH=观察等待"
    )
    category: str = Field(
        ..., description="开仓/止损/做T/仓位/观察/风控"
    )
    target: str = Field(
        default="全市场", description="标的代码或'全市场'"
    )
    instruction: str = Field(
        ..., max_length=300, description="自然语言指令"
    )
    condition: str = Field(
        default="", max_length=300, description="触发条件"
    )
    confidence_label: str = Field(
        default="MEDIUM", description="HIGH/MEDIUM/LOW（来自 confidence_translate）"
    )
    source: str = Field(
        default="", description="来源 agent（ReviewAgent/Sentinel/RiskAgent/...）"
    )


class ActionSummary(BaseModel):
    """单 Phase 的行动汇总面板。"""

    date: str = Field(..., description="交易日 YYYY-MM-DD")
    phase: str = Field(
        ..., description="AUCTION/OPEN_VERIFY/INTRADAY/T_WINDOW/CLOSE"
    )
    items: list[ActionItem] = Field(default_factory=list)
    risk_status: Literal["NORMAL", "HALT", "CAUTION"] = Field(
        default="NORMAL", description="当前风控状态"
    )
    generated_at: datetime = Field(default_factory=datetime.now)

    def to_envelope(self) -> dict:
        """供 SSE 推送的信封格式。"""
        return {
            "type": "action_summary",
            "date": self.date,
            "phase": self.phase,
            "risk_status": self.risk_status,
            "items": [item.model_dump() for item in self.items],
            "generated_at": self.generated_at.isoformat(),
        }
