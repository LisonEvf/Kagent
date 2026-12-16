"""分钟复盘 API：事件流 / 题材强度时序 / 可溯源时间线。

路由前缀 ``/api/v2/minute-review``。只读为主；``POST /{date}/build`` 是
显式的重建入口（算完写 ``var/minute_review/{date}/review.json``）。
"""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query

from kagent.live import minute_review as mr

router = APIRouter(prefix="/api/v2/minute-review", tags=["minute-review"])

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _check_date(date: str) -> str:
    if not _DATE_RE.match(str(date or "")):
        raise HTTPException(status_code=422, detail="date 需为 YYYY-MM-DD")
    return date


@router.get("")
def list_reviews(limit: int = Query(default=20, ge=1, le=100)) -> dict:
    """已生成的分钟复盘日期（倒序）。"""
    base = mr._minute_dir()
    dates: list[str] = []
    if base.exists():
        for p in base.iterdir():
            if p.is_dir() and _DATE_RE.match(p.name) and (p / "review.json").exists():
                dates.append(p.name)
    dates.sort(reverse=True)
    dates = dates[:limit]
    return {"ok": True, "dates": dates, "latest": dates[0] if dates else None}


@router.get("/latest")
def latest_review() -> dict:
    from kagent.live import minute_review as _mr

    date = _mr.latest_date()
    if not date:
        return {"ok": True, "available": False, "reason": "尚无分钟复盘产物"}
    doc = _mr.load_review(date)
    return doc if doc else {"ok": True, "available": False, "date": date,
                            "reason": "review.json 不可读"}


@router.post("/{date}/build")
def build_review(date: str, force: bool = Query(default=False)) -> dict:
    """重建某日分钟复盘（读 intraday + state，写 review.json）。"""
    date = _check_date(date)
    doc = mr.build_day(date, force=force)
    return doc


@router.get("/{date}/events")
def review_events(date: str, key_only: bool = Query(default=False),
                  limit: int = Query(default=500, ge=1, le=5000)) -> dict:
    """只取事件流（含 id / 时间 / 类型 / 证据字段 / 题材归属）。"""
    date = _check_date(date)
    doc = mr.load_review(date)
    if not doc:
        return {"ok": True, "available": False, "date": date, "events": [],
                "reason": "该日分钟复盘尚未生成（先 POST .../build）"}
    evs = doc.get("key_events") if key_only else doc.get("events")
    evs = evs or []
    return {"ok": True, "available": True, "date": date, "total": len(evs),
            "events": evs[:limit]}


@router.get("/{date}")
def get_review(date: str) -> dict:
    """完整分钟复盘：题材序列 + 事件 + 叙事引用。"""
    date = _check_date(date)
    doc = mr.load_review(date)
    if not doc:
        return {"ok": True, "available": False, "date": date,
                "reason": "该日分钟复盘尚未生成（先 POST .../build）"}
    return doc
