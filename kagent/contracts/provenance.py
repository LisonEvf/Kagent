"""数据溯源（plan A4 / 审计 B6 / O-01）：契约对象统一携带数据来源。

``Provenance`` 标记一段数据的来源（live / fixture / cache / synthetic）、
质量（ok / degraded）与派生信息，供复盘追溯「数据从哪来、是否可信」。

（在 A3 的 ``SectorStats.provenance`` 先被引入，此处提前落地该契约。）
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class Provenance(BaseModel):
    source: str = "fixture"            # "live" | "fixture" | "cache" | "synthetic"
    quality: str = "ok"                # "ok" | "degraded"
    collected_at: datetime = Field(default_factory=datetime.now)
    data_time: str | None = None       # 行情时间
    derived: bool = False              # 是否派生数据
    method: str = ""                   # 取数方法
    formula: str | None = None         # 派生公式（如有）
