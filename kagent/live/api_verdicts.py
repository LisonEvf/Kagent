"""证伪档案 API：查询 / 补录 / 统计。"""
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
    """人工结案一条判断（自动验证拿不到的部分由人补）。"""
    if body.outcome not in ("confirmed", "falsified", "expired"):
        raise HTTPException(status_code=400,
                            detail="outcome 必须是 confirmed / falsified / expired")
    card = {"id": body.card_id, "as_of": body.as_of}
    from kagent.live.api import bootstrap

    try:
        data = bootstrap()
        card = next((c for c in (data.get("judgements") or [])
                     if str(c.get("id")) == body.card_id), card)
    except Exception as exc:  # noqa: BLE001 - 找不到卡也要能补录
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api_verdicts:86', exc, kind="degraded")
    row = verdict_ledger.seal(
        card, as_of=body.as_of or str(card.get("as_of") or ""),
        outcome=body.outcome, cause=body.cause, note=body.note,
        actual=body.actual, by="human",
    )
    return {"ok": True, "record": row}


@router.post("/ledger/amend")
def amend_record(body: AmendBody) -> dict:
    """事后修正（不改原记录，追加一条）。用于"当时判错了，但原因要重写"。"""
    row = verdict_ledger.amend(
        body.card_id, outcome=body.outcome, cause=body.cause,
        note=body.note, as_of=body.as_of,
    )
    return {"ok": True, "record": row}


@router.post("/ledger/note")
def add_note(body: NoteBody) -> dict:
    """纯备注（不改结案结果）。"""
    row = verdict_ledger.note(body.card_id, body.text, as_of=body.as_of)
    return {"ok": True, "record": row}
