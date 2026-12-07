"""自选（持续观察）API。

    GET    /api/v2/watch               自选列表 + 各自最近结论
    PUT    /api/v2/watch/{code}        加入自选（body: {name?, note?}）
    DELETE /api/v2/watch/{code}        移出自选

**语义说明**：加入自选 = 打开"持续观察"开关。之后
``/api/v2/pulse`` 驱动的观察会按规则（涨跌停 / 跌破关键位 / 主力净额反转 /
市场结构变化）决定是否自动复算，并在结论变化时推送 ``STOCK_ANALYSIS`` 告警。

加入自选**不会**立刻触发分析——用户点的是"开始盯"，想马上看结果就点核验面板里的一键分析。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kagent.contracts.stock_analysis import ACTION_LABEL
from kagent.live import stock_memory, watchlist
from kagent.rules.thresholds import threshold_config

router = APIRouter(prefix="/api/v2", tags=["watchlist"])


class WatchBody(BaseModel):
    name: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=120)


def _decorate(item: dict) -> dict:
    """补上最近一条分析的摘要信息（列表页直接渲染）。"""
    rec = stock_memory.latest(item["code"])
    out = dict(item)
    out["has_analysis"] = rec is not None
    if rec:
        out["last_reason"] = str(rec.get("reason") or "")[:160]
        out["last_source"] = str(rec.get("source") or "rules")
        out["last_falsify"] = list(rec.get("falsify") or [])[:2]
        out["last_label"] = ACTION_LABEL.get(str(rec.get("action") or ""), "")
    else:
        out["last_reason"] = ""
        out["last_source"] = ""
        out["last_falsify"] = []
        out["last_label"] = ""
    return out


@router.get("/watch")
def list_watch() -> dict:
    items = [ _decorate(it) for it in watchlist.list_items() ]
    limit = int(threshold_config("stock_analysis.watch_max_items", 20) or 20)
    return {
        "n": len(items),
        "limit": limit,
        "items": items,
        "min_interval_s": int(threshold_config("stock_analysis.watch_min_interval_s", 300) or 300),
        "note": "加入自选 = 打开持续观察；结论变化时会推送告警，不会自动下单",
    }


@router.put("/watch/{code}")
def add_watch(code: str, body: WatchBody | None = None) -> dict:
    code = code.strip()
    body = body or WatchBody()
    name = body.name
    if not name:
        # 没给名字就从行情补齐（失败也不阻断，UI 会显示代码）
        try:
            from kagent.live.api import get_service

            name = str(get_service().stock(code).get("name") or "")
        except Exception:  # noqa: BLE001
            name = ""
    try:
        items = watchlist.add(code, name=name, note=body.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "n": len(items), "items": [_decorate(it) for it in items]}


@router.delete("/watch/{code}")
def remove_watch(code: str) -> dict:
    items = watchlist.remove(code)
    return {"ok": True, "n": len(items), "items": [_decorate(it) for it in items]}