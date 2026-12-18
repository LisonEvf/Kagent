"""云端网关的机器码 / 充值 / 用量 API（挂载前缀 ``/cloud/v1``）。

鉴权在 :mod:`kagent.cloud.middleware`：除 ``activate`` / ``pricing`` / ``admin/*``
以外的 ``/cloud/v1/*``、``/api/*``、``/sse`` 都必须带机器会话 cookie（或 Bearer）。
管理员接口用 ``X-Kagent-Admin-Key``，其值来自 ``KAGENT_CLOUD_ADMIN_KEY``。
"""

from __future__ import annotations

import hmac
import logging
import os
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from kagent.machine_code import is_valid_machine_code, normalize_machine_code

from . import metrics as cloud_metrics
from .auth import COOKIE_NAME, SESSION_TTL_S, bearer_from_header, sign_session
from .store import CloudError

router = APIRouter(prefix="/cloud/v1", tags=["cloud"])
LOGGER = logging.getLogger("kagent.cloud.api")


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


class AdminLlmConcurrencyBody(BaseModel):
    max_concurrency: int = Field(ge=0, le=1000)


class AdminLlmConfigBody(BaseModel):
    provider: str = ""
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    clear_api_key: bool = False
    gateway_url: str = ""
    gateway_token: str = ""


class AdminLlmSourceBody(BaseModel):
    """管理台一条上游 LLM 来源。空 api_key/gateway_token 在编辑时表示保持旧值。"""

    name: str = Field(default="", max_length=80)
    provider: str = Field(default="openai", max_length=20)
    base_url: str = Field(default="", max_length=500)
    api_key: str = Field(default="", max_length=5000)
    clear_api_key: bool = False
    model: str = Field(default="", max_length=160)
    gateway_url: str = Field(default="", max_length=500)
    gateway_token: str = Field(default="", max_length=5000)
    clear_gateway_token: bool = False
    timeout_s: float | None = None
    enabled: bool = True
    priority: int | None = None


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
    # 客户端只凭机器码换 token；模型/上游由云端多源路由决定，客户端不配置。
    llm_model, llm_provider = "", ""
    try:
        from . import cliproxy

        if cliproxy.is_enabled():
            llm_model = cliproxy.resolve_model()
            llm_provider = "cliproxy"
        else:
            rows = store.list_llm_sources()
            if rows:
                enabled = [r for r in rows if int(r.get("enabled") or 0)]
                if enabled:
                    llm_model = str(enabled[0].get("model") or "")
                llm_provider = "relay"
            else:
                # 尚未建 sources 表数据：兼容旧单源配置。
                from kagent.llm import settings_store

                _llm = settings_store.effective()
                llm_model = str(getattr(_llm, "llm_model", "") or "")
                llm_provider = str(getattr(_llm, "llm_provider", "") or "")
    except Exception:  # noqa: BLE001
        llm_model, llm_provider = "", ""

    # token 同时放 JSON 里，方便非浏览器客户端 / 测试带 Authorization: Bearer。
    return {
        "ok": True,
        "machine_code": mc,
        "token": token,
        "balance_tokens": int(row["balance_tokens"]),
        "used_tokens": int(row["used_tokens"]),
        "llm_model": llm_model,
        "llm_provider": llm_provider,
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


@router.get("/admin/overview")
def admin_overview(request: Request) -> dict:
    """管理台总览：连接数 / 请求 / 系统负载 / 上游 LLM 负载 / 时间序列。"""
    _require_admin(request)
    store = _store(request)
    m = cloud_metrics.get_metrics()
    snap = m.snapshot()

    # 这个 overview 请求本身也在途（MetricsMiddleware 已 +1）；别让管理台「空闲也显示 1」。
    snap["connections"]["active_requests"] = max(0, int(snap["connections"]["active_requests"]) - 1)
    snap["requests"]["active"] = max(0, int(snap["requests"]["active"]) - 1)
    admin_active = snap["requests"]["by_category"]["admin"]["active"]
    snap["requests"]["by_category"]["admin"]["active"] = max(0, admin_active - 1)

    try:
        limit = max(0, int(store.get_meta("llm_max_concurrency") or 0))
    except (TypeError, ValueError):
        limit = 0
    snap["llm"]["max_concurrency"] = limit
    try:
        from .llm_sources import public_source

        snap["llm"]["sources"] = [public_source(r) for r in store.list_llm_sources()]
        snap["llm"]["routing"] = "priority_failover"
        from . import cliproxy

        snap["llm"]["relay_mode"] = "cliproxy" if cliproxy.is_enabled() else "native"
        snap["llm"]["cliproxy"] = cliproxy.public_info()
    except Exception:  # noqa: BLE001 - overview 不因源列表异常而整体失败
        LOGGER.exception("admin overview: read llm sources failed")
        snap["llm"]["sources"] = []
        snap["llm"]["relay_mode"] = "native"
        snap["llm"]["cliproxy"] = {"enabled": False}
    try:
        from . import opentdx_proxy

        snap["opentdx"] = opentdx_proxy.public_info()
    except Exception:  # noqa: BLE001
        snap["opentdx"] = {"enabled": False}
    snap["summary"] = store.stats_summary()
    snap["server"] = cloud_metrics.runtime_info(m.started_at)
    try:
        from importlib.metadata import version as _pkg_version

        snap["server"]["version"] = _pkg_version("kagent")
    except Exception:  # noqa: BLE001
        snap["server"]["version"] = "0.1.0"
    try:
        from kagent.llm import settings_store

        upstream = settings_store.public_config()
        # 管理台只需要配置摘要，不必暴露服务器上的文件路径
        upstream.pop("settings_path", None)
        snap["upstream"] = upstream
    except Exception:  # noqa: BLE001
        LOGGER.exception("admin overview: read llm settings failed")
        snap["upstream"] = {}
    snap["ok"] = True
    return snap


@router.post("/admin/llm/concurrency")
def admin_llm_concurrency(body: AdminLlmConcurrencyBody, request: Request) -> dict:
    """设置云网关同时允许的上游 LLM 请求数；0 = 不限。"""
    _require_admin(request)
    _store(request).set_meta("llm_max_concurrency", str(int(body.max_concurrency)))
    return {"ok": True, "max_concurrency": int(body.max_concurrency)}


@router.put("/admin/llm/config")
def admin_llm_config(body: AdminLlmConfigBody, request: Request) -> dict:
    """管理台修改上游 LLM 配置（复用工作台的 llm settings 落盘 + 热切换）。"""
    _require_admin(request)
    from kagent.llm import settings_store

    try:
        merged = settings_store.apply_payload(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        from kagent.live.api_llm import _reset_llm_runtime

        _reset_llm_runtime()
    except Exception:  # noqa: BLE001 - 热切换失败仍已落盘，下次重启生效
        LOGGER.exception("admin llm config saved but hot reset failed")
    return {
        "ok": True,
        "config": settings_store.public_config(),
        "effective": {k: merged.get(k) for k in ("llm_provider", "llm_base_url", "llm_model")},
    }


@router.get("/admin/llm/sources")
def admin_llm_sources(request: Request) -> dict:
    """多源上游 LLM 列表（按 priority 升序；key 已掩码）。"""
    _require_admin(request)
    from .llm_sources import public_source

    store = _store(request)
    return {
        "ok": True,
        "routing": "priority_failover",
        "sources": [public_source(r) for r in store.list_llm_sources()],
    }


@router.post("/admin/llm/sources")
def admin_llm_source_create(body: AdminLlmSourceBody, request: Request) -> dict:
    """添加一条上游 LLM 来源。"""
    _require_admin(request)
    from .llm_sources import normalize_source_payload, public_source

    store = _store(request)
    payload = body.model_dump()
    if body.priority is None:
        existing = store.list_llm_sources()
        payload["priority"] = (max((int(r.get("priority") or 0) for r in existing), default=0) + 10)
    try:
        fields = normalize_source_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if any(str(r.get("name") or "").strip().lower() == fields["name"].lower()
           for r in store.list_llm_sources()):
        raise HTTPException(status_code=400, detail="已有同名上游来源")
    row = store.create_llm_source(**fields)
    return {"ok": True, "source": public_source(row)}


@router.put("/admin/llm/sources/{source_id}")
def admin_llm_source_update(source_id: int, body: AdminLlmSourceBody, request: Request) -> dict:
    """编辑上游来源；空 api_key / gateway_token 表示保持原值。"""
    _require_admin(request)
    from .llm_sources import normalize_source_payload, public_source

    store = _store(request)
    existing = store.get_llm_source(source_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="上游 LLM 来源不存在")
    try:
        fields = normalize_source_payload(body.model_dump(), existing=existing)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for r in store.list_llm_sources():
        if int(r.get("id") or 0) != source_id and (
            str(r.get("name") or "").strip().lower() == fields["name"].lower()
        ):
            raise HTTPException(status_code=400, detail="已有同名上游来源")
    row = store.update_llm_source(source_id, **fields)
    if row is None:
        raise HTTPException(status_code=404, detail="上游 LLM 来源不存在")
    return {"ok": True, "source": public_source(row)}


@router.delete("/admin/llm/sources/{source_id}")
def admin_llm_source_delete(source_id: int, request: Request) -> dict:
    _require_admin(request)
    store = _store(request)
    if not store.delete_llm_source(source_id):
        raise HTTPException(status_code=404, detail="上游 LLM 来源不存在")
    return {"ok": True, "deleted": source_id}


# ------------------------------------------------- CLIProxyAPI 上游管理（v8 management）
#
# 这些接口不落 Kagent 的 llm_sources 表：每次读/写都直接走 CLIProxyAPI 的
# /v8/management。因此“直接在 CLIProxyAPI 改”（config.yaml / management.html）
# 也立刻反映在这里；两条路径共享同一份 source of truth。


def _cliproxy_http_error(exc: Exception) -> HTTPException:
    from .cliproxy_admin import ManagementError

    if isinstance(exc, ManagementError):
        return HTTPException(status_code=exc.status_code, detail=str(exc))
    return HTTPException(status_code=502, detail=f"CLIProxyAPI 管理失败：{exc}")


@router.get("/admin/cliproxy/upstreams")
def admin_cliproxy_upstreams(request: Request) -> dict:
    """CLIProxyAPI api-keys.openai-compatibility 列表（key 掩码；不回传明文）。"""
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.list_upstreams()
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.get("/admin/cliproxy/upstreams/export")
def admin_cliproxy_export(request: Request, include_secrets: bool = False) -> dict:
    """导出 CLIProxyAPI 的 openai-compatibility 列表，可重新导入。"""
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.export_upstreams(include_secrets=include_secrets)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.post("/admin/cliproxy/upstreams/import")
def admin_cliproxy_import(
    request: Request, body: Any = Body(...), mode: str = Query(default="merge")
) -> dict:
    """导入导出文件（或裸数组）；mode=merge 按 name 覆盖，replace 全量替换。"""
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.import_upstreams(body, mode=mode)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.get("/admin/cliproxy/upstreams/{index}")
def admin_cliproxy_upstream_detail(index: int, request: Request) -> dict:
    """取单个原始条目（含 key，供管理台编辑用；要求管理员密钥）。"""
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.get_upstream(index)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.post("/admin/cliproxy/upstreams")
def admin_cliproxy_upstream_add(request: Request, body: Any = Body(...)) -> dict:
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.add_upstream(body)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.put("/admin/cliproxy/upstreams/{index}")
def admin_cliproxy_upstream_update(index: int, request: Request, body: Any = Body(...)) -> dict:
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.update_upstream(index, body)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.delete("/admin/cliproxy/upstreams/{index}")
def admin_cliproxy_upstream_delete(index: int, request: Request) -> dict:
    _require_admin(request)
    from . import cliproxy_admin

    try:
        return cliproxy_admin.delete_upstream(index)
    except Exception as exc:  # noqa: BLE001
        raise _cliproxy_http_error(exc) from exc


@router.get("/admin/ledger")
def admin_ledger(
    request: Request,
    machine_code: str = "",
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """充值 / 消费流水。``machine_code`` 留空 = 所有机器最近 N 条。"""
    _require_admin(request)
    mc: str | None = None
    if machine_code.strip():
        mc = _validated_machine_code(machine_code)
    return {"ok": True, "items": _store(request).all_ledger(mc, limit)}


__all__ = ["router"]
