"""人工审核契约（plan §7.5 / §16.4.3）。

预案生成后需人工确认（确认发布 / 驳回 / 修改后确认）。
:class:`HumanDecision` 记录人工决策：动作、理由、时间。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class HumanDecision(BaseModel):
    """人工审核决策。"""

    action: str = Field(..., description="confirm | reject | amend",
                        choices=["confirm", "reject", "amend"])
    target: str = Field(..., description="被决策的预案 id / hypothesis_ref")
    reason: str = Field(default="", max_length=500, description="决策理由（留痕）")
    approved_by: str = Field(default="", description="操作人工号/昵称")
    timestamp: datetime = Field(default_factory=datetime.now)

    @property
    def published(self) -> bool:
        """confirm / amend → 预案发布；reject → 不发布。"""
        return self.action in ("confirm", "amend")
