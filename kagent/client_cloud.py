"""桌面客户端的 Sub2API 直连会话（机器码 Bearer，无激活交换）。

新边界：

- **Sub2API**：用户系统 / LLM 分发 / 账户余额。Kagent 客户端不再调
  ``/cloud/v1/activate``，也不保存由它换来的会话 token。
- **桌面客户端**：把硬件机器码直接当 API Key（``Authorization: Bearer KAG-...``）
  调 Sub2API 的 ``/v1/*``；Sub2API 第一次见到合法机器码会自动建一个 0 元账户。
- **模型**：客户端不获取、不配置 model。``llm_model`` 写一个内部占位符；
  Sub2API 对机器账户请求统一用服务端 ``kagent_machine.model`` 覆盖。
- 客户端的「更多 → 账户与充值」仍打同源 ``/cloud/v1/*``；本地透视桥把它们
  映射到 Sub2API 的 ``/v1/usage`` 等待认证接口（余额以美元计）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

LOGGER = logging.getLogger("kagent.client_cloud")

_SESSION: "CloudSession | None" = None

# 占位符：OpenAICompatibleProvider 必须带一个 model 字段，但 Sub2API 会对机器
# 账户请求统一覆盖为服务端配置的模型，客户端永远不用配置真实模型名。
KAGENT_SERVER_MODEL_SENTINEL = "kagent-auto"
_MACHINE_CODE_RE = re.compile(r"^KAG(?:-[0-9A-F]{4}){4}$")


@dataclass
class CloudSession:
    gateway_url: str
    machine_code: str

    @property
    def token(self) -> str:
        """兼容旧调用方：机器码本身就是 API Key。"""
        return self.machine_code


def get_session() -> CloudSession | None:
    return _SESSION


def set_session(session: CloudSession | None) -> None:
    global _SESSION
    _SESSION = session


def begin_session(gateway_url: str, machine_code: str) -> CloudSession:
    """初始化 Sub2API 直连会话：不发任何激活/交换请求。"""
    base = str(gateway_url or "").strip().rstrip("/")
    code = str(machine_code or "").strip().upper()
    if not base:
        raise ValueError("缺少 Sub2API 地址")
    if not _MACHINE_CODE_RE.fullmatch(code):
        raise ValueError("机器码格式不正确")
    session = CloudSession(gateway_url=base, machine_code=code)
    set_session(session)
    return session


def apply_session_llm_settings(session: CloudSession) -> None:
    """把本地 agent 的 LLM 出口指向 Sub2API 的 OpenAI 兼容 API。

    - ``base_url = <sub2api>/v1``、``api_key = 机器码``（Bearer）
    - ``model = KAGENT_SERVER_MODEL_SENTINEL``（仅占位；后端直接分配模型）
    - 清空旧 Kagent 云网关的 ``llm_gateway_url/token``，避免遗留代码再打
      ``/api/stream``。
    """
    from kagent.llm import settings_store

    payload = {
        "provider": "openai",
        "base_url": f"{session.gateway_url.rstrip('/')}/v1",
        "api_key": session.machine_code,
        "model": KAGENT_SERVER_MODEL_SENTINEL,
    }
    try:
        settings_store.apply_payload(payload)
        # apply_payload 的 gateway_url 字段会沿用旧值（"" 视为保持原值），这里显式清空。
        override = settings_store.load_override()
        override["llm_gateway_url"] = ""
        override["llm_gateway_auth_token"] = ""
        settings_store.save_override(override)
    except Exception:
        LOGGER.exception("无法把本地 LLM 配置指向 Sub2API")
        raise


def install_client_cloud_bridge(app) -> None:
    """把本地同源 ``/cloud/v1/*`` 账户接口映射到 Sub2API。

    前端 ``cloud.ts`` 仍从这些同源路径拿余额/用量；桥内部用
    ``Authorization: Bearer <机器码>`` 调 Sub2API 的标准 endpoints，不再需要
    HttpOnly cookie 或激活 token。必须在 SPA 回退路由之前注册（由
    ``create_app(client_cloud=True)`` 负责）。
    """
    import httpx

    router = APIRouter(tags=["client-cloud-bridge"])

    def _session_or_503():
        sess = get_session()
        if sess is None:
            return None, JSONResponse(status_code=503, content={"detail": "机器码会话不存在"})
        return sess, None

    async def _usage_response(sess: CloudSession):
        url = f"{sess.gateway_url.rstrip('/')}/v1/usage"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                return await client.get(
                    url, headers={"Authorization": f"Bearer {sess.machine_code}"}
                )
        except httpx.HTTPError as exc:
            LOGGER.warning("sub2api /v1/usage 不可达: %s", exc)
            return None

    @router.get("/cloud/v1/me")
    async def cloud_me() -> Response:
        sess, error = _session_or_503()
        if error:
            return error
        resp = await _usage_response(sess)
        if resp is None:
            return JSONResponse(status_code=502, content={"detail": "无法连接 Sub2API 账户服务"})
        if resp.status_code == 200:
            try:
                doc = resp.json()
            except ValueError:
                return JSONResponse(status_code=502, content={"detail": "Sub2API usage 返回非 JSON"})
            usage = doc.get("usage") if isinstance(doc, dict) else None
            total = usage.get("total") if isinstance(usage, dict) else None
            balance = doc.get("balance") if isinstance(doc, dict) else None
            if balance is None and isinstance(doc, dict):
                balance = doc.get("remaining")
            return JSONResponse({
                "ok": True,
                "machine_code": sess.machine_code,
                "balance_usd": float(balance or 0),
                "used_tokens": int((total or {}).get("total_tokens") or 0),
                "mode": doc.get("mode", ""),
                "unit": doc.get("unit", "USD"),
            })
        # 透传 Sub2API 的错误体/状态，客户端能显示明确原因（如 401）。
        media_type = resp.headers.get("content-type")
        return Response(content=resp.content, status_code=resp.status_code, media_type=media_type)

    @router.get("/cloud/v1/usage")
    async def cloud_usage(limit: int = 20) -> dict:
        # Sub2API 的 /v1/usage 只有聚合统计，没有逐条 usage_events。前端目前只展示
        # 总余额/累计 tokens；为空列表即可（不会 404）。
        _ = limit
        return {"items": []}

    @router.post("/cloud/v1/redeem")
    async def cloud_redeem(request: Request) -> Response:
        sess, error = _session_or_503()
        if error:
            return error
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "请输入兑换码"})
        code = str((payload or {}).get("code") or "").strip()
        if not code:
            return JSONResponse(status_code=400, content={"detail": "请输入兑换码"})
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{sess.gateway_url.rstrip('/')}/v1/kagent/redeem",
                    headers={"Authorization": f"Bearer {sess.machine_code}"},
                    json={"code": code},
                )
        except httpx.HTTPError as exc:
            LOGGER.warning("sub2api /v1/kagent/redeem 不可达: %s", exc)
            return JSONResponse(status_code=502, content={"detail": "无法连接 Sub2API 兑换服务"})
        try:
            body = resp.json()
        except ValueError:
            return JSONResponse(status_code=502, content={"detail": "Sub2API 兑换返回非 JSON"})
        if resp.status_code != 200 or (isinstance(body, dict) and body.get("code") not in (0, None)):
            message = ""
            if isinstance(body, dict):
                message = str(body.get("message") or body.get("detail") or "")
            return JSONResponse(
                status_code=resp.status_code if resp.status_code >= 400 else 400,
                content={"detail": message or "兑换失败"},
            )
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            data = {}
        return JSONResponse({
            "ok": True,
            "type": str(data.get("type") or ""),
            "value": float(data.get("value") or 0),
            "message": str((body.get("message") if isinstance(body, dict) else "") or ""),
        })

    app.include_router(router)


__all__ = [
    "CloudSession",
    "KAGENT_SERVER_MODEL_SENTINEL",
    "apply_session_llm_settings",
    "begin_session",
    "get_session",
    "install_client_cloud_bridge",
    "set_session",
]
