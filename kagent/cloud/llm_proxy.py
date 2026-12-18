"""云端 LLM 转发 API（OpenAI 兼容；客户端 agent 的唯一模型出口）。

桌面客户端不再持有上游 LLM API key：它把 prompt 发到这里的
``/api/llm/v1/chat/completions``，由服务器按 ``settings_store`` 当前配置
（管理台「配置上游」）选 provider / key / model 并转发。鉴权沿用机器会话
cookie 或 ``Authorization: Bearer <activation token>``；Token 计费与并发上限
直接通过 ``build_provider`` 返回的 :class:`MeteredProvider` 完成。

只做「转发」：prompt / messages 来自客户端，prompt 生成、判断、记忆等 agent
逻辑仍在客户端；这里不落任何业务状态。
"""

from __future__ import annotations

import json
import time
import uuid

from fastapi import APIRouter, Body, HTTPException, Response
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/llm/v1", tags=["cloud-llm-proxy"])
# 兼容旧 ``LLMClient`` / ``StreamProxyClient`` 的 pi-ai SSE 契约（同样是 LLM 转发）。
legacy_router = APIRouter(tags=["cloud-llm-proxy"])


def _proxy_error_status(exc: Exception) -> int:
    text = str(exc)
    if "余额不足" in text:
        return 402
    if "并发已达上限" in text:
        return 429
    return 502


def _provider_or_502():
    """按服务器当前上游配置构建 provider（在请求上下文内会被 MeteredProvider 包住）。"""
    from kagent.llm import settings_store
    from kagent.llm.providers import build_provider

    return build_provider(settings_store.effective())


@router.post("/chat/completions")
def chat_completions(body: dict = Body(...)) -> dict:
    """OpenAI 兼容的 chat/completions 转发。

    收的字段和客户端 ``OpenAICompatibleProvider.complete`` 发出的一致：
    messages / model / temperature / max_tokens / tools / tool_choice /
    response_format。服务器用自己配置的上游模型（请求里的 model 只作回退）。
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise HTTPException(status_code=400, detail="messages 不能为空")

    from kagent.llm.providers import ProviderError

    try:
        provider = _provider_or_502()
        kwargs: dict = {
            "temperature": float(body.get("temperature", 0.2) or 0.2),
            "max_tokens": int(body.get("max_tokens", 900) or 900),
            "json_mode": bool(body.get("response_format")),
        }
        # 只有 OpenAI 兼容 provider 接受 tools；gateway 不认识这两个关键字。
        # model 也不由客户端指定：始终用服务器管理台配置的上游模型。
        if getattr(provider, "name", "") == "openai" and body.get("tools"):
            kwargs["tools"] = body.get("tools")
            kwargs["tool_choice"] = body.get("tool_choice")
        result = provider.complete(messages, **kwargs)
    except ProviderError as exc:
        raise HTTPException(
            status_code=_proxy_error_status(exc),
            detail=f"上游 LLM 转发失败：{exc}",
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"上游 LLM 转发失败（{type(exc).__name__}）：{exc}"
        ) from exc

    message: dict = {"role": "assistant", "content": result.text or ""}
    if getattr(result, "reasoning_text", ""):
        message["reasoning_content"] = result.reasoning_text
    if getattr(result, "tool_calls", None):
        tcs = []
        for tc in result.tool_calls or []:
            args = tc.get("raw_arguments")
            if not args:
                args = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
            tcs.append({
                "id": str(tc.get("id") or ""),
                "type": "function",
                "function": {
                    "name": str(tc.get("name") or ""),
                    "arguments": args,
                },
            })
        message["tool_calls"] = tcs

    prompt_tokens = int(getattr(result, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(result, "completion_tokens", 0) or 0)
    return {
        "id": f"chatcmpl-cloud-{uuid.uuid4().hex[:20]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": result.model or body.get("model") or "",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": result.finish_reason or "stop",
        }],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


@router.get("/models")
def list_models() -> dict:
    """给客户端的「拉模型列表」用：直接列服务器上游模型的 id。"""
    from kagent.llm.providers import ProviderError
    from kagent.llm import settings_store

    try:
        provider = _provider_or_502()
        eff = settings_store.effective()
        names = {getattr(provider, "name", ""), getattr(eff, "llm_provider", "")}
        if names == {"offline"}:
            return {"object": "list", "data": []}
        models = provider.list_models()
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502,
            detail=f"读取上游模型列表失败（{type(exc).__name__}）：{exc}",
        ) from exc
    return {
        "object": "list",
        "data": [
            {"id": str(m.get("id") or m.get("name") or ""),
             "object": "model",
             "owned_by": str(m.get("owned_by") or "")}
            for m in (models or []) if (m.get("id") or m.get("name"))
        ],
    }


@router.get("/info")
def info() -> JSONResponse:
    """客户端启动时可读的模型提示（不暴露 key）。"""
    from kagent.llm import settings_store

    eff = settings_store.effective()
    return JSONResponse({
        "ok": True,
        "provider": getattr(eff, "llm_provider", "offline"),
        "model": getattr(eff, "llm_model", ""),
        "max_tokens": getattr(eff, "llm_max_output_tokens", 0),
    })


@legacy_router.post("/api/stream")
def legacy_stream(body: dict = Body(...)) -> Response:
    """旧 ``LLMClient`` 的 pi-ai streamProxy 契约 → 同一上游 / 同一计费。

    ``StreamProxyClient`` 发 ``{model, context, options}`` 并期待 SSE；这里用一个
    单块 ``assistant`` 事件回完整文本。工具 / JSON 模式取自 options.response_format。
    """
    from kagent.llm.providers import ProviderError

    context = body.get("context")
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    if not isinstance(context, list) or not context:
        raise HTTPException(status_code=400, detail="context 不能为空")
    try:
        provider = _provider_or_502()
        result = provider.complete(
            context,
            temperature=float(options.get("temperature", 0.2) or 0.2),
            max_tokens=int(options.get("max_tokens", 900) or 900),
            json_mode=bool(options.get("response_format")),
        )
    except ProviderError as exc:
        raise HTTPException(status_code=_proxy_error_status(exc),
                            detail=f"上游 LLM 转发失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502,
                            detail=f"上游 LLM 转发失败（{type(exc).__name__}）：{exc}") from exc

    payload = {"event": "assistant", "data": {"content": result.text or ""}}
    sse = (
        "event: assistant\n"
        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        "data: [DONE]\n\n"
    )
    return Response(content=sse, media_type="text/event-stream")
