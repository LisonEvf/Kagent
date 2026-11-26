"""盘前简报契约（对应 plan §7.8 / §16.4.4，B3.10）。

:class:`PreMarketBrief` 是 PreMarketAgent 的盘前输出：判定主线逻辑是否变化、
受影响板块与是否需要人工确认。由 LLM（``P_PREMARKET_01``）生成，
经规则引擎 R_PREMARKET 交叉校验后落入 ``premarket_briefs`` 表。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class PreMarketBrief(BaseModel):
    """盘前简报（plan §7.8）。"""

    date: str = Field(..., description="交易日 YYYY-MM-DD")
    logic_changed: bool = Field(..., description="主线逻辑是否发生变化")
    affected_sectors: list[str] = Field(default_factory=list,
        description="受影响的板块名列表")
    note: str = Field(default="", max_length=500, description="简报说明")
    requires_human_confirm: bool = Field(default=False,
        description="是否需要人工确认（政策/外盘扰动时标 true）")
