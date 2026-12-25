"""旧版证伪档案 API（只读迁移档案）。

2026-12-25 起，唯一进入学习的预测口径是 ``prediction_ledger``（冻结的日终
预测、到期按原始 checks 验证）；本模块背后的 ``verdict_log`` 是同一 card_id
盘中重建、当天自行结案的旧 nowcast 账，只保留查询用于迁移审计。
写接口统一 410，避免再产生第二套“准确率”。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kagent.live import verdict_ledger

router = APIRouter(prefix="/api/v2/verdicts", tags=["verdict-ledger"])


class SealBody(BaseModel):
    card_id: str
    as_of: str = ""
    outcome: str = Field(..., description="confirmed | falsified | expired")
    cause: str = ""
    note: str = Field(default="", max_length=500)
    actual: dict = Field(default_factory=dict)


class AmendBody(BaseModel):
    card_id: str
    as_of: str = ""
    outcome: str = ""
    cause: str = ""
    note: str = Field(default="", max_length=500)


class NoteBody(BaseModel):
    card_id: str
    text: str = Field(..., max_length=500)
    as_of: str = ""


@router.get("/ledger")
def list_records(card_id: str = "", since: str = "", limit: int = 500) -> dict:
    """档案原始记录（时间升序）。``card_id`` 为空则返回全部。"""
    items = verdict_ledger.records(card_id=card_id, since=since, limit=limit)
    return {"ok": True, "n": len(items), "items": items}


@router.get("/ledger/effective")
def effective_record(card_id: str, as_of: str = "") -> dict:
    """某条判断的最终状态（结案 + 其后的修正合并后）。"""
    rec = verdict_ledger.effective(card_id, as_of)
    if rec is None:
        raise HTTPException(status_code=404, detail="该判断还没有结案记录")
    return {"ok": True, "record": rec}


@router.get("/ledger/stats")
def ledger_stats(since: str = "") -> dict:
    """命中率 / 按主题分布 / 按归因分布（第 6 步复盘加权的输入）。"""
    return {"ok": True, **verdict_ledger.stats(since=since)}


@router.get("/ledger/pending")
def ledger_pending() -> dict:
    """**待补录**清单：已生成但还没结案的判断（含到期日）。"""
    from kagent.live.api import bootstrap

    try:
        data = bootstrap()
        as_of = str(data["meta"]["trade_date"])
        cards = data.get("judgements") or []
    except Exception as exc:  # noqa: BLE001 - 快照不可用时给出明确原因
        raise HTTPException(status_code=503,
                            detail=f"快照不可用，无法计算待补录：{exc}") from exc
    pending = verdict_ledger.pending_for(as_of, cards)
    return {"ok": True, "as_of": as_of, "n": len(pending), "items": pending}


@router.post("/ledger/seal")
def seal_record(body: SealBody) -> dict:
    """已只读：旧证伪档案不再接受手工结案。"""
    raise HTTPException(
        status_code=410,
        detail="旧证伪档案已停止写入；请以不可变预测账本（prediction_ledger）为准",
    )


@router.post("/ledger/amend")
def amend_record(body: AmendBody) -> dict:
    """已只读。"""
    raise HTTPException(
        status_code=410,
        detail="旧证伪档案已停止写入；请以不可变预测账本（prediction_ledger）为准",
    )


@router.post("/ledger/note")
def add_note(body: NoteBody) -> dict:
    """已只读。"""
    raise HTTPException(
        status_code=410,
        detail="旧证伪档案已停止写入；请以不可变预测账本（prediction_ledger）为准",
    )
