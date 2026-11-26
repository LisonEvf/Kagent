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
    agent_id: str
    kind: str = Field(..., description="auction | open30 | intraday | risk | human | plan")
    conclusion: str = Field(..., description="confirmed | falsified | pending | review | divergence")
    structure_type: str | None = None
    verdict: str | None = None
    code: str | None = None
    sector: str | None = None
    evidence: list[str] = Field(default_factory=list, description="引用字段名（可含资金流交叉验证）")
    timestamp: datetime = Field(default_factory=datetime.now)
