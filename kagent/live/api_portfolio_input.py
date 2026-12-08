"""持仓录入与成交回单路由（从 live/api.py 拆出，D11-08）。

## 为什么是本模块 + 显式 router

端点与 ``live/api.py`` 共享同一批模块级对象，而这些对象会被测试用
``monkeypatch.setattr(live_api, ...)`` 替换。为了让注入继续生效，本模块通过
``from kagent.live import api as _api`` **延迟访问**可变绑定，而不是在 import 期
固化引用；同时把端点注册到本模块自己的 router 上（由 ``live/api.py`` 负责挂载）。

## 边界

- 不下单、不接券商；写操作只落本地 JSON；
- 任何写操作都会让 ``action`` / ``bootstrap`` 缓存失效（计划依赖持仓与回单）。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from kagent.live import fills_store, holdings_store
from kagent.live.deviation import analyze as analyze_fills
from kagent.live.fills import parse_fills

router_input = APIRouter(prefix="/api/v2", tags=["portfolio-input"])

# 延迟访问 live/api.py 的模块级可变绑定（monkeypatch 友好）
from kagent.live import api as _api  # noqa: E402


def __getattr__(name: str):
    """把本模块里未定义的名字转发到 ``kagent.live.api``（供 ``from kagent.live.api_llm import X`` 用）。"""
    if name.startswith("_"):
        return getattr(_api, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ⚠️ 函数体内的全局查找走的是本模块 ``__dict__``，**不经过** 模块级 ``__getattr__``。
# 因此被端点直接使用的共享对象必须在这里显式绑定。它们是同一个 dict / 同一个 list
# 的**引用**（不是副本），所以 ``_cache.pop(...)`` 对 ``live/api.py`` 同样生效。
from kagent.live.api_state import _cache, _narrative, _narrative_fail  # noqa: E402
from kagent.live.api_state import get_analyst, set_analyst  # noqa: E402
from kagent.live.api import get_service  # noqa: E402
from kagent.live.api import _bootstrap, _schedule_enrich  # noqa: E402

class HoldingBody(BaseModel):
    code: str = Field(..., description="6 位代码")
    name: str = ""
    cost: float = Field(..., gt=0)
    shares: int = Field(..., gt=0)
    note: str = ""
    bought_at: str = Field("", description="建仓日期 YYYY-MM-DD（T+1 门控用；留空=未记录）")


@router_input.get("/holdings")
def holdings_get() -> dict:
    return {"items": holdings_store.list_holdings(), "path": str(holdings_store.PATH)}


@router_input.post("/holdings")
def holdings_add(body: HoldingBody) -> dict:
    try:
        items = holdings_store.upsert_holding(body.code, body.name, body.cost, body.shares,
                                              body.note, body.bought_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _cache.pop("action", None)
    _cache.pop("bootstrap", None)
    return {"ok": True, "items": items}


@router_input.delete("/holdings/{code}")
def holdings_del(code: str) -> dict:
    items = holdings_store.remove_holding(code)
    _cache.pop("action", None)
    _cache.pop("bootstrap", None)
    return {"ok": True, "items": items}


class FillsBody(BaseModel):
    csv: str = Field(..., description="券商成交回单 CSV 文本")
    save: bool = True


class FillRowBody(BaseModel):
    """单条成交回单（快速录入 / 编辑用）。

    字段尽量宽松（方向收中文、代码带不带市场前缀都行），
    真正的校验在 ``fills_store.normalize`` 里做，错误信息会精确到哪一个字段。
    """

    date: str = Field(..., description="成交日期 YYYY-MM-DD")
    code: str = Field(..., description="代码，可带 SH/SZ/BJ 前缀")
    side: str = Field(..., description="买入/卖出，或 buy/sell")
    price: float = Field(..., gt=0, description="成交价")
    shares: int = Field(..., gt=0, description="成交数量（股）")
    time: str | None = Field(default=None, description="成交时间 HH:MM:SS（可空）")
    name: str | None = None
    fee: float | None = Field(default=None, description="手续费（可空）")
    note: str | None = None


def _fills_analysis(rows: list[dict]) -> dict:
    payload = _api.action()
    return analyze_fills(rows, payload.get("plans", []), payload.get("holdings", []))


@router_input.post("/fills/preview")
def fills_preview(body: FillsBody) -> dict:
    """只解析 + 算偏差，不落库。"""
    parsed = parse_fills(body.csv)
    return {"ok": parsed["ok"], "parsed": parsed,
            "analysis": _fills_analysis(parsed["rows"]) if parsed["ok"] else None}


@router_input.post("/fills")
def fills_save(body: FillsBody) -> dict:
    """解析 + 去重落库 + 算偏差。"""
    parsed = parse_fills(body.csv)
    if not parsed["ok"]:
        return {"ok": False, "parsed": parsed, "analysis": None, "added": 0}
    items, added = fills_store.add_fills(parsed["rows"])
    _cache.pop("action", None)
    return {"ok": True, "parsed": parsed, "added": added, "total": len(items),
            "analysis": _fills_analysis(items)}


@router_input.get("/fills")
def fills_list(date: str | None = None) -> dict:
    items = fills_store.list_fills(date)
    return {"items": items, "analysis": _fills_analysis(items) if items else None}


@router_input.delete("/fills")
def fills_clear() -> dict:
    fills_store.clear()
    _cache.pop("action", None)
    return {"ok": True}


# ---------------------------------------------------------------- 单条增删改
#
# 需求："成交回单无法增删改"。原来只有「批量导入」和「清空」，
# 录错一条就得清空重来，漏一笔只能再粘一遍 CSV。
#
# 三个动作都返回**更新后的完整列表与偏差分析**，前端不用再发一次 GET，
# 避免"改完了但界面上还是旧的"。


@router_input.post("/fills/one")
def fills_add_one(body: FillRowBody) -> dict:
    """新增一条回单（手工补录 / 快速录入用）。"""
    try:
        rec = fills_store.add_one(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _cache.pop("action", None)
    items = fills_store.list_fills()
    return {"ok": True, "duplicate": bool(rec.get("duplicate")),
            "added": 0 if rec.get("duplicate") else 1,
            "record": rec, "items": items, "analysis": _fills_analysis(items)}


@router_input.put("/fills/one/{key}")
def fills_update_one(key: str, body: FillRowBody) -> dict:
    """修改一条回单（按旧 key 定位，返回新 key）。"""
    try:
        rec = fills_store.update_one(key, body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _cache.pop("action", None)
    items = fills_store.list_fills()
    return {"ok": True, "record": rec, "items": items,
            "analysis": _fills_analysis(items)}


@router_input.delete("/fills/one/{key}")
def fills_delete_one(key: str) -> dict:
    """删除单条回单。"""
    try:
        removed = fills_store.delete_one(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _cache.pop("action", None)
    items = fills_store.list_fills()
    return {"ok": True, "removed": removed, "items": items,
            "analysis": _fills_analysis(items) if items else None}
