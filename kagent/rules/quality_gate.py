"""数据质量闸门（plan §12.6 / A6）。

职责：在交易执行与人工确认环节插入硬门禁，杜绝「在不可信数据上开仓 / 确认」。
- ``guard()`` 读取 ``data_quality``（``ok`` / ``degraded`` / ``missing``），返回
  :class:`QualityVerdict`。
- ``allow_new_position=False`` 时 TradingAgent 落库前 ``assert`` 拦截（硬门禁）。
- ``allow_confirm=False`` 时 Orchestrator 强制 ``VerificationVerdict.result`` 为
  ``pending``，并追加 ``degraded_alert`` 事件。

硬边界（plan §0）：闸门失败 = 硬门禁，交易与确认都被拦截，不可被其它 Agent 覆盖。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from kagent.contracts.verification import VerificationVerdict


class QualityLevel(str, Enum):
    """数据质量等级（plan §12.6）。"""

    OK = "ok"
    DEGRADED = "degraded"
    MISSING = "missing"


class QualityVerdict(BaseModel):
    """数据质量闸门裁决。

    - ``allow_new_position``：是否允许落库开仓（``data_quality="ok"`` 才 true）。
    - ``allow_confirm``：是否允许人工确认生效（``data_quality="ok"`` 才 true）。
    """

    level: str = Field(default="missing", description="ok / degraded / missing")
    allow_new_position: bool = Field(
        default=False, description="数据可信才允许开仓（硬门禁）"
    )
    allow_confirm: bool = Field(
        default=False, description="数据可信才允许人工确认生效"
    )


def guard(data_quality: str | None = "missing") -> QualityVerdict:
    """闸门主入口（plan §12.6）。

    :param data_quality: 数据层标记，``ok`` / ``degraded`` / ``missing``。
        未知值按 ``missing`` 处理（fail-safe：默认拦截）。
    :returns: :class:`QualityVerdict`。
    """
    valid = (
        QualityLevel.OK.value,
        QualityLevel.DEGRADED.value,
        QualityLevel.MISSING.value,
    )
    level = data_quality if data_quality in valid else QualityLevel.MISSING.value
    ok = level == QualityLevel.OK.value
    return QualityVerdict(
        level=level,
        allow_new_position=ok,
        allow_confirm=ok,
    )


def force_pending_on_degraded(
    verdict: VerificationVerdict, data_quality: str | None = "missing"
) -> VerificationVerdict:
    """闸门未通过时，强制把 ``VerificationVerdict.result`` 降级为 ``pending``。

    保证「在不可信数据上不做 confirmed / falsified 的硬判定」（plan §12.6）。
    闸门通过时原样返回。
    """
    if guard(data_quality).allow_confirm:
        return verdict
    return verdict.model_copy(update={"result": "pending"})
