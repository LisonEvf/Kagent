"""桌面客户端的云端会话（本地 agent  ↔ 云端网关）。

第二轮拆分后的边界：

- **云网关**：公共行情 API（``/api/market/...``）、LLM 转发
  （``/api/llm/v1/...``）和机器计费控制面（``/cloud/v1/*``）。没有
  holdings / watchlist / action / review 等个人状态接口。
- **桌面客户端**：完整 agent 在本进程内运行，个人状态写本地
  ``data_root()``；启动时向云网关 ``/cloud/v1/activate`` 拿机器会话 token，
  把本地 ``OpenAICompatibleProvider`` 的 base_url 指向云网关
  ``/api/llm/v1``、api_key 指向该 token。
- 客户端的「更多 → 账户与充值」原本打同源 ``/cloud/v1/*``；本地后端在
  ``create_app(client_cloud=True)`` 时安装本模块的透视桥，把
  ``/cloud/v1/*`` 请求带 Bearer token 转发到云网关，前端无需改动。

本模块只负责会话 / 转发；真正的 LLM 计费在云端 ``llm_proxy`` + ``metering``。
"""

from __future__ import annotations

import logging
import socket
from dataclasses import dataclass

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

LOGGER = logging.getLogger("kagent.client_cloud")

_SESSION: "CloudSession | None" = None


@dataclass
class CloudSession:
    gateway_url: str
    machine_code: str
    token: str
    llm_model: str = ""
    llm_provider: str = ""
    balance_tokens: int = 0
    used_tokens: int = 0


def get_session() -> CloudSession | None:
    return _SESSION


def set_session(session: CloudSession | None) -> None:
    global _SESSION
    _SESSION = session


def activate_session(
    gateway_url: str,
    machine_code: str,
    *,
    app_version: str = "",
    timeout: float = 20.0,
) -> CloudSession:
    """调用云网关 ``/cloud/v1/activate``，拿到机器会话 token（含 LLM model 提示）。

    失败抛 RuntimeError（调用方 = 桌面启动流程负责提示）；不打印 token。
    """
    import httpx

    base = str(gateway_url).rstrip("/")
    try:
        resp = httpx.post(
            f"{base}/cloud/v1/activate",
            json={
                "machine_code": machine_code,
                "hostname": socket.gethostname(),
                "app_version": str(app_version or "")[:64],
            },
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"云端网关不可达：{exc}") from exc
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or resp.text[:200]
        except Exception:  # noqa: BLE001
            detail = resp.text[:200]
        raise RuntimeError(f"云端激活失败（HTTP {resp.status_code}）：{detail}")
    try:
        doc = resp.json()
        token = str(doc.get("token") or "")
    except ValueError as exc:
        raise RuntimeError("云端激活返回非 JSON") from exc
    if not token:
        raise RuntimeError("云端激活没有返回会话 token")
    session = CloudSession(
        gateway_url=base,
        machine_code=str(doc.get("machine_code") or machine_code),
        token=token,
        llm_model=str(doc.get("llm_model") or ""),
        llm_provider=str(doc.get("llm_provider") or ""),
        balance_tokens=int(doc.get("balance_tokens") or 0),
        used_tokens=int(doc.get("used_tokens") or 0),
    )
    set_session(session)
    return session


def apply_session_llm_settings(session: CloudSession) -> None:
    """把本地 agent 的 LLM 出口指向云网关的转发 API。

    客户端不持有上游 key：api_key 是机器会话 token，base_url 是
    ``<gateway>/api/llm/v1``。写进 runtime override（和 UI「模型接入」同一个
    存储），热切换时走 ``settings_store.effective()`` 即可。
    """
    from kagent.llm import settings_store

    payload = {
        "provider": "openai",
        # OpenAICompatibleProvider 会自己补 /chat/completions 与 /models。
        "base_url": f"{session.gateway_url.rstrip('/')}/api/llm/v1",
        "model": session.llm_model or "deepseek-chat",
        "api_key": session.token,
        "clear_api_key": False,
        # 旧 LLMClient / StreamProxyClient（pi-ai 契约）也走同一云网关：/api/stream。
        "gateway_url": session.gateway_url.rstrip("/"),
        "gateway_token": session.token,
    }
    try:
        settings_store.apply_payload(payload)
    except Exception:
        LOGGER.exception("无法把本地 LLM 配置指向云端转发（继续启动，调用会报错）")
        raise


def install_client_cloud_bridge(app) -> None:
    """把客户端的 ``/cloud/v1/*`` 透传到云网关（本地 agent 的账户 / 充值 UI 用）。

    必须在 SPA 回退路由之前调用（由 ``create_app(client_cloud=True)`` 负责）。
    """
    import httpx

    router = APIRouter(tags=["client-cloud-bridge"])

    @router.api_route("/cloud/v1/{subpath:path}", methods=["GET", "POST"])
    async def client_cloud_bridge(subpath: str, request: Request) -> Response:
        sess = get_session()
        if sess is None:
            return JSONResponse(status_code=503, content={"detail": "云端会话尚未激活"})
        url = f"{sess.gateway_url.rstrip('/')}/cloud/v1/{subpath}"
        headers = {"Authorization": f"Bearer {sess.token}"}
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        body = await request.body() if request.method != "GET" else None
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                r = await client.request(
                    request.method,
                    url,
                    headers=headers,
                    content=body,
                    params=list(request.query_params.multi_items()),
                )
        except httpx.HTTPError as exc:
            return JSONResponse(status_code=502, content={"detail": f"云端网关不可达：{exc}"})
        if subpath == "activate" and r.status_code == 200:
            try:
                tok = str(r.json().get("token") or "")
                if tok:
                    sess.token = tok
            except Exception:  # noqa: BLE001
                pass
        media_type = r.headers.get("content-type")
        return Response(content=r.content, status_code=r.status_code, media_type=media_type)

    app.include_router(router)


__all__ = [
    "CloudSession",
    "activate_session",
    "apply_session_llm_settings",
    "get_session",
    "install_client_cloud_bridge",
    "set_session",
]
