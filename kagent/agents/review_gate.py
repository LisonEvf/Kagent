"""人工审核闸门（plan §7.5 / §16.4.3）。

PlanAgent 生成三档预案后，经人工确认（confirm）/ 驳回（reject）/ 修改后确认（amend）。
闸门返回 ``published`` 与最终 ``ScenarioPlan``；reject 时预案不发布。

硬边界：预案仅建议性质，未经人工确认不得进入下一交易日。
"""

from __future__ import annotations

from kagent.contracts.human_decision import HumanDecision
from kagent.contracts.plan import ScenarioPlan


def gate(plan: ScenarioPlan, decision: HumanDecision) -> tuple[bool, ScenarioPlan]:
    """人工审核闸门。

    :param plan: PlanAgent 生成的三档预案。
    :param decision: 人工决策（confirm/reject/amend）。
    :returns: ``(published, plan)``。confirm/amend 发布；reject 不发布（返回原预案标记）。
    """
    published = decision.published
    if not published:
        # reject：预案不发布，返回原预案（UI 标记为已驳回）
        return False, plan
    return True, plan
