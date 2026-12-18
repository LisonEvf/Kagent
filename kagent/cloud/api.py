"""云端网关的机器码 / 充值 / 用量 API（挂载前缀 ``/cloud/v1``）。

鉴权在 :mod:`kagent.cloud.middleware`：除 ``activate`` / ``pricing`` / ``admin/*``
以外的 ``/cloud/v1/*``、``/api/*``、``/sse`` 都必须带机器会话 cookie（或 Bearer）。
管理员接口用 ``X-Kagent-Admin-Key``，其值来自 ``KAGENT_CLOUD_ADMIN_KEY``。
"""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from kagent.machine_code import is_valid_machine_code, normalize_machine_code

from .auth import COOKIE_NAME, SESSION_TTL_S, bearer_from_header, sign_session
from .store import CloudError

router = APIRouter(prefix="/cloud/v1", tags=["cloud"])


class ActivateBody(BaseModel):
    machine_code: str = Field(max_length=64)
    hostname: str = Field(default="", max_length=120)
    app_version: str = Field(default="", max_length=64)


class RedeemBody(BaseModel):
    code: str = Field(max_length=64)


class AdminRechargeBody(BaseModel):
    machine_code: str = Field(max_length=64)
    tokens: int = Field(gt=0, le=10**12)
    note: str = Field(default="", max_length=500)


class AdminCodesBody(BaseModel):
    tokens: int = Field(gt=0, le=10**12)
    count: int = Field(default=1, ge=1, le=200)


def _store(request: Request):
    return request.app.state.cloud_store


def _validated_machine_code(raw: str) -> str:
    mc = normalize_machine_code(raw)
    if not is_valid_machine_code(mc):
        raise HTTPException(
            status_code=400,
            detail="机器码格式不正确（应为 KAG-XXXX-XXXX-XXXX-XXXX）",
        )
    return mc


def _require_admin(request: Request) -> None:
    expected = os.environ.get("KAGENT_CLOUD_ADMIN_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="云端未配置 KAGENT_CLOUD_ADMIN_KEY，管理员接口已禁用",
        )
    supplied = (
        request.headers.get("x-kagent-admin-key")
        or bearer_from_header(request.headers.get("authorization"))
        or ""
    )
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=403, detail="管理员密钥不正确")


def _cloud_error(exc: CloudError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


# ------------------------------------------------------------------ 激活 / 概况


@router.post("/activate")
def activate(body: ActivateBody, request: Request, response: Response) -> dict:
    """桌面壳带机器码激活：首次自动建账户，下发 HttpOnly 会话 cookie。"""
    store = _store(request)
    mc = _validated_machine_code(body.machine_code)
    row = store.ensure_machine(
        mc, hostname=body.hostname.strip(), app_version=body.app_version.strip()
    )
    secret = request.app.state.cloud_secret
    token = sign_session(mc, secret)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_S,
        httponly=True,
        samesite="lax",
        path="/",
        secure=request.url.scheme == "https",
    )
    # token 同时放 JSON 里，方便非浏览器客户端 / 测试带 Authorization: Bearer。
    return {
        "ok": True,
        "machine_code": mc,
        "token": token,
        "balance_tokens": int(row["balance_tokens"]),
        "used_tokens": int(row["used_tokens"]),
    }


@router.get("/pricing")
def pricing() -> dict:
    return {
        "ok": True,
        "unit": "token",
        "llm_charge": "prompt_tokens + completion_tokens（以服务商 usage 为准）",
        "note": "余额不足时拒绝 LLM 调用；行情与其他规则能力不扣 Token。",
    }


@router.get("/me")
def me(request: Request) -> dict:
    mc = getattr(request.state, "cloud_machine", "")
    row = _store(request).get_machine(mc)
    if row is None:
        raise HTTPException(status_code=401, detail="机器码未激活")
    return {"ok": True, **row}


@router.post("/redeem")
def redeem(body: RedeemBody, request: Request) -> dict:
    mc = getattr(request.state, "cloud_machine", "")
    try:
        result = _store(request).redeem(mc, body.code)
    except CloudError as exc:
        raise _cloud_error(exc) from exc
    row = _store(request).get_machine(mc) or {}
    return {"ok": True, **result, "used_tokens": int(row.get("used_tokens") or 0)}


@router.get("/usage")
def usage(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    mc = getattr(request.state, "cloud_machine", "")
    store = _store(request)
    row = store.get_machine(mc)
    if row is None:
        raise HTTPException(status_code=401, detail="机器码未激活")
    return {
        "ok": True,
        "machine_code": mc,
        "balance_tokens": int(row["balance_tokens"]),
        "used_tokens": int(row["used_tokens"]),
        "items": store.usage(mc, limit),
    }


@router.get("/ledger")
def ledger(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    mc = getattr(request.state, "cloud_machine", "")
    return {"ok": True, "items": _store(request).ledger(mc, limit)}


# ------------------------------------------------------------------ 管理员


@router.post("/admin/recharge")
def admin_recharge(body: AdminRechargeBody, request: Request) -> dict:
    """按机器码直接加 Token 余额（先建账户，用户之后激活也能看到）。"""
    _require_admin(request)
    store = _store(request)
    mc = _validated_machine_code(body.machine_code)
    store.ensure_machine(mc)
    row = store.add_credits(
        mc, body.tokens, kind="admin_topup", note=body.note or "管理员按机器码加额"
    )
    return {"ok": True, "machine": row}


@router.post("/admin/codes")
def admin_create_codes(body: AdminCodesBody, request: Request) -> dict:
    """批量生成充值码（一次性使用）。"""
    _require_admin(request)
    try:
        codes = _store(request).create_redeem_codes(body.tokens, body.count)
    except CloudError as exc:
        raise _cloud_error(exc) from exc
    return {"ok": True, "codes": codes}


@router.get("/admin/machines")
def admin_machines(request: Request) -> dict:
    _require_admin(request)
    return {"ok": True, "machines": _store(request).list_machines()}


@router.get("/admin/codes")
def admin_list_codes(request: Request) -> dict:
    _require_admin(request)
    return {"ok": True, "codes": _store(request).list_redeem_codes()}


__all__ = ["router"]
