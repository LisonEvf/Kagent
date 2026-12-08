"""历史复盘 API：复核历史档案 + 今日对比 + 变化分析。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from kagent.live import review_source

router = APIRouter(prefix="/api/v2/review", tags=["review"])


@router.get("")
def review() -> dict:
    """完整复盘：历史复核 + 今日相对可比基线的变化 + 可操作结论。

    ``audit`` 段先告诉你历史可信到什么程度（哪天不可信、为什么），
    再看 ``comparison``——**历史不可信时对比结论必须打折**，这一点在
    ``comparison.insights`` 末尾会显式提示。
    """
    try:
        from kagent.live.api import bootstrap

        data = bootstrap()
    except Exception:  # noqa: BLE001 - 快照不可用时仍可只看历史复核
        return {"ok": True, "history_only": True, **review_source.build()}
    try:
        snap = review_source_snapshot(data)
        cards = data.get("judgements") or []
        regime = str(((data.get("action") or {}).get("playbook") or {})
                     .get("regime", {}).get("state") or "")
        return {"ok": True, **review_source.build(snap, cards, regime)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"复盘计算失败：{exc}") from exc


def review_source_snapshot(data: dict) -> dict:
    """把 bootstrap 响应还原成 review_source 需要的快照结构。"""
    market = data.get("market") or {}
    meta = data.get("meta") or {}
    return {
        "as_of": meta.get("trade_date") or market.get("date") or "",
        "breadth": market.get("breadth") or {},
        "liquidity": market.get("liquidity") or {},
        "structure": market.get("structure") or {},
        "theme_lines": market.get("theme_lines") or {},
    }


@router.get("/audit")
def review_audit_only() -> dict:
    """只看历史档案的复核结果（不依赖今日快照）。"""
    return {"ok": True, **review_source.build()["audit"]}