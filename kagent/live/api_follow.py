"""跟风观察（Follow-Watch）只读 API。

    GET /api/v2/follow-watch?date=YYYY-MM-DD   某一交易日的观察板（缺省 = 最新）
    GET /api/v2/follow-watch/dates             有归档的交易日（升序）

只读：不写观察池、不改任何判断/仓位、不产生交易指令。
归档由 ``scripts/build_follow_watch.py`` 生成；若 live 快照的交易日更新，
``follow_watch.board()`` 会从快照现算并落盘该日（见 kagent/live/follow_watch.py）。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from kagent.live import follow_watch

router = APIRouter(prefix="/api/v2", tags=["follow-watch"])


def _is_date(s: str) -> bool:
    return len(s) == 10 and s[4] == "-" and s[7] == "-" and s[:4].isdigit()


@router.get("/follow-watch/dates")
def follow_watch_dates() -> dict:
    ds = follow_watch.dates()
    return {"dates": ds, "latest": ds[-1] if ds else None}


@router.get("/follow-watch")
def follow_watch_day(date: str | None = None) -> dict:
    if date is not None and date != "" and not _is_date(date):
        raise HTTPException(status_code=400, detail="date 需为 YYYY-MM-DD")
    try:
        return follow_watch.board(date or None)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
