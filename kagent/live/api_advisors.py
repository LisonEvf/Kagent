"""顾问 API：查看预置顾问 / 当前挂载 / 推荐 / 挂载与卸载（全部留痕）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kagent.agents import advisors as adv

router = APIRouter(prefix="/api/v2/advisor", tags=["advisors"])


class MountBody(BaseModel):
    advisor_id: str = Field(..., description="预置顾问 id：theme/trend/rebound/neutral")
    reason: str = Field(..., min_length=1, description="必须写原因（进审计）")


@router.get("")
def get_advisor() -> dict:
    """当前挂载的顾问 + 实际生效参数（权重已叠加顾问偏好）。"""
    return {"ok": True, **adv.resolve()}


@router.get("/all")
def list_advisors() -> dict:
    """全部预置顾问。**这是"预置"的体现**：可选集合是封闭的，不由 LLM 生成。"""
    return {"ok": True, "default": adv.DEFAULT_ADVISOR, "items": adv.list_all()}


@router.get("/recommend")
def recommend() -> dict:
    """按当前市场状态**推荐**顾问（不自动挂载）。"""
    from kagent.live.api import bootstrap

    try:
        data = bootstrap()
        regime = (data.get("action") or {}).get("playbook", {}).get("regime") or {}
        state = str(regime.get("state") or "")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503,
                            detail=f"快照不可用，无法推荐：{exc}") from exc
    rec = adv.recommend(state)
    cur = adv.current()
    return {
        "ok": True,
        "regime_state": state,
        "regime_label": (regime.get("label") or ""),
        "recommended": rec.to_dict(),
        "current": cur.to_dict(),
        "same": rec.id == cur.id,
    }


@router.post("/mount")
def mount(body: MountBody) -> dict:
    """挂载顾问（主 Agent 改造副 Agent 的动作，需写原因）。"""
    try:
        a = adv.mount(body.advisor_id, reason=body.reason, by="human")
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "advisor": a.to_dict(), **adv.resolve()}


@router.post("/unmount")
def unmount() -> dict:
    """卸载顾问，回到默认配置。"""
    adv.unmount(reason="用户卸载")
    return {"ok": True, **adv.resolve()}


@router.get("/history")
def advisor_history(limit: int = 100) -> dict:
    """挂载史（含原因）。"""
    items = adv.history(limit=limit)
    for i, it in enumerate(items):
        it["index"] = i
    return {"ok": True, "n": len(items), "items": items}