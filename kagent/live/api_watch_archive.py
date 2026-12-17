"""阶段关注档案 API（kagent.live.watch_archive 的只读壳）。

    GET /api/v2/watch-archive?date=YYYY-MM-DD   某日的分时段关注档案
    GET /api/v2/watch-archive/dates             有档案的日期（最近优先）

设计口径见 ``kagent/live/watch_archive.py`` 的模块文档。这里只做**读**：
档案在脉冲里由 ``_stage_watch_archive`` 写入，不提供手工改写的入口。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException

from kagent.live import watch_archive

router = APIRouter(prefix="/api/v2", tags=["watch-archive"])


def _is_date(s: str) -> bool:
    return len(s) == 10 and s[4] == "-" and s[7] == "-" and s[:4].isdigit()


@router.get("/watch-archive/dates")
def watch_archive_dates() -> dict:
    """有档案的日期列表（最近优先）。"""
    ds = watch_archive.dates(limit=60)
    return {"dates": ds, "latest": ds[0] if ds else None}


@router.get("/watch-archive")
def watch_archive_day(date: str | None = None) -> dict:
    """某日的分时段关注档案。

    ``date`` 缺省 = 有档案的最新一日；都没有时返回今天（``exists=False``）。
    """
    if date is None or date == "":
        date = watch_archive.latest_date() or datetime.now().strftime("%Y-%m-%d")
    if not _is_date(date):
        raise HTTPException(status_code=400, detail="date 需为 YYYY-MM-DD")
    return watch_archive.day(date)
