"""运行时自动落库状态 / 手动触发（空库首启与收盘后增量）。"""

from __future__ import annotations

from fastapi import APIRouter

from kagent.data import api as data_api

router = APIRouter(prefix="/api/v2/ingest", tags=["ingest"])


@router.get("/status")
def ingest_status() -> dict:
    """自动落库当前状态：空库等待、拉取进度、成功/错误与 asOf。"""
    return {**data_api.auto_ingest_status(), "opentdxd": data_api.opentdxd_status()}


@router.post("/run")
def ingest_run() -> dict:
    """立即重试一次最近已收盘交易日的落库（后台线程，不阻塞请求）。"""
    return data_api.trigger_auto_ingest()
