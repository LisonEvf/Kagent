"""信号事件契约（对应 plan §7.6 / §13.5）。

:class:`SignalEvent` 是盘中触发的事件（竞价/开盘/盘中/风控/人工）。
资金流只做交叉验证，**绝不进入 SignalEvent 的触发条件**（硬边界 2）。
"""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field


class SignalEvent(BaseModel):
    """单个信号事件，带来源追溯。

    注意：``evidence`` 可引用资金流字段做交叉验证，但触发逻辑（由规则引擎判定）
    不得以资金流净流入作为充分条件。
    """

    event_id: str = Field(..., description="如 EVT-20261125-0930-001，事件流水号")
    # §7.4 新字段（plan）
    type: str = Field(default="", description="信号类型，如 BULL_TRAP")
    target: str = Field(default="", description="目标标的/板块名")
    scenario_judgement: str = Field(default="", description="情景判定，如 诱多嫌疑")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    # Area 7：置信度三档标签 + 自然语言详情
    confidence_label: str = Field(default="MEDIUM", description="HIGH/MEDIUM/LOW")
    confidence_detail: str = Field(default="", description="自然语言置信度详情")
    suggested_action: str = Field(default="", description="动作建议")
    falsify_condition: str = Field(default="", description="证伪条件")
    need_human_confirm: bool = Field(default=False, description="是否需要人工确认")
    # 旧字段（兼容生产方迁移）
    agent_id: str | None = None
    kind: str | None = Field(default=None, description="auction | open30 | intraday | risk | human | plan")
    conclusion: str | None = None
    structure_type: str | None = None
    verdict: str | None = None
    code: str | None = None
    sector: str | None = None
    evidence: list[str] | dict[str, str] = Field(default_factory=list, description="引用字段名（可含资金流交叉验证）；plan §7.4 为字典")
    timestamp: datetime = Field(default_factory=datetime.now)
