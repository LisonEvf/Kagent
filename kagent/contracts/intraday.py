"""盘中监控契约（对应 plan §7.11 / §13.9）。

:class:`IntradayAlert` 是 IntradaySentinel 的盘中告警输出；
:class:`IntradayAlerts` 是单交易日全部告警汇总。

铁律（plan §15.7）：
- 只描述已触发的阈值，不得添加新判断。
- ``evidence`` 每条必须引用一个输入字段。
- 资金流只能写入 ``flow_crosscheck`` 字段并标注「仅疑问」，绝不进入触发条件。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# 告警类型
STYLE_SHIFT = "style_shift"          # 双维度风格切换告警
STRUCTURE_ALERT = "structure_alert"  # 结构维度单维度⚠
FLOW_ALERT = "flow_alert"            # 资金维度单维度⚠
BULL_TRAP = "bull_trap"              # 诱多
BEAR_TRAP = "bear_trap"              # 诱空
ACCELERATE = "accelerate"            # 加速
RETREAT = "retreat"                  # 退潮


class IntradayAlert(BaseModel):
    """单条盘中告警。

    ``confidence`` 由规则引擎给出（命中维度数 / 最大维度数），不得由 LLM 生成。
    ``evidence`` 每条引用一个输入字段名（§15.7）。
    ``flow_crosscheck`` 仅承载资金流交叉验证，标「仅疑问」，不进入触发。
    """

    code: str | None = None
    sector: str | None = None
    kind: str = Field(..., description=STYLE_SHIFT + "/" + STRUCTURE_ALERT + "/…")
    conclusion: str = Field(..., description="style_shift | structure_alert | flow_alert | bull_trap | bear_trap | accelerate | retreat")
    confidence: float = 0.0
    # Area 7：置信度三档标签 + 自然语言详情（供 UI 展示）
    confidence_label: str = Field(default="MEDIUM", description="HIGH/MEDIUM/LOW")
    confidence_detail: str = Field(default="", description="自然语言置信度详情")
    evidence: list[str] = Field(default_factory=list, description="引用字段名（每条一个）")
    # Area 7：证据自然语言渲染（保留原始 evidence 供审计）
    evidence_readable: str = Field(default="", description="证据自然语言版本")
    flow_crosscheck: list[str] = Field(default_factory=list,
        description="资金流交叉验证，标『仅疑问』，不进入触发条件")
    suggested_action: str = Field(default="", max_length=300,
        description="动作建议（≤仓位数字，仅说明）")
    timestamp: datetime = Field(default_factory=datetime.now)


class IntradayAlerts(BaseModel):
    """单交易日盘中告警汇总。"""

    date: str
    alerts: list[IntradayAlert] = Field(default_factory=list)
    style_shift: bool = False
    market_trend: str = "normal"  # accelerate / normal / retreat
    timestamp: datetime = Field(default_factory=datetime.now)

    def to_envelope(self, agent: str = "IntradaySentinel") -> dict:
        """供状态机 / SSE 推送的摘要。"""
        return {
            "agent_id": agent,
            "date": self.date,
            "style_shift": self.style_shift,
            "market_trend": self.market_trend,
            "alerts": [a.model_dump() for a in self.alerts],
        }
