"""可插拔 LLM Provider（换接口只改环境变量，不改代码）。

三种实现，统一 ``complete(messages, ...) -> ProviderResult``：

| provider | 适用 | 关键配置 |
|---|---|---|
| ``openai``  | 任何 OpenAI 兼容 ``/chat/completions``：DeepSeek、OpenAI、通义、Kimi、SiliconFlow、vLLM、Ollama… | ``LLM_BASE_URL`` + ``LLM_API_KEY`` + ``LLM_MODEL`` |
| ``gateway`` | 既有 pi-ai streamProxy（SSE 契约） | ``LLM_GATEWAY_URL`` + ``LLM_GATEWAY_AUTH_TOKEN`` |
| ``offline`` | 不调用模型，全部走规则模板（默认最安全） | — |

``LLM_PROVIDER=auto`` 时：有 ``LLM_API_KEY`` → openai；否则有网关 URL → gateway；都没有 → offline。

红线（plan §16.1）：provider 只负责「把文本变成文本」，不做任何判定；调用方必须做
schema / 禁止词 / 数字白名单 校验，失败降级为规则模板。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from kagent.config import settings


class ProviderError(RuntimeError):
    """调用失败（网络 / 鉴权 / 形参不支持等）。"""


@dataclass
class ProviderResult:
    text: str
    model: str
    provider: str
    latency_ms: int
    raw: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> ProviderResult: ...


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def strip_code_fence(text: str) -> str:
    """去掉模型爱加的 ```json 围栏。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = _FENCE.sub("", t)
    return t.strip()


class OpenAICompatibleProvider:
    """OpenAI 兼容 Chat Completions。

    ``base_url`` 可以写 ``https://api.deepseek.com``、``https://api.deepseek.com/v1``
    或完整的 ``.../chat/completions``；本类会自动补全。
    """

    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 20.0) -> None:
        if not base_url:
            raise ProviderError("OpenAI 兼容 provider 需要 LLM_BASE_URL")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _models_endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        return f"{base}/models"

    def list_models(self) -> list[dict]:
        """GET /models（OpenAI 兼容）：返回可用模型 id 列表。

        llama.cpp / vLLM / Ollama / DeepSeek / SiliconFlow 都实现了这个端点；
        个别网关没有该接口时抛 ``ProviderError``，由调用方提示手动填写。
        """
        import httpx

        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            with httpx.Client(timeout=min(self.timeout, 15.0)) as client:
                resp = client.get(self._models_endpoint(), headers=headers)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} GET /models HTTP {exc.response.status_code}: {exc.response.text[:160]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} GET /models 网络错误: {exc}") from exc
        except ValueError as exc:
            raise ProviderError(f"{self.name} GET /models 返回非 JSON") from exc

        items = body.get("data") if isinstance(body, dict) else None
        if items is None and isinstance(body, dict):
            items = body.get("models")
        out: list[dict] = []
        for m in items or []:
            if isinstance(m, str):
                mid, owner = m, ""
            elif isinstance(m, dict):
                mid = m.get("id") or m.get("name") or m.get("model")
                owner = m.get("owned_by") or m.get("owner") or ""
            else:
                continue
            if mid:
                out.append({"id": str(mid), "owned_by": str(owner)})
        out.sort(key=lambda x: x["id"])
        return out

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> ProviderResult:
        import httpx

        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        start = time.time()
        try:
            # 生成大量 JSON（判断卡叙述 5 张卡 ≈ 2k token）在部分服务商上要 15s+，
            # 用户把 timeout 配小了会静默超时并降级模板。读超时至少给 90s，
            # 连接超时仍然短（10s），不会让"服务不可达"拖很久。
            read_timeout = max(float(self.timeout or 20.0), 90.0)
            timeout_cfg = httpx.Timeout(read_timeout, connect=10.0)
            with httpx.Client(timeout=timeout_cfg) as client:
                resp = client.post(self._endpoint(), json=payload, headers=headers)
                # 部分兼容实现不支持 response_format → 去掉后重试一次
                if resp.status_code == 400 and json_mode and "response_format" in resp.text:
                    payload.pop("response_format", None)
                    resp = client.post(self._endpoint(), json=payload, headers=headers)
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} HTTP {exc.response.status_code}: {exc.response.text[:200]}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name} 网络错误: {exc}") from exc
        except ValueError as exc:
            raise ProviderError(f"{self.name} 返回非 JSON") from exc

        try:
            text = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} 响应结构异常: {str(body)[:200]}") from exc

        return ProviderResult(
            text=strip_code_fence(text or ""),
            model=str(body.get("model") or payload["model"]),
            provider=self.name,
            latency_ms=int((time.time() - start) * 1000),
            raw={"usage": body.get("usage", {})},
        )


class GatewayProvider:
    """pi-ai streamProxy（SSE）适配。"""

    name = "gateway"

    def __init__(self, base_url: str, auth_token: str, model: str, timeout: float = 60.0) -> None:
        from kagent.llm.gateway import StreamProxyClient

        self._client = StreamProxyClient(base_url, auth_token, timeout)
        self.model = model

    def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> ProviderResult:
        start = time.time()
        try:
            text = self._client.complete(
                model or self.model,
                messages,
                {"temperature": temperature, "max_tokens": max_tokens,
                 "response_format": {"type": "json_object"}} if json_mode else {"temperature": temperature},
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"gateway 调用失败: {exc}") from exc
        return ProviderResult(
            text=strip_code_fence(text),
            model=model or self.model,
            provider=self.name,
            latency_ms=int((time.time() - start) * 1000),
        )


    def list_models(self) -> list[dict]:
        raise ProviderError("gateway 暂不支持模型列表，请手动填写模型名")


class OfflineProvider:
    """离线：明确失败，让调用方走规则模板（不伪造 LLM 输出）。"""

    name = "offline"

    def __init__(self, model: str = "") -> None:
        self.model = model

    def complete(self, *args: Any, **kwargs: Any) -> ProviderResult:  # noqa: D401
        raise ProviderError("LLM_PROVIDER=offline：未配置模型，使用规则模板")

    def list_models(self) -> list[dict]:
        return []


def build_provider(cfg=None) -> LLMProvider:
    """按配置构建 provider。

    ``cfg`` 默认取全局 settings；测试可传任意带同名属性的对象。
    """
    cfg = cfg or settings
    kind = (getattr(cfg, "llm_provider", "auto") or "auto").lower()
    model = getattr(cfg, "llm_model", "") or getattr(cfg, "llm_default_model", "") or "deepseek-chat"
    base = getattr(cfg, "llm_base_url", "") or ""
    key = getattr(cfg, "llm_api_key", "") or ""
    timeout = float(getattr(cfg, "llm_request_timeout_s", 20.0) or 20.0)

    if kind == "auto":
        if key:
            kind = "openai"
        elif getattr(cfg, "llm_gateway_url", ""):
            kind = "gateway"
        else:
            kind = "offline"

    if kind == "openai":
        try:
            return OpenAICompatibleProvider(base, key, model, timeout)
        except ProviderError:
            return OfflineProvider(model)
    if kind == "gateway":
        return GatewayProvider(getattr(cfg, "llm_gateway_url", ""),
                               getattr(cfg, "llm_gateway_auth_token", ""), model, timeout)
    return OfflineProvider(model)


def describe(provider: LLMProvider) -> dict:
    """前端/日志展示用的 provider 摘要（不含密钥）。"""
    return {
        "provider": provider.name,
        "model": getattr(provider, "model", ""),
        "base_url": getattr(provider, "base_url", "") or "",
        "configured": provider.name != "offline",
    }
