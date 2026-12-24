"""云端 LLM 中转（OpenAI 兼容 + 旧 pi-ai stream；支持多源上游）。

桌面客户端不再持有上游 LLM API key，也不配置模型：它只用机器码激活拿到的会话
token 调这里。云端按 ``llm_sources`` 表的优先级逐条尝试上游；某一条失败就自动切
下一条，成功那次的 usage 才扣机器 Token（经 :class:`MeteredProvider`）。

- ``/api/llm/v1/chat/completions``   OpenAI 兼容入口
- ``/api/llm/v1/models``             合并各启用来源的模型列表
- ``/api/llm/v1/info``               当前路由摘要（不含 key）
- ``/api/stream``                    旧 LLMClient / StreamProxyClient 的 pi-ai SSE 契约

只做「转发」：prompt / messages 来自客户端，agent 逻辑在客户端；这里不落业务状态。
"""

from __future__ import annotations

import json
import logging
import time
import uuid

from fastapi import APIRouter, Body, HTTPException, Response
from fastapi.responses import JSONResponse

LOGGER = logging.getLogger("kagent.cloud.llm_proxy")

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


def _candidates():
    """候选上游：配了 CLIProxyAPI 就整个交给它；否则走本地 llm_sources 表。"""
    from . import cliproxy
    from .llm_sources import route_candidates

    if cliproxy.is_enabled():
        try:
            return [("CLIProxyAPI", cliproxy.build_cfg())]
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return route_candidates()


def _complete_with_failover(
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
    tools: list[dict] | None = None,
    tool_choice: str | None = None,
):
    """按优先级逐源尝试；返回 ``(ProviderResult, source_name)``。"""
    from kagent.llm.providers import ProviderError, build_provider

    candidates = _candidates()
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail="云端还没有配置启用的上游 LLM 来源，请管理员在 /admin 添加上游来源",
        )

    errors: list[str] = []
    for label, cfg in candidates:
        try:
            provider = build_provider(cfg)
            try:
                # MeteredProvider 读这个标签写 metrics.source / usage_events.source
                provider.source_name = label
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults

                _faults.record("silent.cloud.llm_proxy.source_name", exc, kind="degraded")
            kwargs: dict = {
                "temperature": temperature,
                "max_tokens": max_tokens,
                "json_mode": json_mode,
            }
            # 只有 OpenAI 兼容 provider 接受 tools；gateway 不认识这两个关键字。
            if getattr(provider, "name", "") == "openai" and tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = tool_choice
            result = provider.complete(messages, **kwargs)
            return result, label
        except ProviderError as exc:
            status = _proxy_error_status(exc)
            if status in (402, 429):
                # 余额 / 并发是机器/网关级配额；换上游也绕不过去。
                raise HTTPException(
                    status_code=status, detail=f"上游 LLM 转发失败：{exc}"
                ) from exc
            LOGGER.warning("LLM 来源 [%s] 失败，尝试下一个：%s", label, exc)
            errors.append(f"{label}：{exc}")
        except Exception as exc:  # noqa: BLE001 - 单条来源异常必须继续 failover
            LOGGER.warning("LLM 来源 [%s] 异常，尝试下一个：%s", label, exc, exc_info=True)
            errors.append(f"{label}：{type(exc).__name__}: {exc}")

    summary = "；".join(errors)[:1800]
    raise HTTPException(
        status_code=502,
        detail=f"所有上游 LLM 来源均失败（{len(candidates)} 个）：{summary}",
    )


@router.post("/chat/completions")
def chat_completions(body: dict = Body(...)):
    """OpenAI 兼容的 chat/completions 转发（客户端 model 字段不生效）。"""
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise HTTPException(status_code=400, detail="messages 不能为空")

    result, source = _complete_with_failover(
        messages,
        temperature=float(body.get("temperature", 0.2) or 0.2),
        max_tokens=int(body.get("max_tokens", 900) or 900),
        json_mode=bool(body.get("response_format")),
        tools=body.get("tools"),
        tool_choice=body.get("tool_choice"),
    )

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
        "x_kagent_source": source,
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
    """合并所有启用来源的模型列表；单条来源不支持 /models 不影响其他来源。"""
    from kagent.llm.providers import ProviderError, build_provider

    candidates = _candidates()
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail="云端还没有配置启用的上游 LLM 来源，请管理员在 /admin 添加上游来源",
        )
    seen: set[str] = set()
    data: list[dict] = []
    errors: list[str] = []
    for label, cfg in candidates:
        try:
            provider = build_provider(cfg)
            models = provider.list_models() or []
            for m in models:
                mid = str(m.get("id") or m.get("name") or "")
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                data.append({
                    "id": mid,
                    "object": "model",
                    "owned_by": str(m.get("owned_by") or label),
                })
        except ProviderError as exc:
            errors.append(f"{label}：{exc}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}：{type(exc).__name__}: {exc}")
    if not data and errors:
        raise HTTPException(
            status_code=502,
            detail="读取上游模型列表失败：" + "；".join(errors)[:1000],
        )
    return {"object": "list", "data": data}


@router.get("/info")
def info() -> JSONResponse:
    """当前路由摘要（不暴露 key / token）。"""
    from kagent.llm import settings_store
    from . import cliproxy

    try:
        cands = _candidates()
    except HTTPException:
        cands = []
    eff = settings_store.effective()
    primary = cands[0] if cands else None
    cfg = primary[1] if primary else None
    return JSONResponse({
        "ok": True,
        "mode": "cliproxy" if cliproxy.is_enabled() else "relay",
        "provider": getattr(cfg, "llm_provider", "offline") if cfg else "offline",
        "model": getattr(cfg, "llm_model", "") if cfg else "",
        "source": primary[0] if primary else "",
        "sources": len(cands),
        "cliproxy": cliproxy.public_info(),
        "max_tokens": getattr(eff, "llm_max_output_tokens", 0),
    })


@legacy_router.post("/api/stream")
def legacy_stream(body: dict = Body(...)) -> Response:
    """旧 ``LLMClient`` 的 pi-ai streamProxy 契约 → 同一多源路由 / 同一计费。

    ``StreamProxyClient`` 发 ``{model, context, options}`` 并期待 SSE；这里用一个
    单块 ``assistant`` 事件回完整文本。工具 / JSON 模式取自 options.response_format。
    """
    context = body.get("context")
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    if not isinstance(context, list) or not context:
        raise HTTPException(status_code=400, detail="context 不能为空")
    result, _source = _complete_with_failover(
        context,
        temperature=float(options.get("temperature", 0.2) or 0.2),
        max_tokens=int(options.get("max_tokens", 900) or 900),
        json_mode=bool(options.get("response_format")),
    )
    payload = {"event": "assistant", "data": {"content": result.text or ""}}
    sse = (
        "event: assistant\n"
        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        "data: [DONE]\n\n"
    )
    return Response(content=sse, media_type="text/event-stream")
