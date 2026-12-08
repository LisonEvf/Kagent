"""复盘调权 API：归因 → 建议 → 人工确认后生效 → 可查变更史/回滚。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kagent.strategy import factor_weights as fw
from kagent.strategy import review_weights as rw

router = APIRouter(prefix="/api/v2/weights", tags=["factor-weights"])


class ApplyBody(BaseModel):
    weights: dict[str, float]
    reason: str = Field(..., min_length=1, description="必须写原因（进审计）")


class RollbackBody(BaseModel):
    index: int = Field(..., ge=0, description="审计史下标")
    reason: str = ""


@router.get("")
def get_weights() -> dict:
    """当前生效权重 + 允许区间 + 基线（UI 画区间用）。"""
    return {
        "ok": True,
        "current": fw.current(),
        "baseline": dict(fw.BASELINE),
        "bounds": {k: list(v) for k, v in fw.bounds().items()},
        "labels": fw.FACTOR_LABEL,
        "limits": {"min_ratio": fw.MIN_RATIO, "max_ratio": fw.MAX_RATIO,
                   "max_step": fw.MAX_STEP, "min_samples": fw.MIN_SAMPLES},
    }


@router.get("/review")
def review(since: str = "") -> dict:
    """**复盘建议**：从证伪档案归因，算出建议权重（不生效）。

    ``can_apply=False`` 时说明样本不足，此时 ``suggested`` 等于 ``current``
    ——不给会误导人的"建议"。
    """
    return {"ok": True, **rw.analyze(since=since)}


@router.post("/review/apply")
def review_apply(since: str = "") -> dict:
    """把当前建议**落盘生效**（这是人工确认的动作）。"""
    try:
        return {"ok": True, **rw.apply_suggestion(since=since, by="human")}
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/apply")
def apply_weights(body: ApplyBody) -> dict:
    """直接设置权重（带原因）。超出基线区间会被夹回。"""
    try:
        after = fw.apply(body.weights, reason=body.reason, by="human")
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "weights": after}


@router.post("/reset")
def reset_weights() -> dict:
    """回滚到基线。"""
    return {"ok": True, "weights": fw.reset(reason="用户回滚到基线")}


@router.get("/history")
def weight_history(limit: int = 100) -> dict:
    """变更史（时间升序，含原因 / 旧值 / 新值 / 样本量）。"""
    items = fw.history(limit=limit)
    for i, it in enumerate(items):
        it["index"] = i
    return {"ok": True, "n": len(items), "items": items}


@router.post("/rollback")
def rollback(body: RollbackBody) -> dict:
    """回滚到变更史里的某一版。"""
    try:
        after = fw.rollback_to(body.index, reason=body.reason or "", by="human")
    except IndexError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "weights": after}